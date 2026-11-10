"""
Bước 4 — LLM chuẩn hoá nội dung → JSON theo section (structured output), kèm kiểm tra số liệu.

So với PolicyLLMFormatter cũ (markdown tự do, cả trang 1 lần gọi, không kiểm tra):
  - JSON có schema: title, summary, scope (nội địa/quốc tế), effective_date, valid_until, sections[{path,text}]
    → ranh giới chunk chính xác + metadata lọc được ở Qdrant; trang khuyến mãi có thêm khối `promo`.
  - Bullet TỰ ĐỦ NGỮ CẢNH ("Hạng Economy Smart, chặng nội địa: 7 kg") — chunk tách khỏi bảng vẫn đúng nghĩa.
  - Trang dài chia theo tiêu đề trước khi gọi (gpt-4o-mini chỉ trả ~16k token → bản cũ bị cắt cụt im lặng).
  - Kiểm tra: tỉ lệ độ dài bất thường / LLM bảo trang dài là rỗng → NEEDS_REVIEW (kết quả quá ngắn thì tự format
    lại với phần nhỏ hơn trước).
  - Chạy song song có giới hạn (semaphore), ChatOpenAI tự retry khi gặp 429.

Schema đầu ra: app/schemas/kb_format.py · Prompt: steps/prompts.py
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
from app.services.data_pipeline.steps.prompts import PROMO_EXTRA, PROMPT_VERSION, SYSTEM_PROMPT

logger = logging.getLogger(__name__)
LLM_EMPTY_MAX_CHARS = 800      # trang trích được ≥ ngần này ký tự mà LLM bảo "không có nội dung" → NEEDS_REVIEW


# ── chia trang dài ───────────────────────────────────────────────────────────

# dòng mở đầu một mục: tiêu đề markdown, hoặc mục đánh số/chữ La Mã ("I. QUY ĐỊNH CHUNG", "2. Cung cấp…", "5.1. …")
SECTION_START = re.compile(r"^(#{1,3} |[IVX]{1,5}\. \S|\d{1,2}(\.\d{1,2})*\. \S)")


def _open_headings(text: str) -> list[str]:
    """Tiêu đề mục gần nhất (theo cấp) trước điểm cắt — để phần sau biết mình đang ở mục nào."""
    out: list[str] = []
    for line in text.split("\n"):
        if SECTION_START.match(line) and not line.startswith("# "):
            level = 1 if re.match(r"^(## |[IVX]{1,5}\. )", line) else 2
            out = out[: level - 1] + [line.lstrip("# ").strip()[:80]]
    return out


def split_parts(text: str, limit: int = FORMAT_PART_CHARS) -> list[str]:
    """Chia văn bản dài thành các phần ≤ limit ký tự, ưu tiên cắt ở đầu một mục; không cắt giữa bảng."""
    if len(text) <= limit:
        return [text]
    blocks, cur = [], []
    for line in text.split("\n"):
        if SECTION_START.match(line) and cur:
            blocks.append("\n".join(cur))
            cur = []
        cur.append(line)
    blocks.append("\n".join(cur))
    parts, buf = [], ""
    for b in blocks:
        while len(b) > limit:                       # 1 mục quá dài → cắt ở dòng không thuộc bảng
            lines, acc, cut = b.split("\n"), 0, 0
            for i, ln in enumerate(lines[:-1]):
                acc += len(ln) + 1
                if acc > limit:
                    break
                if not lines[i + 1].startswith("|"):
                    cut = acc
            cut = cut if cut > limit // 3 else limit
            if buf:
                parts.append(buf)
                buf = ""
            parts.append(b[:cut].rstrip("\n"))
            b = b[cut:].lstrip("\n")
        if len(buf) + len(b) + 1 > limit and buf:
            parts.append(buf)
            buf = b
        else:
            buf = f"{buf}\n{b}" if buf else b
    if buf:
        parts.append(buf)
    return parts


# ── kiểm tra số liệu ─────────────────────────────────────────────────────────

# số phải kết thúc bằng chữ số ("2024." cuối câu không dính sang chữ "đồng" của câu sau),
# giữa số và đơn vị tối đa 1 dấu cách (không phải xuống dòng)
DOC_URL = re.compile(r"\((https?://[^\s)]+)\)")      # link tài liệu "tên (https://...)"


def validate(source: str, doc: dict) -> dict:
    """Kiểm tra nhẹ sau format. Chỉ còn tỉ lệ độ dài (nghi LLM tóm tắt / làm dở); kiểm tra số liệu đã bỏ vì báo
    nhầm quá nhiều (bảng có đơn vị ở tiêu đề cột, viết tắt, ngày tháng, đổi cách viết số...)."""
    out_text = "\n".join(s["text"] for s in doc.get("sections", []))
    ratio = round(len(out_text) / max(len(source), 1), 2)
    issues = []
    if doc.get("is_substantive", True) and len(source) > 300 and not (
            LENGTH_RATIO_RANGE[0] <= ratio <= LENGTH_RATIO_RANGE[1]):
        issues.append("length_ratio")
    # link tài liệu bị LLM bỏ: chỉ ghi lại để soát (không chặn — link nằm ở phần menu/footer sót thì bỏ là đúng)
    links_dropped = sorted(set(DOC_URL.findall(source)) - set(DOC_URL.findall(out_text)))
    secs = doc.get("sections") or []
    return {"n_sections": len(secs), "max_section_chars": max((len(s["text"]) for s in secs), default=0),
            "length_ratio": ratio, "issues": issues, "prompt": PROMPT_VERSION, "links_dropped": links_dropped}


# ── gọi LLM ──────────────────────────────────────────────────────────────────

LlmCall = Callable[[type[BaseModel], str, str], Awaitable[tuple[BaseModel, int]]]


def openai_call() -> LlmCall:
    from langchain_openai import ChatOpenAI
    llm = ChatOpenAI(model=FORMAT_MODEL, temperature=0, max_retries=4, timeout=120)
    chains: dict = {}

    async def call(schema: type[BaseModel], system: str, user: str) -> tuple[BaseModel, int]:
        if schema not in chains:
            chains[schema] = llm.with_structured_output(schema, method="json_schema", include_raw=True)
        res = await chains[schema].ainvoke([("system", system), ("user", user)])
        if res.get("parsing_error") or res.get("parsed") is None:
            raise ValueError(f"LLM trả JSON không hợp lệ: {res.get('parsing_error')}")
        usage = getattr(res["raw"], "usage_metadata", None) or {}
        return res["parsed"], int(usage.get("total_tokens", 0))

    return call


from app.services.data_pipeline.steps.vision import IMAGE_TEXT_MARKER  # noqa: E402


class Formatter:
    def __init__(self, session: Session, opts: PipelineOptions, run_id: str | None = None,
                 llm_call: LlmCall | None = None):
        self.s, self.run_id, self.codes = session, run_id, opts.airlines
        self.force, self.limit, self.categories = opts.force, opts.limit, opts.categories   # None = mọi category
        self.call = llm_call or openai_call()
        self.stats = {"formatted": 0, "needs_review": 0, "llm_empty": 0, "error": 0, "tokens": 0}

    def _want(self, u: CrawlerUrl) -> bool:
        return not self.categories or u.category in self.categories

    def _todo(self, codes: list[str]) -> list[tuple[CrawlerStaging, CrawlerUrl]]:
        states = ["EXTRACTED"] + (["FORMATTED", "NEEDS_REVIEW", "CHUNKED", "INDEXED"] if self.force else [])
        q = (select(CrawlerStaging, CrawlerUrl).join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
             .where(CrawlerStaging.status.in_(states)).order_by(CrawlerUrl.id))
        rows = [(st, u) for st, u in self.s.exec(q).all() if u.airline.code in codes and self._want(u)]
        errs = (select(CrawlerStaging, CrawlerUrl).join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
                .where(CrawlerStaging.status == "ERROR").where(CrawlerStaging.error_stage == "format"))
        rows += [(st, u) for st, u in self.s.exec(errs).all() if u.airline.code in codes and self._want(u)]
        return rows[: self.limit] if self.limit else rows

    async def _format_one(self, st: CrawlerStaging, u: CrawlerUrl) -> tuple[dict, int]:
        code = u.airline.code
        is_promo = u.category == "promotion"
        system = SYSTEM_PROMPT + (PROMO_EXTRA if is_promo else "")
        head = (f"HÃNG: {AIRLINES.get(code, {}).get('name', code)}\nLOẠI TRANG: {CATEGORY_LABEL.get(u.category, u.category)}\n"
                f"URL: {u.url}\nTIÊU ĐỀ: {u.title or ''}\n")
        src = st.extracted_text or ""
        doc, tokens = await self._format_parts(src, system, head, is_promo, FORMAT_PART_CHARS)
        # gpt-4o-mini hay "lười" với trang dài nhiều mục: trả vài section rồi dừng → kết quả quá ngắn.
        # Gọi lại với phần nhỏ hơn (mỗi lần ít việc hơn), giữ bản dài hơn.
        out_len = sum(len(s["text"]) for s in doc.get("sections", []))
        if len(src) >= FORMAT_RETRY_MIN_CHARS and out_len < LENGTH_RATIO_RANGE[0] * len(src):
            logger.info("[format] %s: kết quả ngắn (%d/%d ký tự) → chia nhỏ và format lại", u.url, out_len, len(src))
            doc2, t2 = await self._format_parts(src, system, head, is_promo, FORMAT_RETRY_PART_CHARS)
            tokens += t2
            if sum(len(s["text"]) for s in doc2.get("sections", [])) > out_len:
                doc = doc2
        return doc, tokens

    async def _format_parts(self, src: str, system: str, head: str, is_promo: bool, limit: int) -> tuple[dict, int]:
        parts = split_parts(src, limit)
        schema = PromoPageDoc if is_promo else PageDoc
        first, tokens = await self.call(schema, system, f"{head}\nVĂN BẢN:\n{parts[0]}")
        doc = first.model_dump()
        seen = parts[0]
        for i, part in enumerate(parts[1:], start=2):
            ctx = _open_headings(seen) if not SECTION_START.match(part) else []
            note = f" Phần này nằm tiếp trong mục: {' > '.join(ctx)} — dùng làm path." if ctx else ""
            more, t = await self.call(PartDoc, system, f"{head}PHẦN {i}/{len(parts)} của trang (chỉ trả sections)."
                                                     f"{note}\n\nVĂN BẢN:\n{part}")
            seen += "\n" + part
            doc["sections"] += [s.model_dump() for s in more.sections]
            tokens += t
        doc["n_parts"] = len(parts)
        return doc, tokens

    async def run(self) -> dict:
        todo = self._todo(self.codes)
        logger.info("[format] %d trang cần LLM (model %s, %d luồng)", len(todo), FORMAT_MODEL, FORMAT_CONCURRENCY)
        sem = asyncio.Semaphore(FORMAT_CONCURRENCY)
        t0, done = time.monotonic(), 0

        async def job(st, u):
            nonlocal done
            async with sem:
                try:
                    doc, tokens = await self._format_one(st, u)
                    err = None
                except Exception as e:  # noqa: BLE001
                    doc, tokens, err = None, 0, f"{e.__class__.__name__}: {e}"
            now = datetime.now(timezone.utc)
            # ghi DB tuần tự trong event loop (không await giữa các lệnh session)
            if err:
                st.status, st.error_stage, st.error_message = "ERROR", "format", err[:2000]
                self.stats["error"] += 1
                logger.warning("[format] %s ✗ %s", u.url, err[:200])
            else:
                v = validate(st.extracted_text or "", doc)
                if (st.extracted_text or "").startswith(IMAGE_TEXT_MARKER):
                    v["issues"].append("from_image")      # chép từ ảnh: không có văn bản gốc để kiểm số → soát tay
                st.formatted, st.validation, st.tokens_used = doc, v, tokens
                st.format_model, st.formatted_at = FORMAT_MODEL, now
                st.error_stage = st.error_message = None
                empty = not doc.get("is_substantive", True) or not doc.get("sections")
                if empty:   # trang ngắn → bỏ; trang dài mà LLM bảo rỗng → soát tay, không bỏ âm thầm
                    long_page = len(st.extracted_text or "") >= LLM_EMPTY_MAX_CHARS
                    v["issues"] = ["llm_empty_long_page"] if long_page else []
                if empty and not v["issues"]:
                    st.status, st.skip_reason = "SKIPPED", "LLM_EMPTY"
                    self.stats["llm_empty"] += 1
                elif v["issues"]:
                    st.status = "NEEDS_REVIEW"
                    self.stats["needs_review"] += 1
                else:
                    st.status = "FORMATTED"
                    self.stats["formatted"] += 1
                self.stats["tokens"] += tokens
            st.pipeline_run_id = self.run_id or st.pipeline_run_id
            st.updated_at = now
            self.s.add(st)
            self.s.commit()
            done += 1
            if done % 20 == 0 or done == len(todo):
                logger.info("[format] %d/%d (%.0fs) %s", done, len(todo), time.monotonic() - t0, self.stats)

        await asyncio.gather(*(job(st, u) for st, u in todo))
        return dict(self.stats)