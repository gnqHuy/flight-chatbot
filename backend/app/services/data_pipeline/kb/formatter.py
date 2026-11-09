"""
Bước 4 — LLM chuẩn hoá nội dung → JSON theo section (structured output), kèm kiểm tra số liệu.

So với PolicyLLMFormatter cũ (markdown tự do, cả trang 1 lần gọi, không kiểm tra):
  - JSON có schema: title, summary, scope (nội địa/quốc tế), effective_date, valid_until, sections[{path,text}]
    → ranh giới chunk chính xác + metadata lọc được ở Qdrant; trang khuyến mãi có thêm khối `promo`.
  - Bullet TỰ ĐỦ NGỮ CẢNH ("Hạng Economy Smart, chặng nội địa: 7 kg") — chunk tách khỏi bảng vẫn đúng nghĩa.
  - Trang dài chia theo tiêu đề trước khi gọi (gpt-4o-mini chỉ trả ~16k token → bản cũ bị cắt cụt im lặng).
  - Kiểm tra: mọi con số có đơn vị trong output phải có trong input; tỉ lệ độ dài bất thường → NEEDS_REVIEW.
  - Chạy song song có giới hạn (semaphore), ChatOpenAI tự retry khi gặp 429.
"""
import asyncio
import logging
import re
import time
from datetime import datetime, timezone
from typing import Awaitable, Callable, Literal, Optional

from pydantic import BaseModel, Field
from sqlmodel import Session, select

from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.services.data_pipeline.kb.config import (
    AIRLINES, FORMAT_CONCURRENCY, FORMAT_MODEL, FORMAT_PART_CHARS, LENGTH_RATIO_RANGE, TIER_LABEL,
)

logger = logging.getLogger(__name__)
PROMPT_VERSION = "kb-format-v1"


# ── schema đầu ra ────────────────────────────────────────────────────────────

class Section(BaseModel):
    path: list[str] = Field(description="Tiêu đề mục từ lớn đến nhỏ, KHÔNG gồm tiêu đề trang. Ví dụ "
                                        "['Tiêu chuẩn hành lý xách tay', 'Hạng Phổ thông']")
    text: str = Field(description="Nội dung mục, mỗi ý một dòng bắt đầu bằng '- ', mỗi ý tự hiểu được khi đứng "
                                  "một mình. Câu hỏi thường gặp: 'Hỏi: ...\\nĐáp: ...'")


class Route(BaseModel):
    from_code: Optional[str] = Field(description="Mã IATA điểm đi, vd HAN; null nếu không rõ")
    to_code: Optional[str] = Field(description="Mã IATA điểm đến, vd DAD; null nếu không rõ")


class Promo(BaseModel):
    promo_name: str
    promo_code: Optional[str] = Field(description="Mã nhập khi thanh toán; null nếu không có")
    booking_start: Optional[str] = Field(description="Ngày bắt đầu đặt vé YYYY-MM-DD; null nếu không ghi")
    booking_end: Optional[str] = Field(description="Ngày kết thúc đặt vé YYYY-MM-DD; null nếu không ghi")
    travel_start: Optional[str] = Field(description="Ngày bắt đầu bay YYYY-MM-DD; null nếu không ghi")
    travel_end: Optional[str] = Field(description="Ngày kết thúc bay YYYY-MM-DD; null nếu không ghi")
    routes: list[Route] = Field(description="Các chặng áp dụng nếu trang liệt kê cụ thể; [] nếu không")
    markets: list[str] = Field(description="Thị trường/quốc gia áp dụng nếu nêu chung, vd ['Hàn Quốc']; [] nếu không")
    fare_classes: list[str] = Field(description="Hạng vé áp dụng, vd ['Economy']; [] nếu không nêu")
    discount_text: Optional[str] = Field(description="Mức ưu đãi, vd 'giảm 30%', 'đồng giá 499.000 VND'")
    conditions: str = Field(description="Điều kiện áp dụng chính, tóm gọn")


class PageDoc(BaseModel):
    title: str
    summary: str = Field(description="1–2 câu (≤ 40 từ): trang nói về gì, của hãng nào")
    is_substantive: bool = Field(description="false nếu trang không có thông tin thực chất (chỉ danh sách link, "
                                             "lời chào, trang lỗi) — khi đó sections = []")
    scope: Literal["domestic", "international", "both", "unknown"]
    effective_date: Optional[str] = Field(description="Ngày bắt đầu hiệu lực YYYY-MM-DD nếu trang ghi rõ; null")
    valid_until: Optional[str] = Field(description="Ngày hết hiệu lực YYYY-MM-DD nếu trang ghi rõ; null")
    sections: list[Section]


class PromoPageDoc(PageDoc):
    promo: Optional[Promo] = Field(description="Thông tin chương trình khuyến mãi; null nếu trang không phải "
                                               "1 chương trình cụ thể")


class PartDoc(BaseModel):
    sections: list[Section]


SYSTEM_PROMPT = """Bạn chuẩn hoá nội dung trang web của hãng hàng không để nạp vào kho tri thức RAG tiếng Việt.

NGUYÊN TẮC BẮT BUỘC
1. Chỉ dùng thông tin có trong văn bản. KHÔNG thêm, KHÔNG suy diễn, KHÔNG bỏ sót quy định.
   Giữ NGUYÊN mọi con số, đơn vị, số tiền, mã hạng vé, tên riêng (7 kg, 56 x 36 x 23 cm, 200.000 VND, SkyBoss).
2. Bỏ phần còn sót không phải nội dung chính: menu, nút bấm, "Xem thêm", lời mời đặt vé chung chung, bản quyền.
3. Chia theo tiêu đề gốc (dòng bắt đầu bằng #) thành các section; `path` là chuỗi tiêu đề từ lớn đến nhỏ.
4. MỖI Ý PHẢI TỰ HIỂU ĐƯỢC KHI ĐỨNG MỘT MÌNH: luôn ghi rõ chủ thể (hạng vé, chặng nội địa/quốc tế, đối tượng
   hành khách) thay cho "hạng này", "như trên", "trường hợp này".
5. Bảng (dòng dạng "| ô | ô |"): mỗi dòng dữ liệu → một ý "- <tên dòng>, <tiêu đề cột>: <giá trị>; ...".
   [Bao gồm] → "có", [Không bao gồm] → "không có".
   Ví dụ: "- Hạng Economy Smart, chặng nội địa: hành lý xách tay 1 kiện, 7 kg."
6. Câu hỏi thường gặp (dòng "### <câu hỏi>"): mỗi câu hỏi là MỘT section riêng, path kết thúc bằng câu hỏi,
   text dạng "Hỏi: <câu hỏi>\\nĐáp: <câu trả lời>".
7. Văn bản có cả tiếng Việt và tiếng Anh cùng nội dung → chỉ giữ tiếng Việt.
8. Không dùng in đậm/nghiêng, không dùng bảng, không emoji, không link.
9. Ngày tháng dạng YYYY-MM-DD; nếu văn bản không ghi năm thì để null (không đoán).
10. scope: phạm vi áp dụng của nội dung — domestic (nội địa), international (quốc tế), both, unknown."""

PROMO_EXTRA = """
TRANG KHUYẾN MÃI: điền thêm khối `promo`. routes: chỉ khi trang nêu chặng cụ thể (đổi tên thành phố sang mã IATA:
Hà Nội HAN, TP.HCM SGN, Đà Nẵng DAD, Phú Quốc PQC, Nha Trang CXR, Đà Lạt DLI, Hải Phòng HPH, Huế HUI,
Quy Nhơn UIH, Cần Thơ VCA, Vinh VII, Thanh Hoá THD...). valid_until = booking_end nếu có, nếu không = travel_end."""


# ── chia trang dài ───────────────────────────────────────────────────────────

def split_parts(text: str, limit: int = FORMAT_PART_CHARS) -> list[str]:
    if len(text) <= limit:
        return [text]
    blocks, cur = [], []
    for line in text.split("\n"):
        if re.match(r"^#{1,2} ", line) and cur:
            blocks.append("\n".join(cur))
            cur = []
        cur.append(line)
    blocks.append("\n".join(cur))
    parts, buf = [], ""
    for b in blocks:
        while len(b) > limit:                       # 1 khối quá dài → cắt theo đoạn
            cut = b.rfind("\n", 0, limit)
            cut = cut if cut > limit // 2 else limit
            if buf:
                parts.append(buf)
                buf = ""
            parts.append(b[:cut])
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
NUM_UNIT = re.compile(
    r"(\d(?:[\d.,]*\d)?)[ \u00a0]?(kg|g|cm|mm|ml|lít|l|wh|usd|vnd|vnđ|đồng|đ|%|giờ|phút|ngày|tuần|tháng|tuổi|kiện|"
    r"chiếc|km)(?![a-zà-ỹ0-9])", re.I)
UNIT_ALIAS = {"vnđ": "vnd", "đồng": "vnd", "đ": "vnd", "lít": "l"}


def _num_tokens(text: str) -> set[str]:
    out = set()
    for num, unit in NUM_UNIT.findall(text or ""):
        n = re.sub(r"[.,](?=\d{3}\b)", "", num).replace(",", ".").rstrip(".,")
        u = unit.lower()
        out.add(f"{n}{UNIT_ALIAS.get(u, u)}")
    return out


def validate(source: str, doc: dict) -> dict:
    out_text = "\n".join(s["text"] for s in doc.get("sections", []))
    promo = doc.get("promo") or {}
    out_all = " | ".join([out_text, promo.get("discount_text") or "", promo.get("conditions") or ""])
    missing = sorted(_num_tokens(out_all) - _num_tokens(source))
    ratio = round(len(out_text) / max(len(source), 1), 2)
    issues = []
    if missing:
        issues.append("numbers_not_in_source")
    if doc.get("is_substantive", True) and len(source) > 300 and not (
            LENGTH_RATIO_RANGE[0] <= ratio <= LENGTH_RATIO_RANGE[1]):
        issues.append("length_ratio")
    return {"missing_numbers": missing, "length_ratio": ratio, "issues": issues, "prompt": PROMPT_VERSION}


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


class Formatter:
    def __init__(self, session: Session, run_id: str | None = None, force: bool = False,
                 limit: int | None = None, llm_call: LlmCall | None = None):
        self.s, self.run_id, self.force, self.limit = session, run_id, force, limit
        self.call = llm_call or openai_call()
        self.stats = {"formatted": 0, "needs_review": 0, "llm_empty": 0, "error": 0, "tokens": 0}

    def _todo(self, codes: list[str]) -> list[tuple[CrawlerStaging, CrawlerUrl]]:
        states = ["EXTRACTED"] + (["FORMATTED", "NEEDS_REVIEW", "CHUNKED", "INDEXED"] if self.force else [])
        q = (select(CrawlerStaging, CrawlerUrl).join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
             .where(CrawlerStaging.status.in_(states)).order_by(CrawlerUrl.id))
        rows = [(st, u) for st, u in self.s.exec(q).all() if u.airline.code in codes]
        errs = (select(CrawlerStaging, CrawlerUrl).join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
                .where(CrawlerStaging.status == "ERROR").where(CrawlerStaging.error_stage == "format"))
        rows += [(st, u) for st, u in self.s.exec(errs).all() if u.airline.code in codes]
        return rows[: self.limit] if self.limit else rows

    async def _format_one(self, st: CrawlerStaging, u: CrawlerUrl) -> tuple[dict, int]:
        code = u.airline.code
        is_promo = u.tier == "promotion"
        system = SYSTEM_PROMPT + (PROMO_EXTRA if is_promo else "")
        head = (f"HÃNG: {AIRLINES.get(code, {}).get('name', code)}\nLOẠI TRANG: {TIER_LABEL.get(u.tier, u.tier)}\n"
                f"URL: {u.url}\nTIÊU ĐỀ: {u.title or ''}\n")
        parts = split_parts(st.extracted_text or "")
        schema = PromoPageDoc if is_promo else PageDoc
        first, tokens = await self.call(schema, system, f"{head}\nVĂN BẢN:\n{parts[0]}")
        doc = first.model_dump()
        for i, part in enumerate(parts[1:], start=2):
            more, t = await self.call(PartDoc, system, f"{head}PHẦN {i}/{len(parts)} của trang (chỉ trả sections)."
                                                     f"\n\nVĂN BẢN:\n{part}")
            doc["sections"] += [s.model_dump() for s in more.sections]
            tokens += t
        doc["n_parts"] = len(parts)
        return doc, tokens

    async def run(self, codes: list[str]) -> dict:
        todo = self._todo(codes)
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
                st.formatted, st.validation, st.tokens_used = doc, v, tokens
                st.format_model, st.formatted_at = FORMAT_MODEL, now
                st.error_stage = st.error_message = None
                if not doc.get("is_substantive", True) or not doc.get("sections"):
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
