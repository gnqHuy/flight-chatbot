"""
Bước 5 — JSON đã format → chunk (bảng kb_chunks) + dòng khuyến mãi có cấu trúc (flight_promotions).

So với ingester cũ (cắt cứng 1.200 ký tự):
  - 1 section = 1 chunk nếu vừa (≤ ~420 token); section nhỏ gộp với section anh em cùng mục cha;
    section lớn cắt theo DÒNG/Ý (không cắt giữa 1 ý), mỗi phần kèm `parent_text` (đoạn xung quanh) để LLM
    trả lời đủ điều kiện liền kề.
  - Câu hỏi thường gặp: mỗi cặp hỏi–đáp luôn là 1 chunk riêng.
  - Khuyến mãi: thêm 1 chunk "thẻ chương trình" (tên, mã, thời gian đặt/bay, chặng, mức ưu đãi).
  - embed_text = tiền tố ngữ cảnh [Hãng | Loại | Trang > Mục | phạm vi] + tóm tắt trang + nội dung.
  - Metadata: airline, category, scope, valid_until(_int), priority, section, url... → lọc ở Qdrant.
Đọc: crawler_staging FORMATTED (+ NEEDS_REVIEW khi include_review, + đã chunk khi force).
Ghi: kb_chunks (xoá chunk cũ của trang rồi thêm), flight_promotions (trang khuyến mãi), crawler_staging CHUNKED.
"""
import logging
import re
import uuid
from datetime import date, datetime, timezone

from sqlmodel import Session, delete, select

from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.flight_promotion import FlightPromotion
from app.database.models.kb_chunk import KbChunk
from app.services.data_pipeline.config import (
    AIRLINES, CHARS_PER_TOKEN, CHUNK_MAX_TOKENS, CHUNK_MIN_TOKENS, NO_EXPIRY, PARENT_MAX_TOKENS, SCOPE_LABEL,
    CATEGORY_LABEL, CATEGORY_PRIORITY,
)
from app.services.data_pipeline.options import PipelineOptions
from app.services.data_pipeline import runs, storage
from app.services.data_pipeline.promo import sync as promo_sync   # module: promo/sync import ngược chunker

logger = logging.getLogger(__name__)

NAMESPACE = uuid.UUID("6f1c2a52-6f0e-4f7e-9a3b-6c1f0d2b9e11")   # id chunk = uuid5(NAMESPACE, "url#i") — ổn định
LOWEST_PRIORITY = 9                  # category không có trong CATEGORY_PRIORITY
PROMO_CODE_MAX_CHARS = 50            # độ dài cột flight_promotions.promo_code
URL_IN_PARENS = re.compile(r"\s*\(https?://[^\s)]+\)")
HEADING = re.compile(r"^\s*#{1,6}\s+(.+?)\s*#*\s*$")
HEADING_AFTER_FIRST_LINE = re.compile(r"\n\s*#{1,6}\s")
SENTENCE_END = re.compile(r"(?<=[.!?;])\s+")
# "Thời gian áp dụng: 01/01/2026 – 31/12/2026", "Hiệu lực từ 1/1/2026 đến hết 31/3/2026"
APPLY_DATES = re.compile(r"(?:Thời gian áp dụng|Hiệu lực)\s*:?\s*(?:từ\s*)?(\d{1,2}/\d{1,2}/\d{4})\s*"
                         r"(?:[–-]|đến(?: hết)?)\s*(\d{1,2}/\d{1,2}/\d{4})", re.I)
PROMO_CARD_PATH = ["Thông tin chương trình"]


class Chunker:
    """Bước chunk: chia trang đã format thành kb_chunks, dựng dòng flight_promotions cho trang khuyến mãi."""
    def __init__(self, session: Session, opts: PipelineOptions, run_id: str | None = None):
        """Nhận tham số lần chạy."""
        self.session, self.run_id, self.codes = session, run_id, opts.airlines
        self.force, self.include_review = opts.force, opts.include_review
        self.categories = opts.categories                                # None = mọi category
        self.url_ids = opts.url_ids                                      # None = mọi URL
        self.stats = {"pages": 0, "chunks": 0, "promotions": 0, "promo_no_data": 0}

    def run(self) -> dict:
        """Chunk mọi trang thoả điều kiện, mỗi trang commit riêng."""
        rows = self.session.exec(self._query()).all()
        storage.require_kb_titles([(staging, url_row) for staging, url_row in rows
                                   if self._wanted(staging, url_row, url_row.airline.code)], "chunk")
        for number, (staging, url_row) in enumerate(rows):
            runs.raise_if_cancelled(self.run_id)          # mỗi trang commit riêng → dừng giữa 2 trang an toàn
            code = url_row.airline.code
            if self._wanted(staging, url_row, code):
                self._chunk_page(staging, url_row, code)
            runs.report_progress(self.run_id, "chunk", number + 1, len(rows))
        logger.info("[chunk] %s", self.stats)
        return dict(self.stats)

    def _wanted(self, staging: CrawlerStaging, url_row: CrawlerUrl, code: str) -> bool:
        """Trang có thuộc hãng / URL / loại trang của lần chạy không."""
        if code not in self.codes or not staging.formatted:
            return False
        if self.url_ids is not None and url_row.id not in self.url_ids:
            return False
        return not self.categories or url_row.category in self.categories

    def _query(self):
        """Truy vấn trang theo trạng thái cần chunk."""
        states = ["FORMATTED"]
        if self.include_review:
            states += ["NEEDS_REVIEW"]
        if self.force:
            states += ["CHUNKED", "INDEXED"]
        return (select(CrawlerStaging, CrawlerUrl)
                .join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
                .where(CrawlerStaging.status.in_(states)))

    def _chunk_page(self, staging: CrawlerStaging, url_row: CrawlerUrl, code: str) -> None:
        """Chunk một trang (áp dụng sửa tay của admin, đánh dấu ẩn) và ghi DB."""
        promotion = self._promotion_of(url_row)
        # admin sửa khuyến mãi → thẻ "Thông tin chương trình" + valid_until dùng giá trị admin, không phải của LLM
        doc = promo_sync.with_overrides(staging.formatted, promotion.manual_overrides if promotion else None)
        chunks = build_chunks(doc, url_row, code, "page", staging.title or "")
        if promo_sync.is_hidden(url_row.is_active, bool(promotion and promotion.hidden)):
            for chunk in chunks:
                chunk["meta"]["hidden"] = True       # chỉ thêm khi ẩn: chunk thường giữ payload như cũ
        self.session.exec(delete(KbChunk).where(KbChunk.url_id == url_row.id))
        for chunk in chunks:
            self.session.add(KbChunk(url_id=url_row.id, airline=code, category=url_row.category, **chunk))
        if url_row.category == "promotion":
            written = _upsert_promotion(self.session, url_row, doc, staging.extracted_text or "", staging.title or "")
            self.stats["promotions" if written else "promo_no_data"] += 1
        staging.status, staging.n_chunks, staging.indexed_at = "CHUNKED", len(chunks), None
        staging.pipeline_run_id = self.run_id or staging.pipeline_run_id
        staging.updated_at = datetime.now(timezone.utc)
        self.session.add(staging)
        self.session.commit()
        self.stats["pages"] += 1
        self.stats["chunks"] += len(chunks)

    def _promotion_of(self, url_row: CrawlerUrl) -> FlightPromotion | None:
        """Dòng flight_promotions của trang khuyến mãi."""
        if url_row.category != "promotion":
            return None
        return self.session.exec(select(FlightPromotion).where(FlightPromotion.url_id == url_row.id)).first()


# ── dựng chunk ────────────────────────────────────────────────────────────────────────────────────────────────

def build_chunks(doc: dict, url_row: CrawlerUrl, code: str, doc_type: str, page_title: str = "") -> list[dict]:
    """JSON 1 trang → danh sách chunk (cột của kb_chunks: id, text, parent_text, embed_text, meta…).
    page_title: crawler_staging.title (KHÔNG dùng crawler_urls.title — tiêu đề lúc discover, import ghi đè)."""
    title = doc.get("title") or page_title
    scope = doc.get("scope") or "unknown"
    if url_row.category == "promotion":
        valid_until = promo_valid_until(doc)
    else:
        valid_until = _date_str(doc.get("valid_until"))
    page = {
        "title": title, "scope": scope, "valid_until": valid_until,
        "valid_until_int": int(valid_until.replace("-", "")) if valid_until else NO_EXPIRY,
        "airline_name": AIRLINES.get(code, {}).get("name", code),
        "summary": (doc.get("summary") or "").strip(),
    }
    pieces = _pieces(doc, url_row, title)
    return [_chunk(i, path, text, parent, doc, url_row, code, doc_type, page)
            for i, (path, text, parent) in enumerate(pieces)]


def _pieces(doc: dict, url_row: CrawlerUrl, title: str) -> list[tuple[list[str], str, str | None]]:
    """(path, text, parent_text) theo thứ tự: thẻ chương trình (khuyến mãi) → các section (gộp nhỏ, cắt lớn)."""
    pieces: list[tuple[list[str], str, str | None]] = []
    if url_row.category == "promotion" and doc.get("promo"):
        pieces.append((PROMO_CARD_PATH, _promo_card(doc["promo"]), None))
    for section in _merge_small(_split_headings(doc.get("sections") or [], title)):
        if ntok(section["text"]) <= CHUNK_MAX_TOKENS:
            pieces.append((section["path"], section["text"], None))
            continue
        parts = _split_large(section["text"])
        for i, part in enumerate(parts):
            parent = _parent_window(parts, i) if len(parts) > 1 else None
            pieces.append((section["path"], part, parent))
    return pieces


def _chunk(i: int, path: list[str], text: str, parent: str | None, doc: dict, url_row: CrawlerUrl, code: str,
           doc_type: str, page: dict) -> dict:
    """Một chunk dạng dict: header, nội dung, metadata cho payload Qdrant."""
    section = " > ".join(path)
    category_label = CATEGORY_LABEL.get(url_row.category, url_row.category)
    header_parts = [page["airline_name"], category_label,
                    f"{page['title']} > {section}" if section else page["title"],
                    SCOPE_LABEL.get(page["scope"], "")]
    header = " | ".join(part for part in header_parts if part)
    body = URL_IN_PARENS.sub("", text)        # link tài liệu: giữ trong text/parent_text, bỏ khỏi vector
    if page["summary"]:
        embed_text = f"[{header}]\n{page['summary']}\n{body}"
    else:
        embed_text = f"[{header}]\n{body}"
    meta = {
        "airline": code, "airline_name": page["airline_name"], "category": url_row.category,
        "scope": page["scope"], "title": page["title"], "section": section, "source_url": url_row.url,
        "url_id": url_row.id, "doc_type": doc_type, "effective_date": doc.get("effective_date"),
        "valid_until": page["valid_until"], "valid_until_int": page["valid_until_int"],
        "priority": CATEGORY_PRIORITY.get(url_row.category, LOWEST_PRIORITY), "is_faq": _is_faq(text),
        "chunk_index": i,
    }
    return {
        "id": uuid.uuid5(NAMESPACE, f"{url_row.url}#{i}"), "chunk_index": i, "section_path": section,
        "text": text, "parent_text": parent, "embed_text": embed_text, "meta": meta,
        "token_count": ntok(embed_text), "valid_until": page["valid_until"],
    }


def _split_headings(sections: list[dict], title: str) -> list[dict]:
    """Phòng khi LLM viết dòng tiêu đề (#, ##) bên trong `text` thay vì tách section: tách lại theo các dòng đó,
    tên mục đưa vào path. Dòng tiêu đề trùng tiêu đề trang thì bỏ."""
    out: list[dict] = []
    for section in sections:
        base_path, text = list(section.get("path") or []), section.get("text") or ""
        has_heading = HEADING.search(text.split("\n", 1)[0]) or HEADING_AFTER_FIRST_LINE.search(text)
        if not has_heading:
            out.append(section)
            continue
        path, buffer = base_path, []
        for line in text.split("\n"):
            match = HEADING.match(line)
            if not match:
                buffer.append(line)
                continue
            _append_if_text(out, path, buffer)
            buffer = []
            if not _same_heading(match.group(1), title):
                path = base_path + [match.group(1)]
        _append_if_text(out, path, buffer)
    return out


def _append_if_text(out: list[dict], path: list[str], lines: list[str]) -> None:
    """Thêm mục vào danh sách nếu có chữ."""
    text = "\n".join(lines).strip()
    if text:
        out.append({"path": path, "text": text})


def _same_heading(a: str, b: str) -> bool:
    """Tiêu đề trùng (chứa nhau, không phân biệt hoa thường) — vd dòng "# Hành lý" trong trang "Hành lý xách tay"."""
    a, b = a.lower().strip(), b.lower().strip()
    return bool(a) and (a in b or b in a)


def _merge_small(sections: list[dict]) -> list[dict]:
    """Gộp section nhỏ (< CHUNK_MIN_TOKENS) vào section kế trước cùng mục cấp 1, miễn tổng ≤ CHUNK_MAX_TOKENS.
    Không gộp hỏi–đáp. Section sau mang tên mục riêng → thêm dòng "Tên mục:" trước nội dung."""
    merged: list[dict] = []
    for section in sections:
        path, text = list(section.get("path") or []), (section.get("text") or "").strip()
        if not text:
            continue
        last = merged[-1] if merged else None
        if last and _can_merge(last, path, text):
            label = path[-1] if path and path != last["path"] else ""
            last["text"] += "\n" + (f"{label}:\n" if label else "") + text
            last["path"] = _common_prefix(last["path"], path) or last["path"][:1]
        else:
            merged.append({"path": path, "text": text})
    return merged


def _can_merge(last: dict, path: list[str], text: str) -> bool:
    """Mục mới có được gộp vào mục trước không (mục trước ngắn, cùng mục cấp 1, không phải FAQ)."""
    if _is_faq(text) or _is_faq(last["text"]):
        return False
    last_tokens = ntok(last["text"])
    return (last_tokens < CHUNK_MIN_TOKENS and last_tokens + ntok(text) <= CHUNK_MAX_TOKENS
            and last["path"][:1] == path[:1])


def _common_prefix(a: list[str], b: list[str]) -> list[str]:
    """Phần đầu chung của hai đường dẫn mục."""
    prefix = []
    for x, y in zip(a, b):
        if x != y:
            break
        prefix.append(x)
    return prefix


def _split_large(text: str) -> list[str]:
    """Cắt section lớn theo dòng (mỗi dòng = 1 ý), dòng quá dài cắt theo câu."""
    units: list[str] = []
    for line in text.split("\n"):
        if ntok(line) <= CHUNK_MAX_TOKENS:
            units.append(line)
        else:
            units += [sentence for sentence in SENTENCE_END.split(line) if sentence]
    parts, buffer = [], []
    for unit in units:
        if buffer and ntok("\n".join(buffer + [unit])) > CHUNK_MAX_TOKENS:
            parts.append("\n".join(buffer))
            buffer = []
        buffer.append(unit)
    if buffer:
        parts.append("\n".join(buffer))
    return [part.strip() for part in parts if part.strip()]


def _parent_window(parts: list[str], i: int) -> str:
    """Đoạn xung quanh phần i (trước + nó + sau), giới hạn PARENT_MAX_TOKENS."""
    text = "\n".join(parts[max(0, i - 1): i + 2])
    limit = int(PARENT_MAX_TOKENS * CHARS_PER_TOKEN)
    if len(text) <= limit:
        return text
    return "\n".join(parts[i: i + 2])[:limit]         # quá dài → bỏ phần trước, cắt cứng


def _is_faq(text: str) -> bool:
    """Nội dung có phải dạng "Hỏi: … Đáp: …" không."""
    return text.lstrip().startswith("Hỏi:")


# ── khuyến mãi ────────────────────────────────────────────────────────────────────────────────────────────────

def _promo_card(promo: dict) -> str:
    """Thẻ "Chương trình khuyến mãi" dạng chữ đặt đầu chunk của trang khuyến mãi."""
    routes = ", ".join(f"{route.get('from_code') or '?'}–{route.get('to_code') or '?'}"
                       for route in promo.get("routes") or [])
    lines = [f"Chương trình khuyến mãi: {promo.get('promo_name')}"]
    if promo.get("discount_text"):
        lines.append(f"- Ưu đãi: {promo['discount_text']}")
    lines.append(f"- Mã khuyến mãi: {promo.get('promo_code') or 'không cần mã'}")
    lines.append(f"- Thời gian đặt vé: {_dmy_or_unknown(promo.get('booking_start'))} – "
                 f"{_dmy_or_unknown(promo.get('booking_end'))}")
    lines.append(f"- Thời gian bay: {_dmy_or_unknown(promo.get('travel_start'))} – "
                 f"{_dmy_or_unknown(promo.get('travel_end'))}")
    if routes:
        lines.append(f"- Chặng áp dụng: {routes}")
    if promo.get("markets"):
        lines.append(f"- Thị trường: {', '.join(promo['markets'])}")
    if promo.get("fare_classes"):
        lines.append(f"- Hạng vé: {', '.join(promo['fare_classes'])}")
    if promo.get("conditions"):
        lines.append(f"- Điều kiện: {promo['conditions']}")
    return "\n".join(lines)


def promo_valid_until(doc: dict) -> str | None:
    """Hạn của trang khuyến mãi: hạn đặt vé → hạn bay → valid_until của trang (yyyy-mm-dd)."""
    promo = doc.get("promo") or {}
    for key in ("booking_end", "travel_end"):
        if parse_date(promo.get(key)):
            return str(parse_date(promo.get(key)))
    return _date_str(doc.get("valid_until"))


def _upsert_promotion(session: Session, url_row: CrawlerUrl, doc: dict, text: str = "", page_title: str = "") -> bool:
    """1 trang khuyến mãi = 1 dòng flight_promotions. LLM không điền khối promo (coi trang không phải 1 chương
    trình) → vẫn tạo dòng từ tiêu đề + tóm tắt: trang nào ở luồng khuyến mãi cũng là 1 ưu đãi. Thiếu ngày → lấy
    "Thời gian áp dụng: dd/mm/yyyy – dd/mm/yyyy" trong văn bản (popup VN luôn có dòng này).
    Cổng chất lượng: không có ngày nào VÀ không có mức giảm / mã → KHÔNG ghi dòng mới (bài tin tức, trang giới thiệu
    lọt vào danh sách — gợi ý cho người tìm vé sẽ vô nghĩa); chunk vẫn giữ để chatbot trả lời được. Dòng đã có
    (admin sửa tay / lần chạy trước) giữ nguyên."""
    if doc.get("is_substantive") is False:
        return False
    promo = dict(doc.get("promo") or {})
    promo["promo_name"] = promo.get("promo_name") or page_title or doc.get("title")
    if not promo["promo_name"]:
        return False
    if not promo.get("booking_end"):
        _fill_dates_from_text(promo, text)
    row = session.exec(select(FlightPromotion).where(FlightPromotion.url_id == url_row.id)).first()
    if row is None and not has_promo_data(promo):
        logger.info("[chunk] khuyến mãi không có ngày / mức giảm / mã → không ghi flight_promotions: %s", url_row.url)
        return False
    if row is None:
        row = FlightPromotion(airline_id=url_row.airline_id, url_id=url_row.id, url=url_row.url,
                              promo_name=promo["promo_name"])
    _fill_promotion_row(row, promo, doc)
    promo_sync.apply_to_row(row, row.manual_overrides)     # trường admin sửa tay: giữ nguyên giá trị admin
    session.add(row)
    return True


def has_promo_data(promo: dict) -> bool:
    """Có ít nhất 1 ngày (đặt / bay) hoặc mức giảm / mã khuyến mãi."""
    dates = [parse_date(promo.get(key)) for key in ("booking_start", "booking_end", "travel_start", "travel_end")]
    return any(dates) or bool(promo.get("discount_text") or promo.get("promo_code"))


def _fill_dates_from_text(promo: dict, text: str) -> None:
    """Điền ngày đặt vé từ dòng "Thời gian áp dụng" khi LLM không điền."""
    match = APPLY_DATES.search(text or "")
    if match:
        promo["booking_start"] = promo.get("booking_start") or _dmy_to_iso(match.group(1))
        promo["booking_end"] = _dmy_to_iso(match.group(2))


def _fill_promotion_row(row: FlightPromotion, promo: dict, doc: dict) -> None:
    """Ghi thông tin khuyến mãi vào dòng flight_promotions."""
    row.promo_name = promo["promo_name"]
    row.promo_code = (promo.get("promo_code") or None) and promo["promo_code"][:PROMO_CODE_MAX_CHARS]
    row.booking_start_date = parse_date(promo.get("booking_start"))
    row.booking_end_date = parse_date(promo.get("booking_end"))
    row.travel_start_date = parse_date(promo.get("travel_start"))
    row.travel_end_date = parse_date(promo.get("travel_end"))
    row.scope = doc.get("scope") or "unknown"
    row.routes = [{"from": route.get("from_code"), "to": route.get("to_code")}
                  for route in promo.get("routes") or [] if route.get("from_code") or route.get("to_code")]
    row.markets, row.fare_classes = promo.get("markets") or [], promo.get("fare_classes") or []
    row.discount_text = promo.get("discount_text")
    row.description = doc.get("summary") or ""
    row.conditions = promo.get("conditions") or ""
    row.updated_at = datetime.now(timezone.utc)


# ── tiện ích ──────────────────────────────────────────────────────────────────────────────────────────────────

def ntok(text: str) -> int:
    """Ước lượng số token (CHARS_PER_TOKEN ký tự / token), luôn ≥ 1."""
    return int(len(text or "") / CHARS_PER_TOKEN) + 1


def parse_date(value) -> date | None:
    """'yyyy-mm-dd…' → date; rỗng / sai định dạng → None."""
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _date_str(value) -> str | None:
    """Ngày dạng YYYY-MM-DD, không đọc được thì None."""
    parsed = parse_date(value)
    return str(parsed) if parsed else None


def _dmy_or_unknown(value) -> str:
    """Ngày dạng dd/mm/yyyy, không có thì "không ghi"."""
    parsed = parse_date(value)
    return parsed.strftime("%d/%m/%Y") if parsed else "không ghi"


def _dmy_to_iso(text: str) -> str | None:
    """'dd/mm/yyyy' → 'yyyy-mm-dd'."""
    try:
        return datetime.strptime(text, "%d/%m/%Y").strftime("%Y-%m-%d")
    except ValueError:
        return None
