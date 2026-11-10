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

logger = logging.getLogger(__name__)
NAMESPACE = uuid.UUID("6f1c2a52-6f0e-4f7e-9a3b-6c1f0d2b9e11")


URL_IN_PARENS = re.compile(r"\s*\(https?://[^\s)]+\)")


def ntok(text: str) -> int:
    return int(len(text or "") / CHARS_PER_TOKEN) + 1


def parse_date(s) -> date | None:
    if not s:
        return None
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _is_faq(text: str) -> bool:
    return text.lstrip().startswith("Hỏi:")


def _common_prefix(a: list[str], b: list[str]) -> list[str]:
    out = []
    for x, y in zip(a, b):
        if x != y:
            break
        out.append(x)
    return out


def _merge_small(sections: list[dict]) -> list[dict]:
    max_c = CHUNK_MAX_TOKENS
    merged: list[dict] = []
    for s in sections:
        path, text = list(s.get("path") or []), (s.get("text") or "").strip()
        if not text:
            continue
        last = merged[-1] if merged else None
        if (last and not _is_faq(text) and not _is_faq(last["text"]) and ntok(last["text"]) < CHUNK_MIN_TOKENS
                and ntok(last["text"]) + ntok(text) <= max_c and last["path"][:1] == path[:1]):
            label = path[-1] if path and path != last["path"] else ""
            last["text"] += "\n" + (f"{label}:\n" if label else "") + text
            last["path"] = _common_prefix(last["path"], path) or last["path"][:1]
        else:
            merged.append({"path": path, "text": text})
    return merged


HEADING = re.compile(r"^\s*#{1,6}\s+(.+?)\s*#*\s*$")


def _split_headings(sections: list[dict], title: str) -> list[dict]:
    """Phòng khi LLM viết dòng tiêu đề (#, ##) bên trong `text` thay vì tách section: tách lại theo các dòng đó,
    tên mục đưa vào path. Dòng tiêu đề trùng tiêu đề trang thì bỏ."""
    def same(a: str, b: str) -> bool:
        a, b = a.lower().strip(), b.lower().strip()
        return bool(a) and (a in b or b in a)

    out: list[dict] = []
    for s in sections:
        base, text = list(s.get("path") or []), s.get("text") or ""
        if not HEADING.search(text.split("\n", 1)[0]) and not re.search(r"\n\s*#{1,6}\s", text):
            out.append(s)
            continue
        path, buf = base, []
        for line in text.split("\n"):
            m = HEADING.match(line)
            if not m:
                buf.append(line)
                continue
            if "\n".join(buf).strip():
                out.append({"path": path, "text": "\n".join(buf).strip()})
            buf = []
            if not same(m.group(1), title):
                path = base + [m.group(1)]
        if "\n".join(buf).strip():
            out.append({"path": path, "text": "\n".join(buf).strip()})
    return out


def _split_large(text: str) -> list[str]:
    """Cắt section lớn theo dòng (mỗi dòng = 1 ý), dòng quá dài cắt theo câu."""
    units: list[str] = []
    for line in text.split("\n"):
        if ntok(line) <= CHUNK_MAX_TOKENS:
            units.append(line)
        else:
            units += [u for u in re.split(r"(?<=[.!?;])\s+", line) if u]
    parts, buf = [], []
    for u in units:
        if buf and ntok("\n".join(buf + [u])) > CHUNK_MAX_TOKENS:
            parts.append("\n".join(buf))
            buf = []
        buf.append(u)
    if buf:
        parts.append("\n".join(buf))
    return [p.strip() for p in parts if p.strip()]


def _parent_window(parts: list[str], i: int) -> str:
    """Đoạn xung quanh phần i (trước + nó + sau), giới hạn PARENT_MAX_TOKENS."""
    window = parts[max(0, i - 1): i + 2]
    text = "\n".join(window)
    limit = int(PARENT_MAX_TOKENS * CHARS_PER_TOKEN)
    return text if len(text) <= limit else "\n".join(parts[i: i + 2])[:limit]


def _promo_card(p: dict) -> str:
    def d(x):
        dt = parse_date(x)
        return dt.strftime("%d/%m/%Y") if dt else "không ghi"
    routes = ", ".join(f"{r.get('from_code') or '?'}–{r.get('to_code') or '?'}" for r in p.get("routes") or [])
    lines = [f"Chương trình khuyến mãi: {p.get('promo_name')}"]
    if p.get("discount_text"):
        lines.append(f"- Ưu đãi: {p['discount_text']}")
    lines.append(f"- Mã khuyến mãi: {p.get('promo_code') or 'không cần mã'}")
    lines.append(f"- Thời gian đặt vé: {d(p.get('booking_start'))} – {d(p.get('booking_end'))}")
    lines.append(f"- Thời gian bay: {d(p.get('travel_start'))} – {d(p.get('travel_end'))}")
    if routes:
        lines.append(f"- Chặng áp dụng: {routes}")
    if p.get("markets"):
        lines.append(f"- Thị trường: {', '.join(p['markets'])}")
    if p.get("fare_classes"):
        lines.append(f"- Hạng vé: {', '.join(p['fare_classes'])}")
    if p.get("conditions"):
        lines.append(f"- Điều kiện: {p['conditions']}")
    return "\n".join(lines)


def promo_valid_until(doc: dict) -> str | None:
    p = doc.get("promo") or {}
    for k in ("booking_end", "travel_end"):
        if parse_date(p.get(k)):
            return str(parse_date(p.get(k)))
    return str(parse_date(doc.get("valid_until"))) if parse_date(doc.get("valid_until")) else None


def build_chunks(doc: dict, u: CrawlerUrl, code: str, doc_type: str) -> list[dict]:
    title = doc.get("title") or u.title or ""
    scope = doc.get("scope") or "unknown"
    valid_until = promo_valid_until(doc) if u.category == "promotion" else (
        str(parse_date(doc.get("valid_until"))) if parse_date(doc.get("valid_until")) else None)
    vu_int = int(valid_until.replace("-", "")) if valid_until else NO_EXPIRY
    airline_name = AIRLINES.get(code, {}).get("name", code)
    summary = (doc.get("summary") or "").strip()

    pieces: list[tuple[list[str], str, str | None]] = []   # (path, text, parent_text)
    if u.category == "promotion" and doc.get("promo"):
        pieces.append((["Thông tin chương trình"], _promo_card(doc["promo"]), None))
    for sec in _merge_small(_split_headings(doc.get("sections") or [], title)):
        if ntok(sec["text"]) <= CHUNK_MAX_TOKENS:
            pieces.append((sec["path"], sec["text"], None))
        else:
            parts = _split_large(sec["text"])
            for i, part in enumerate(parts):
                pieces.append((sec["path"], part, _parent_window(parts, i) if len(parts) > 1 else None))

    out = []
    for i, (path, text, parent) in enumerate(pieces):
        section = " > ".join(path)
        header = " | ".join(x for x in [airline_name, CATEGORY_LABEL.get(u.category, u.category),
                                         f"{title} > {section}" if section else title,
                                         SCOPE_LABEL.get(scope, "")] if x)
        body = URL_IN_PARENS.sub("", text)        # link tài liệu: giữ trong text/parent_text, bỏ khỏi vector
        embed_text = f"[{header}]\n{summary}\n{body}" if summary else f"[{header}]\n{body}"
        meta = {
            "airline": code, "airline_name": airline_name, "category": u.category,
            "scope": scope, "title": title, "section": section, "source_url": u.url, "url_id": u.id,
            "doc_type": doc_type, "effective_date": doc.get("effective_date"), "valid_until": valid_until,
            "valid_until_int": vu_int, "priority": CATEGORY_PRIORITY.get(u.category, 9), "is_faq": _is_faq(text),
            "chunk_index": i,
        }
        out.append({
            "id": uuid.uuid5(NAMESPACE, f"{u.url}#{i}"), "chunk_index": i, "section_path": section,
            "text": text, "parent_text": parent, "embed_text": embed_text, "meta": meta,
            "token_count": ntok(embed_text), "valid_until": valid_until,
        })
    return out


APPLY_DATES = re.compile(r"(?:Thời gian áp dụng|Hiệu lực)\s*:?\s*(?:từ\s*)?(\d{1,2}/\d{1,2}/\d{4})\s*"
                         r"(?:[–-]|đến(?: hết)?)\s*(\d{1,2}/\d{1,2}/\d{4})", re.I)


def _dmy(s: str) -> str | None:
    try:
        return datetime.strptime(s, "%d/%m/%Y").strftime("%Y-%m-%d")
    except ValueError:
        return None


def _upsert_promotion(s: Session, u: CrawlerUrl, doc: dict, text: str = "") -> bool:
    """1 trang khuyến mãi = 1 dòng flight_promotions. LLM không điền khối promo (coi trang không phải 1 chương
    trình) → vẫn tạo dòng từ tiêu đề + tóm tắt: trang nào ở luồng khuyến mãi cũng là 1 ưu đãi. Thiếu ngày → lấy
    "Thời gian áp dụng: dd/mm/yyyy – dd/mm/yyyy" trong văn bản (popup VN luôn có dòng này)."""
    if doc.get("is_substantive") is False:
        return False
    p = dict(doc.get("promo") or {})
    p["promo_name"] = p.get("promo_name") or u.title or doc.get("title")
    if not p["promo_name"]:
        return False
    if not p.get("booking_end"):
        m = APPLY_DATES.search(text or "")
        if m:
            p["booking_start"] = p.get("booking_start") or _dmy(m.group(1))
            p["booking_end"] = _dmy(m.group(2))
    row = s.exec(select(FlightPromotion).where(FlightPromotion.url_id == u.id)).first() or FlightPromotion(
        airline_id=u.airline_id, url_id=u.id, url=u.url, promo_name=p["promo_name"])
    row.promo_name = p["promo_name"]
    row.promo_code = (p.get("promo_code") or None) and p["promo_code"][:50]
    row.booking_start_date, row.booking_end_date = parse_date(p.get("booking_start")), parse_date(p.get("booking_end"))
    row.travel_start_date, row.travel_end_date = parse_date(p.get("travel_start")), parse_date(p.get("travel_end"))
    row.scope = doc.get("scope") or "unknown"
    row.routes = [{"from": r.get("from_code"), "to": r.get("to_code")} for r in p.get("routes") or []
                  if r.get("from_code") or r.get("to_code")]
    row.markets, row.fare_classes = p.get("markets") or [], p.get("fare_classes") or []
    row.discount_text = p.get("discount_text")
    row.description = doc.get("summary") or ""
    row.conditions = p.get("conditions") or ""
    row.updated_at = datetime.now(timezone.utc)
    s.add(row)
    return True


class Chunker:
    def __init__(self, session: Session, opts: PipelineOptions, run_id: str | None = None):
        self.s, self.run_id, self.codes = session, run_id, opts.airlines
        self.force, self.include_review = opts.force, opts.include_review
        self.categories = opts.categories                                # None = mọi category
        self.stats = {"pages": 0, "chunks": 0, "promotions": 0}

    def run(self) -> dict:
        codes = self.codes
        states = ["FORMATTED"] + (["NEEDS_REVIEW"] if self.include_review else []) + (
            ["CHUNKED", "INDEXED"] if self.force else [])
        q = (select(CrawlerStaging, CrawlerUrl).join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
             .where(CrawlerStaging.status.in_(states)))
        for st, u in self.s.exec(q).all():
            code = u.airline.code
            if code not in codes or not st.formatted or (self.categories and u.category not in self.categories):
                continue
            chunks = build_chunks(st.formatted, u, code, "page")
            self.s.exec(delete(KbChunk).where(KbChunk.url_id == u.id))
            for c in chunks:
                self.s.add(KbChunk(url_id=u.id, airline=code, category=u.category, **c))
            if u.category == "promotion" and _upsert_promotion(self.s, u, st.formatted, st.extracted_text or ""):
                self.stats["promotions"] += 1
            st.status, st.n_chunks, st.indexed_at = "CHUNKED", len(chunks), None
            st.pipeline_run_id = self.run_id or st.pipeline_run_id
            st.updated_at = datetime.now(timezone.utc)
            self.s.add(st)
            self.s.commit()
            self.stats["pages"] += 1
            self.stats["chunks"] += len(chunks)
        logger.info("[chunk] %s", self.stats)
        return dict(self.stats)