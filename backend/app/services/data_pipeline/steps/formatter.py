"""
Bước 4 — LLM chuẩn hoá nội dung → JSON theo section (structured output), kèm kiểm tra sau format.

So với PolicyLLMFormatter cũ (markdown tự do, cả trang 1 lần gọi, không kiểm tra):
  - JSON có schema: title, summary, scope (nội địa/quốc tế), effective_date, valid_until, sections[{path,text}]
    → ranh giới chunk chính xác + metadata lọc được ở Qdrant; trang khuyến mãi có thêm khối `promo`.
  - Bullet TỰ ĐỦ NGỮ CẢNH ("Hạng Economy Smart, chặng nội địa: 7 kg") — chunk tách khỏi bảng vẫn đúng nghĩa.
  - Trang dài chia theo tiêu đề trước khi gọi (gpt-4o-mini chỉ trả ~16k token → bản cũ bị cắt cụt im lặng).
  - Kiểm tra: tỉ lệ độ dài bất thường / LLM bảo trang dài là rỗng → NEEDS_REVIEW (kết quả quá ngắn thì tự format
    lại với phần nhỏ hơn trước).
  - Chạy song song có giới hạn (semaphore), ChatOpenAI tự retry khi gặp 429.

Schema đầu ra: app/schemas/kb_format.py · Prompt: steps/prompts.py
Đọc: crawler_staging EXTRACTED (+ đã format khi --force, + lỗi format). Ghi: crawler_staging.formatted, validation,
status (FORMATTED / NEEDS_REVIEW / SKIPPED LLM_EMPTY / ERROR), tokens_used.
"""
import asyncio
import logging
import re
import time
from datetime import datetime, timezone
from typing import Awaitable, Callable

from pydantic import BaseModel
from sqlmodel import Session, select

from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.schemas.kb_format import PageDoc, PartDoc, PromoPageDoc
from app.services.data_pipeline.config import (
    AIRLINES, FORMAT_CONCURRENCY, FORMAT_MODEL, FORMAT_PART_CHARS, FORMAT_RETRY_MIN_CHARS, FORMAT_RETRY_PART_CHARS,
    LENGTH_RATIO_RANGE, CATEGORY_LABEL,
)
from app.services.data_pipeline.options import PipelineOptions
from app.services.data_pipeline import run_control
from app.services.data_pipeline.steps.prompts import PROMO_EXTRA, PROMPT_VERSION, SYSTEM_PROMPT
from app.services.data_pipeline.steps.vision import IMAGE_TEXT_MARKER

logger = logging.getLogger(__name__)

LLM_EMPTY_MAX_CHARS = 800      # trang trích được ≥ ngần này ký tự mà LLM bảo "không có nội dung" → NEEDS_REVIEW
LENGTH_CHECK_MIN_CHARS = 300   # trang ngắn hơn: tỉ lệ độ dài dao động mạnh → không kiểm
LLM_MAX_RETRIES = 4
LLM_TIMEOUT_S = 120
ERROR_MESSAGE_MAX_CHARS = 2000
LOG_ERROR_CHARS = 200
PROGRESS_EVERY = 20            # log tiến độ sau mỗi N trang
HEADING_MAX_CHARS = 80         # tiêu đề mục nhắc lại cho phần sau (đủ để LLM nhận ra mục)
FORMATTED_STATES = ["FORMATTED", "NEEDS_REVIEW", "CHUNKED", "INDEXED"]   # đã qua format (làm lại khi --force)

# dòng mở đầu một mục: tiêu đề markdown, hoặc mục đánh số/chữ La Mã ("I. QUY ĐỊNH CHUNG", "2. Cung cấp…", "5.1. …")
SECTION_START = re.compile(r"^(#{1,3} |[IVX]{1,5}\. \S|\d{1,2}(\.\d{1,2})*\. \S)")
TOP_LEVEL_SECTION = re.compile(r"^(## |[IVX]{1,5}\. )")      # "## …" / "I. …" = mục cấp 1; còn lại cấp 2
DOC_URL = re.compile(r"\((https?://[^\s)]+)\)")             # link tài liệu "tên (https://...)"

LlmCall = Callable[[type[BaseModel], str, str], Awaitable[tuple[BaseModel, int]]]


class Formatter:
    def __init__(self, session: Session, opts: PipelineOptions, run_id: str | None = None,
                 llm_call: LlmCall | None = None):
        self.session, self.run_id, self.codes = session, run_id, opts.airlines
        self.force, self.limit, self.categories = opts.force, opts.limit, opts.categories   # None = mọi category
        self.url_ids = opts.url_ids                                                          # None = mọi URL
        self.call = llm_call or openai_call()     # gọi qua tên module: test thay openai_call bằng LLM giả
        self.stats = {"formatted": 0, "needs_review": 0, "llm_empty": 0, "error": 0, "tokens": 0}

    async def run(self) -> dict:
        todo = self._pages_to_format()
        logger.info("[format] %d trang cần LLM (model %s, %d luồng)", len(todo), FORMAT_MODEL, FORMAT_CONCURRENCY)
        limit = asyncio.Semaphore(FORMAT_CONCURRENCY)
        started, done = time.monotonic(), 0

        async def format_and_save(staging: CrawlerStaging, url_row: CrawlerUrl):
            nonlocal done
            async with limit:
                # huỷ: trang chưa bắt đầu thì bỏ qua (vẫn EXTRACTED, lần sau format tiếp); trang đang gọi LLM thì xong nốt
                if run_control.cancel_requested(self.run_id):
                    return
                try:
                    doc, tokens = await self._format_page(staging, url_row)
                    error = None
                except Exception as e:  # noqa: BLE001
                    doc, tokens, error = None, 0, f"{e.__class__.__name__}: {e}"
            # ghi DB tuần tự trong event loop (không await giữa các lệnh session)
            self._save(staging, url_row, doc, tokens, error)
            done += 1
            run_control.report_progress(self.run_id, "format", done, len(todo))
            if done % PROGRESS_EVERY == 0 or done == len(todo):
                logger.info("[format] %d/%d (%.0fs) %s", done, len(todo), time.monotonic() - started, self.stats)

        await asyncio.gather(*(format_and_save(staging, url_row) for staging, url_row in todo))
        run_control.raise_if_cancelled(self.run_id)
        return dict(self.stats)

    # ── chọn trang ────────────────────────────────────────────────────────────────────────────────────────────

    def _pages_to_format(self) -> list[tuple[CrawlerStaging, CrawlerUrl]]:
        """Trang EXTRACTED (+ đã format nếu --force) theo id, rồi tới trang lỗi ở bước format (thử lại)."""
        states = ["EXTRACTED"] + (FORMATTED_STATES if self.force else [])
        ready = (select(CrawlerStaging, CrawlerUrl)
                 .join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
                 .where(CrawlerStaging.status.in_(states))
                 .order_by(CrawlerUrl.id))
        failed = (select(CrawlerStaging, CrawlerUrl)
                  .join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
                  .where(CrawlerStaging.status == "ERROR")
                  .where(CrawlerStaging.error_stage == "format"))
        rows = [row for row in self.session.exec(ready).all() if self._wanted(row[1])]
        rows += [row for row in self.session.exec(failed).all() if self._wanted(row[1])]
        return rows[: self.limit] if self.limit else rows

    def _wanted(self, url_row: CrawlerUrl) -> bool:
        if url_row.airline.code not in self.codes:
            return False
        if self.url_ids is not None and url_row.id not in self.url_ids:
            return False
        return not self.categories or url_row.category in self.categories

    # ── gọi LLM ───────────────────────────────────────────────────────────────────────────────────────────────

    async def _format_page(self, staging: CrawlerStaging, url_row: CrawlerUrl) -> tuple[dict, int]:
        is_promo = url_row.category == "promotion"
        system = SYSTEM_PROMPT + (PROMO_EXTRA if is_promo else "")
        head = _page_header(url_row)
        source = staging.extracted_text or ""
        doc, tokens = await self._format_parts(source, system, head, is_promo, FORMAT_PART_CHARS)
        # gpt-4o-mini hay "lười" với trang dài nhiều mục: trả vài section rồi dừng → kết quả quá ngắn.
        # Gọi lại với phần nhỏ hơn (mỗi lần ít việc hơn), giữ bản dài hơn.
        out_len = _sections_length(doc)
        if len(source) >= FORMAT_RETRY_MIN_CHARS and out_len < LENGTH_RATIO_RANGE[0] * len(source):
            logger.info("[format] %s: kết quả ngắn (%d/%d ký tự) → chia nhỏ và format lại", url_row.url, out_len,
                        len(source))
            retry_doc, retry_tokens = await self._format_parts(source, system, head, is_promo, FORMAT_RETRY_PART_CHARS)
            tokens += retry_tokens
            if _sections_length(retry_doc) > out_len:
                doc = retry_doc
        return doc, tokens

    async def _format_parts(self, source: str, system: str, head: str, is_promo: bool,
                            limit: int) -> tuple[dict, int]:
        """Phần 1 → schema trang đầy đủ (PageDoc / PromoPageDoc); các phần sau → chỉ sections (PartDoc), nối vào."""
        parts = split_parts(source, limit)
        schema = PromoPageDoc if is_promo else PageDoc
        first, tokens = await self.call(schema, system, f"{head}\nVĂN BẢN:\n{parts[0]}")
        doc = first.model_dump()
        seen = parts[0]
        for number, part in enumerate(parts[1:], start=2):
            more, used = await self.call(PartDoc, system, _part_prompt(head, number, len(parts), seen, part))
            seen += "\n" + part
            doc["sections"] += [section.model_dump() for section in more.sections]
            tokens += used
        doc["n_parts"] = len(parts)
        return doc, tokens

    # ── ghi kết quả ───────────────────────────────────────────────────────────────────────────────────────────

    def _save(self, staging: CrawlerStaging, url_row: CrawlerUrl, doc: dict | None, tokens: int,
              error: str | None) -> None:
        now = datetime.now(timezone.utc)
        if error:
            staging.status, staging.error_stage = "ERROR", "format"
            staging.error_message = error[:ERROR_MESSAGE_MAX_CHARS]
            self.stats["error"] += 1
            logger.warning("[format] %s ✗ %s", url_row.url, error[:LOG_ERROR_CHARS])
        else:
            self._save_doc(staging, doc, tokens, now)
        staging.pipeline_run_id = self.run_id or staging.pipeline_run_id
        staging.updated_at = now
        self.session.add(staging)
        self.session.commit()

    def _save_doc(self, staging: CrawlerStaging, doc: dict, tokens: int, now: datetime) -> None:
        source = staging.extracted_text or ""
        validation = validate(source, doc)
        if source.startswith(IMAGE_TEXT_MARKER):
            validation["issues"].append("from_image")      # chép từ ảnh: không có văn bản gốc để kiểm số → soát tay
        empty = not doc.get("is_substantive", True) or not doc.get("sections")
        if empty:   # trang ngắn → bỏ; trang dài mà LLM bảo rỗng → soát tay, không bỏ âm thầm
            long_page = len(source) >= LLM_EMPTY_MAX_CHARS
            validation["issues"] = ["llm_empty_long_page"] if long_page else []
        staging.formatted, staging.validation, staging.tokens_used = doc, validation, tokens
        staging.format_model, staging.formatted_at = FORMAT_MODEL, now
        staging.error_stage = staging.error_message = None
        if empty and not validation["issues"]:
            staging.status, staging.skip_reason = "SKIPPED", "LLM_EMPTY"
            self.stats["llm_empty"] += 1
        elif validation["issues"]:
            staging.status = "NEEDS_REVIEW"
            self.stats["needs_review"] += 1
        else:
            staging.status = "FORMATTED"
            self.stats["formatted"] += 1
        self.stats["tokens"] += tokens


def openai_call() -> LlmCall:
    """Hàm gọi gpt (structured output theo schema) → (object đã parse, tổng token)."""
    # import trong hàm: chỉ nạp LangChain / OpenAI khi thật sự format (test thay hàm này bằng LLM giả)
    from langchain_openai import ChatOpenAI
    llm = ChatOpenAI(model=FORMAT_MODEL, temperature=0, max_retries=LLM_MAX_RETRIES, timeout=LLM_TIMEOUT_S)
    chains: dict = {}                              # 1 chain structured output cho mỗi schema, tạo 1 lần

    async def call(schema: type[BaseModel], system: str, user: str) -> tuple[BaseModel, int]:
        if schema not in chains:
            chains[schema] = llm.with_structured_output(schema, method="json_schema", include_raw=True)
        result = await chains[schema].ainvoke([("system", system), ("user", user)])
        if result.get("parsing_error") or result.get("parsed") is None:
            raise ValueError(f"LLM trả JSON không hợp lệ: {result.get('parsing_error')}")
        usage = getattr(result["raw"], "usage_metadata", None) or {}
        return result["parsed"], int(usage.get("total_tokens", 0))

    return call


def validate(source: str, doc: dict) -> dict:
    """Kiểm tra nhẹ sau format. Chỉ còn tỉ lệ độ dài (nghi LLM tóm tắt / làm dở); kiểm tra số liệu đã bỏ vì báo
    nhầm quá nhiều (bảng có đơn vị ở tiêu đề cột, viết tắt, ngày tháng, đổi cách viết số...)."""
    out_text = "\n".join(section["text"] for section in doc.get("sections", []))
    ratio = round(len(out_text) / max(len(source), 1), 2)
    issues = []
    ratio_ok = LENGTH_RATIO_RANGE[0] <= ratio <= LENGTH_RATIO_RANGE[1]
    if doc.get("is_substantive", True) and len(source) > LENGTH_CHECK_MIN_CHARS and not ratio_ok:
        issues.append("length_ratio")
    # link tài liệu bị LLM bỏ: chỉ ghi lại để soát (không chặn — link nằm ở phần menu/footer sót thì bỏ là đúng)
    links_dropped = sorted(set(DOC_URL.findall(source)) - set(DOC_URL.findall(out_text)))
    sections = doc.get("sections") or []
    return {"n_sections": len(sections),
            "max_section_chars": max((len(section["text"]) for section in sections), default=0),
            "length_ratio": ratio, "issues": issues, "prompt": PROMPT_VERSION, "links_dropped": links_dropped}


# ── chia trang dài ────────────────────────────────────────────────────────────────────────────────────────────

def split_parts(text: str, limit: int = FORMAT_PART_CHARS) -> list[str]:
    """Chia văn bản dài thành các phần ≤ limit ký tự, ưu tiên cắt ở đầu một mục; không cắt giữa bảng."""
    if len(text) <= limit:
        return [text]
    parts, buffer = [], ""
    for block in _section_blocks(text):
        while len(block) > limit:                   # 1 mục quá dài → cắt ở dòng không thuộc bảng
            cut = _cut_point(block, limit)
            if buffer:
                parts.append(buffer)
                buffer = ""
            parts.append(block[:cut].rstrip("\n"))
            block = block[cut:].lstrip("\n")
        if len(buffer) + len(block) + 1 > limit and buffer:
            parts.append(buffer)
            buffer = block
        else:
            buffer = f"{buffer}\n{block}" if buffer else block
    if buffer:
        parts.append(buffer)
    return parts


def _section_blocks(text: str) -> list[str]:
    """Tách văn bản thành các khối, mỗi khối bắt đầu ở 1 dòng SECTION_START (khối đầu có thể không)."""
    blocks, current = [], []
    for line in text.split("\n"):
        if SECTION_START.match(line) and current:
            blocks.append("\n".join(current))
            current = []
        current.append(line)
    blocks.append("\n".join(current))
    return blocks


def _cut_point(block: str, limit: int) -> int:
    """Vị trí cắt ≤ limit ở cuối 1 dòng mà dòng SAU không phải hàng bảng ("|…"). Chỗ cắt hợp lệ xa nhất mà vẫn
    ≤ limit/3 (phần đầu quá ngắn) → cắt cứng đúng limit ký tự."""
    lines, length, cut = block.split("\n"), 0, 0
    for i, line in enumerate(lines[:-1]):
        length += len(line) + 1
        if length > limit:
            break
        if not lines[i + 1].startswith("|"):
            cut = length
    return cut if cut > limit // 3 else limit


def _open_headings(text: str) -> list[str]:
    """Tiêu đề mục gần nhất (theo cấp) trước điểm cắt — để phần sau biết mình đang ở mục nào."""
    headings: list[str] = []
    for line in text.split("\n"):
        if SECTION_START.match(line) and not line.startswith("# "):
            level = 1 if TOP_LEVEL_SECTION.match(line) else 2
            headings = headings[: level - 1] + [line.lstrip("# ").strip()[:HEADING_MAX_CHARS]]
    return headings


# ── dựng prompt người dùng ────────────────────────────────────────────────────────────────────────────────────

def _page_header(url_row: CrawlerUrl) -> str:
    code = url_row.airline.code
    airline_name = AIRLINES.get(code, {}).get("name", code)
    category_label = CATEGORY_LABEL.get(url_row.category, url_row.category)
    return (f"HÃNG: {airline_name}\nLOẠI TRANG: {category_label}\n"
            f"URL: {url_row.url}\nTIÊU ĐỀ: {url_row.title or ''}\n")


def _part_prompt(head: str, number: int, total: int, seen: str, part: str) -> str:
    """Phần thứ number/total: phần không bắt đầu bằng 1 mục → nhắc mục đang mở để LLM ghi path đúng."""
    context = _open_headings(seen) if not SECTION_START.match(part) else []
    note = f" Phần này nằm tiếp trong mục: {' > '.join(context)} — dùng làm path." if context else ""
    return f"{head}PHẦN {number}/{total} của trang (chỉ trả sections).{note}\n\nVĂN BẢN:\n{part}"


def _sections_length(doc: dict) -> int:
    return sum(len(section["text"]) for section in doc.get("sections", []))
