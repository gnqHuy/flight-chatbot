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
kb-format-v6 (D2b, 27/11/2026): schema PageDocV6 (category + source cho từng section); sau LLM: clean_doc (bỏ ký hiệu
Markdown trong path, section rỗng / chữ mẫu, dòng [ẢNH…] lọt vào text); validate thêm kiểm số liệu hai chiều
(steps/number_check) — số thừa / thiếu → NEEDS_REVIEW.
kb-format-v6.1 (D2c): thiếu số → gọi lại 1 lần kèm dòng extract bị bỏ sót (retry_missing); trang > LONG_PAGE_CHARS tách theo
mục lớn ("Điều N.", "1. ĐỊNH NGHĨA", "## …") rồi mới chia phần; mọi lượt gọi kiểm finish_reason ("length" → lỗi, không
lưu bản cụt); doc["page_type"] = crawler_urls.category (không để LLM chọn).
Đọc: crawler_staging EXTRACTED (+ đã format khi force, + lỗi format). Ghi: crawler_staging.formatted, validation,
status (FORMATTED / NEEDS_REVIEW / SKIPPED LLM_EMPTY / ERROR), tokens_used.
"""
import asyncio
import contextvars
import logging
import re
import time
from datetime import datetime, timezone
from typing import Awaitable, Callable

from pydantic import BaseModel
from sqlmodel import Session, select

from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.schemas.kb_format import PageDocV6, PartDocV6, PromoPageDocV6
from app.services.data_pipeline.config import (
    AIRLINES, FORMAT_CONCURRENCY, FORMAT_MODEL, MODEL_PRICES, FORMAT_PART_CHARS, FORMAT_RETRY_MIN_CHARS, FORMAT_RETRY_PART_CHARS,
    LENGTH_RATIO_RANGE, CATEGORY_LABEL,
)
from app.services.data_pipeline.options import PipelineOptions
from app.services.data_pipeline import runs, storage
from app.services.data_pipeline.steps import number_check
from app.services.data_pipeline.steps.prompts import PROMO_EXTRA, PROMPT_VERSION, SYSTEM_PROMPT

logger = logging.getLogger(__name__)

LLM_EMPTY_MAX_CHARS = 800      # trang trích được ≥ ngần này ký tự mà LLM bảo "không có nội dung" → NEEDS_REVIEW
LENGTH_CHECK_MIN_CHARS = 300   # trang ngắn hơn: tỉ lệ độ dài dao động mạnh → không kiểm
LLM_MAX_RETRIES = 4
LLM_TIMEOUT_S = 120
ERROR_MESSAGE_MAX_CHARS = 2000
LOG_ERROR_CHARS = 200
PROGRESS_EVERY = 20            # log tiến độ sau mỗi N trang
HEADING_MAX_CHARS = 80         # tiêu đề mục nhắc lại cho phần sau (đủ để LLM nhận ra mục)
FORMATTED_STATES = ["FORMATTED", "NEEDS_REVIEW", "CHUNKED", "INDEXED"]   # đã qua format (làm lại khi force)
LONG_PAGE_CHARS = 40_000       # trang dài hơn: tách theo mục lớn trước khi chia phần (người dùng duyệt D2c)
SHORT_PART_SHARE = 4           # phần < limit / 4 (vd phần đầu trang trước "Điều 1") không gọi LLM riêng
MISSING_HINT_LINES = 40        # gọi lại vì thiếu số: tối đa ngần này dòng extract nhắc lại / 1 phần

# dòng mở đầu một mục: tiêu đề markdown, hoặc mục đánh số/chữ La Mã ("I. QUY ĐỊNH CHUNG", "2. Cung cấp…", "5.1. …")
SECTION_START = re.compile(r"^(#{1,3} |[IVX]{1,5}\. \S|\d{1,2}(\.\d{1,2})*\. \S)")
TOP_LEVEL_SECTION = re.compile(r"^(## |[IVX]{1,5}\. )")      # "## …" / "I. …" = mục cấp 1; còn lại cấp 2
# mục lớn của văn bản dài: "Điều 13. …", "Chương II", "1. ĐỊNH NGHĨA…" (chữ hoa), "# / ## …", "I. …"
MAJOR_SECTION = re.compile(r"^(#{1,2} |(Điều|Chương|Phần) [\dIVXLC]+[.:]? |[IVX]{1,5}\. \S|\d{1,2}\. [A-ZÀ-Ỹ]{2})")
DOC_URL = re.compile(r"\((https?://[^\s)]+)\)")             # link tài liệu "tên (https://...)"
MARKDOWN_IN_PATH = re.compile(r"^[#*_\s]+|(?<!\()[*_]{1,3}(?!\))|[#*_\s]+$")   # giữ "(*)" (chú thích của trang)
# chữ mẫu thay cho nội dung (v6 cấm; LLM vẫn có thể viết) → section bị bỏ
PLACEHOLDER = re.compile(r"^\W*(nội dung không có|không có (thông tin|nội dung)|\(?trống\)?|n/?a|\.{3}|…|\[chưa có\])\W*$",
                         re.I)
# dòng "###" là câu hỏi: kết thúc "?" hoặc cụm hỏi tiếng Việt ("Hành trình nối chuyến là gì")
QUESTION = re.compile(r"\?$|\b(là gì|bao nhiêu|như thế nào|thế nào|ra sao|không|chưa|ở đâu|khi nào|bao lâu|bao xa|"
                      r"làm sao|tại sao|vì sao|mấy|nào)\s*$", re.I)
# LLM chép tên file ảnh (sha1) từ dòng "[ẢNH: …]" thành 1 ý ("Tên tệp hình ảnh: 1816d1…png") — D2 toàn bộ 28/11/2026
IMAGE_FILE_NAME = re.compile(r"\b[0-9a-f]{40}\.(png|jpe?g|gif|webp|avif)\b", re.I)
IMAGE_MARKER_LINE = re.compile(r"^\s*\[/?ẢNH(:[^\]]*)?\]\s*$")

LlmCall = Callable[[type[BaseModel], str, str], Awaitable[tuple[BaseModel, int]]]
# token của TỪNG trang khi chạy song song: mỗi task asyncio có bản context riêng → openai_call ghi vào list của trang đó
PAGE_USAGE: contextvars.ContextVar[list | None] = contextvars.ContextVar("page_usage", default=None)


class Formatter:
    def __init__(self, session: Session, opts: PipelineOptions, run_id: str | None = None,
                 llm_call: LlmCall | None = None):
        self.session, self.run_id, self.codes = session, run_id, opts.airlines
        self.force, self.categories = opts.force, opts.categories   # None = mọi category
        self.url_ids = opts.url_ids                                                          # None = mọi URL
        self.call = llm_call or openai_call()     # gọi qua tên module: test thay openai_call bằng LLM giả
        self.stats = {"formatted": 0, "needs_review": 0, "llm_empty": 0, "error": 0, "tokens": 0}

    async def run(self) -> dict:
        todo = self._pages_to_format()
        storage.require_kb_titles(todo, "format")             # trước khi gọi LLM
        logger.info("[format] %d trang cần LLM (model %s, %d luồng)", len(todo), FORMAT_MODEL, FORMAT_CONCURRENCY)
        limit = asyncio.Semaphore(FORMAT_CONCURRENCY)
        started, done = time.monotonic(), 0

        async def format_and_save(staging: CrawlerStaging, url_row: CrawlerUrl):
            nonlocal done
            async with limit:
                # huỷ: trang chưa bắt đầu thì bỏ qua (vẫn EXTRACTED, lần sau format tiếp); trang đang gọi LLM thì xong nốt
                if runs.cancel_requested(self.run_id):
                    return
                PAGE_USAGE.set([])
                try:
                    doc, tokens = await self._format_page(staging, url_row)
                    error = None
                except Exception as e:  # noqa: BLE001
                    doc, tokens, error = None, 0, f"{e.__class__.__name__}: {e}"
            # ghi DB tuần tự trong event loop (không await giữa các lệnh session)
            if doc is not None:
                doc["usage"] = usage_summary(PAGE_USAGE.get() or [])
            self._save(staging, url_row, doc, tokens, error)
            done += 1
            runs.report_progress(self.run_id, "format", done, len(todo))
            if done % PROGRESS_EVERY == 0 or done == len(todo):
                logger.info("[format] %d/%d (%.0fs) %s", done, len(todo), time.monotonic() - started, self.stats)

        await asyncio.gather(*(format_and_save(staging, url_row) for staging, url_row in todo))
        runs.raise_if_cancelled(self.run_id)
        return dict(self.stats)

    # ── chọn trang ────────────────────────────────────────────────────────────────────────────────────────────

    def _pages_to_format(self) -> list[tuple[CrawlerStaging, CrawlerUrl]]:
        """Trang EXTRACTED (+ đã format nếu force) theo id, rồi tới trang lỗi ở bước format (thử lại)."""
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
        return rows

    def _wanted(self, url_row: CrawlerUrl) -> bool:
        # URL đã tắt (bỏ khỏi kho) vẫn còn staging EXTRACTED từ lần extract trước → không format (D2 chạy toàn bộ
        # 27/11/2026: fare-VN-Others-pre, skyjoy-passport chưa có tiêu đề kho → MissingKbTitle dừng cả bước)
        if not url_row.is_active:
            return False
        if url_row.airline.code not in self.codes:
            return False
        if self.url_ids is not None and url_row.id not in self.url_ids:
            return False
        return not self.categories or url_row.category in self.categories

    # ── gọi LLM ───────────────────────────────────────────────────────────────────────────────────────────────

    async def _format_page(self, staging: CrawlerStaging, url_row: CrawlerUrl) -> tuple[dict, int]:
        is_promo = url_row.category == "promotion"
        system = SYSTEM_PROMPT + (PROMO_EXTRA if is_promo else "")
        head = _page_header(url_row, staging.title or "")
        source = staging.extracted_text or ""
        doc, tokens = await self._format_parts(source, system, head, is_promo, FORMAT_PART_CHARS)
        doc = enforce_faq(clean_doc(doc), source)
        limit = FORMAT_PART_CHARS
        # gpt-4o-mini hay "lười" với trang dài nhiều mục: trả vài section rồi dừng → kết quả quá ngắn.
        # Gọi lại với phần nhỏ hơn (mỗi lần ít việc hơn), giữ bản dài hơn.
        out_len = _sections_length(doc)
        if len(source) >= FORMAT_RETRY_MIN_CHARS and out_len < LENGTH_RATIO_RANGE[0] * len(source):
            logger.info("[format] %s: kết quả ngắn (%d/%d ký tự) → chia nhỏ và format lại", url_row.url, out_len,
                        len(source))
            retry_doc, retry_tokens = await self._format_parts(source, system, head, is_promo, FORMAT_RETRY_PART_CHARS)
            tokens += retry_tokens
            retry_doc = enforce_faq(clean_doc(retry_doc), source)
            if _sections_length(retry_doc) > out_len:
                doc, limit = retry_doc, FORMAT_RETRY_PART_CHARS
        doc, retry_tokens = await self._retry_missing(doc, source, system, head, is_promo, limit)
        doc["page_type"] = url_row.category
        return doc, tokens + retry_tokens

    async def _retry_missing(self, doc: dict, source: str, system: str, head: str, is_promo: bool,
                             limit: int) -> tuple[dict, int]:
        """Số trong extract không còn trong bản format → gọi lại 1 lần, mỗi phần kèm các dòng extract bị bỏ sót của
        phần đó ("đưa các ý này vào đúng section"); giữ bản thiếu ít hơn (hoà → bản đầu). doc["missing_retry"] ghi lại."""
        missing = number_check.compare(source, doc).missing
        if not missing:
            return doc, 0
        lines = list(dict.fromkeys(line for line in missing.values() if line))
        retry_doc, tokens = await self._format_parts(source, system, head, is_promo, limit, lines)
        retry_doc = enforce_faq(clean_doc(retry_doc), source)
        after = number_check.compare(source, retry_doc).missing
        chosen = retry_doc if len(after) < len(missing) else doc
        chosen["missing_retry"] = {"before": len(missing), "after": len(after), "used": chosen is retry_doc,
                                   "calls": retry_doc.get("n_parts", 1), "tokens": tokens}
        return chosen, tokens

    async def _format_parts(self, source: str, system: str, head: str, is_promo: bool,
                            limit: int, missing_lines: list[str] | None = None) -> tuple[dict, int]:
        """Phần 1 → schema trang đầy đủ (PageDoc / PromoPageDoc); các phần sau → chỉ sections (PartDoc), nối vào.
        missing_lines: lượt gọi lại vì thiếu số — dòng extract bị bỏ sót, nhắc ở phần chứa dòng đó."""
        parts = split_for_format(source, limit)
        schema = PromoPageDocV6 if is_promo else PageDocV6
        first, tokens = await self.call(schema, system,
                                        f"{head}{_missing_note(parts[0], missing_lines)}\nVĂN BẢN:\n{parts[0]}")
        doc = first.model_dump()
        seen = parts[0]
        for number, part in enumerate(parts[1:], start=2):
            prompt = _part_prompt(head + _missing_note(part, missing_lines), number, len(parts), seen, part)
            more, used = await self.call(PartDocV6, system, prompt)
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
        validation = validate(source, doc, staging.title or "")
        empty = not doc.get("is_substantive", True) or not doc.get("sections")
        if empty:   # trang ngắn → bỏ; trang dài mà LLM bảo rỗng → soát tay, không bỏ âm thầm
            long_page = len(source) >= LLM_EMPTY_MAX_CHARS
            validation["issues"] = ["llm_empty_long_page"] if long_page else []
        validation["usage"] = doc.pop("usage", None)               # token vào / ra / suy luận + chi phí của trang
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


def openai_call(model: str | None = None, usage_log: list | None = None) -> LlmCall:
    """Hàm gọi gpt (structured output theo schema) → (object đã parse, tổng token). usage_log: nhận (token vào, token
    ra) mỗi lần gọi (chạy thử D2 tính chi phí)."""
    # import trong hàm: chỉ nạp LangChain / OpenAI khi thật sự format (test thay hàm này bằng LLM giả)
    from langchain_openai import ChatOpenAI

    from app.services.data_pipeline.steps.image_filter import REASONING_EFFORT, is_reasoning_model
    model = model or FORMAT_MODEL
    if is_reasoning_model(model):            # gpt-5.6 / gpt-6: không nhận temperature → mức suy luận thấp nhất
        llm = ChatOpenAI(model=model, reasoning_effort=REASONING_EFFORT, max_retries=LLM_MAX_RETRIES,
                         timeout=LLM_TIMEOUT_S)
    else:
        llm = ChatOpenAI(model=model, temperature=0, max_retries=LLM_MAX_RETRIES, timeout=LLM_TIMEOUT_S)
    chains: dict = {}                              # 1 chain structured output cho mỗi schema, tạo 1 lần

    async def call(schema: type[BaseModel], system: str, user: str) -> tuple[BaseModel, int]:
        if schema not in chains:
            chains[schema] = llm.with_structured_output(schema, method="json_schema", include_raw=True)
        result = await chains[schema].ainvoke([("system", system), ("user", user)])
        finish = (getattr(result["raw"], "response_metadata", None) or {}).get("finish_reason")
        usage = getattr(result["raw"], "usage_metadata", None) or {}
        reasoning = int((usage.get("output_token_details") or {}).get("reasoning", 0))
        entry = (int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0)), finish, reasoning)
        if usage_log is not None:
            usage_log.append(entry)
        page_log = PAGE_USAGE.get()
        if page_log is not None:
            page_log.append(entry)
        if finish == "length":                     # chạm giới hạn token ra → JSON cụt: lỗi, không lưu bản thiếu
            raise RuntimeError("LLM dừng vì chạm giới hạn độ dài (finish_reason=length) — không lưu bản cụt")
        if result.get("parsing_error") or result.get("parsed") is None:
            raise ValueError(f"LLM trả JSON không hợp lệ: {result.get('parsing_error')}")
        return result["parsed"], int(usage.get("total_tokens", 0))

    return call


def usage_summary(entries: list[tuple]) -> dict:
    """Lượt gọi của 1 trang → token + chi phí (giá MODEL_PRICES của FORMAT_MODEL)."""
    tokens_in, tokens_out = sum(entry[0] for entry in entries), sum(entry[1] for entry in entries)
    price_in, price_out = MODEL_PRICES.get(FORMAT_MODEL, (0.0, 0.0))
    return {"model": FORMAT_MODEL, "calls": len(entries), "in": tokens_in, "out": tokens_out,
            "reasoning": sum(entry[3] for entry in entries if len(entry) > 3),
            "cost_usd": round(tokens_in / 1e6 * price_in + tokens_out / 1e6 * price_out, 6)}


def clean_doc(doc: dict) -> dict:
    """Sau LLM (v6): path bỏ ký hiệu Markdown; text bỏ dòng "[ẢNH: …]" / "[/ẢNH]"; bỏ section rỗng / chữ mẫu
    ("Nội dung không có"). Ghi số section đã sửa / bỏ vào doc["cleanup"]."""
    kept, fixed_paths, dropped = [], 0, 0
    for section in doc.get("sections") or []:
        path = [MARKDOWN_IN_PATH.sub("", part).strip() for part in section.get("path") or []]
        path = [part for part in path if part]
        fixed_paths += path != list(section.get("path") or [])
        lines = [line for line in (section.get("text") or "").splitlines()
                 if not IMAGE_MARKER_LINE.match(line) and not IMAGE_FILE_NAME.search(line)]
        text = "\n".join(lines).strip()
        if not text or PLACEHOLDER.match(text):
            dropped += 1
            continue
        kept.append({**section, "path": path, "text": text})
    doc["sections"] = kept
    doc["cleanup"] = {"paths_fixed": fixed_paths, "sections_dropped": dropped}
    return doc


def enforce_faq(doc: dict, source: str) -> dict:
    """Luật FAQ ("### câu hỏi" → text "Hỏi: … / Đáp: …"; chunker._is_faq dựa vào đây) do CODE bảo đảm: chạy thử D2
    27/11/2026 — gpt-4.1-mini tách đúng mỗi câu hỏi 1 section (path = câu hỏi) nhưng 0/35 section viết dạng Hỏi/Đáp.
    Section có path cuối trùng 1 dòng "### câu hỏi" của bản extract (bỏ dấu câu, chữ thường) → đổi text. Chỉ dòng là
    CÂU HỎI (QUESTION): "###" của VN còn là tiêu đề mục thường ("### Điều kiện giá vé chung", "### Taxi")."""
    questions = {_question_key(line[4:]): line[4:].strip() for line in source.splitlines()
                 if line.startswith("### ") and QUESTION.search(line[4:].strip())}
    converted = 0
    for section in doc.get("sections") or []:
        path = section.get("path") or []
        question = questions.get(_question_key(path[-1])) if path else None
        if question and not section["text"].lstrip().startswith("Hỏi:"):
            answer = "\n".join(line[2:] if line.startswith("- ") else line for line in section["text"].splitlines())
            section["text"] = f"Hỏi: {question}\nĐáp: {answer.strip()}"
            converted += 1
    doc.setdefault("cleanup", {})["faq_converted"] = converted
    return doc


def _question_key(text: str) -> str:
    return re.sub(r"[\W_]+", " ", text.lower()).strip()


def validate(source: str, doc: dict, title: str = "") -> dict:
    """Kiểm tra sau format: tỉ lệ độ dài (nghi LLM tóm tắt / làm dở) + số liệu HAI CHIỀU (v6, steps/number_check —
    v5 đã bỏ vì so thô báo nhầm; v6 chuẩn hoá 1.000 / 1,000, ngày, giờ, bỏ số thứ tự mục). source: bản extract đã
    chèn chữ ảnh; title: staging.title (số trong tiêu đề kho không tính là thừa)."""
    out_text = "\n".join(section["text"] for section in doc.get("sections", []))
    ratio = round(len(out_text) / max(len(source), 1), 2)
    issues = []
    ratio_ok = LENGTH_RATIO_RANGE[0] <= ratio <= LENGTH_RATIO_RANGE[1]
    if doc.get("is_substantive", True) and len(source) > LENGTH_CHECK_MIN_CHARS and not ratio_ok:
        issues.append("length_ratio")
    # link tài liệu bị LLM bỏ: chỉ ghi lại để soát (không chặn — link nằm ở phần menu/footer sót thì bỏ là đúng)
    links_dropped = sorted(set(DOC_URL.findall(source)) - set(DOC_URL.findall(out_text)))
    sections = doc.get("sections") or []
    numbers = number_check.compare(source, doc, title)
    if numbers.extra:
        issues.append("numbers_extra")
    if numbers.missing:
        issues.append("numbers_missing")
    return {"n_sections": len(sections),
            "max_section_chars": max((len(section["text"]) for section in sections), default=0),
            "length_ratio": ratio, "issues": issues, "prompt": PROMPT_VERSION, "links_dropped": links_dropped,
            "numbers_extra": numbers.extra, "numbers_missing": numbers.missing}


# ── chia trang dài ────────────────────────────────────────────────────────────────────────────────────────────

def split_for_format(text: str, limit: int = FORMAT_PART_CHARS) -> list[str]:
    """Trang ≤ LONG_PAGE_CHARS → split_parts như cũ. Dài hơn → tách theo mục lớn (MAJOR_SECTION) trước: mục lớn nhỏ gộp
    chung tới limit, mục lớn quá limit chia tiếp bằng split_parts — 1 phần không chứa đuôi mục này + đầu mục khác."""
    if len(text) <= LONG_PAGE_CHARS:
        return split_parts(text, limit)
    majors, current = [], []
    for line in text.split("\n"):
        if MAJOR_SECTION.match(line) and current:
            majors.append("\n".join(current))
            current = []
        current.append(line)
    majors.append("\n".join(current))
    parts, buffer = [], ""
    for major in majors:
        if buffer and len(buffer) < limit // SHORT_PART_SHARE:      # phần ngắn (đầu trang) → ghép vào mục sau
            major, buffer = f"{buffer}\n{major}", ""
        if len(major) > limit:
            if buffer:
                parts.append(buffer)
                buffer = ""
            parts.extend(split_parts(major, limit))
        elif buffer and len(buffer) + len(major) + 1 > limit:
            parts.append(buffer)
            buffer = major
        else:
            buffer = f"{buffer}\n{major}" if buffer else major
    if buffer:
        parts.append(buffer)
    return parts


def _missing_note(part: str, missing_lines: list[str] | None) -> str:
    lines = [line for line in (missing_lines or []) if line and line in part][:MISSING_HINT_LINES]
    if not lines:
        return ""
    listed = "\n".join(f"  - {line}" for line in lines)
    return ("\nLẦN GỌI TRƯỚC ĐÃ BỎ SÓT mốc ngày / mã / số liệu trong các dòng dưới đây của văn bản. PHẢI đưa ĐỦ các ý "
            f"này vào đúng section (giữ nguyên số, ngày, mã):\n{listed}\n")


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

def _page_header(url_row: CrawlerUrl, title: str) -> str:
    """title: crawler_staging.title (tiêu đề extract chọn) — không dùng crawler_urls.title (tiêu đề lúc discover)."""
    code = url_row.airline.code
    airline_name = AIRLINES.get(code, {}).get("name", code)
    category_label = CATEGORY_LABEL.get(url_row.category, url_row.category)
    return (f"HÃNG: {airline_name}\nLOẠI TRANG: {category_label}\n"
            f"URL: {url_row.url}\nTIÊU ĐỀ: {title}\n")


def _part_prompt(head: str, number: int, total: int, seen: str, part: str) -> str:
    """Phần thứ number/total: phần không bắt đầu bằng 1 mục → nhắc mục đang mở để LLM ghi path đúng."""
    # phần bắt đầu bằng mục (kể cả mục lớn "Điều 8." của trang dài) → không nhắc mục đang mở: chạy thử D2c nhắc sai
    # "nằm tiếp trong 2.1… > 7.10" cho phần "Điều 8." → LLM dồn 8.1, 8.2.1 vào path của Điều 7
    starts_section = SECTION_START.match(part) or MAJOR_SECTION.match(part)
    context = _open_headings(seen) if not starts_section else []
    note = f" Phần này nằm tiếp trong mục: {' > '.join(context)} — dùng làm path." if context else ""
    return f"{head}PHẦN {number}/{total} của trang (chỉ trả sections).{note}\n\nVĂN BẢN:\n{part}"


def _sections_length(doc: dict) -> int:
    return sum(len(section["text"]) for section in doc.get("sections", []))
