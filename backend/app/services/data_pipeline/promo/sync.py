"""
Luồng khuyến mãi, bước 2 — đối chiếu khuyến mãi tìm được (promo/discover.py) với DB.

  plan_sync   CHỈ ĐỌC: khuyến mãi nào mới / bật lại / đang chạy / đã gỡ khỏi trang / hết hạn.
  apply_sync  ghi: thêm / bật lại crawler_urls (category=promotion), ghi HTML popup (inline) vào KB_DIR + staging,
              tắt khuyến mãi đã gỡ.
  deactivate  tắt URL + xoá kb_chunks, flight_promotions, điểm Qdrant (dùng cho đã gỡ và hết hạn — promo/run.py).

KHÔNG tắt bản ghi admin đã đụng tới: flight_promotions có manual_overrides / hidden, hoặc staging có text tay
(locked) → báo "giữ (sửa tay)". Trang danh sách lỗi / không đọc được bài nào → không tắt gì (tránh xoá sạch).
Bài còn trên trang nhưng lần trước đã tắt vì hết hạn (ngày trong kết quả format cũ) → không bật lại.

Phần 2 — Trường khuyến mãi admin sửa tay (flight_promotions.manual_overrides) — hàm thuần, không đọc / ghi DB.

manual_overrides = {trường của flight_promotions: giá trị admin nhập}, ngày lưu dạng "yyyy-mm-dd".
Dùng ở:
  - steps/chunker: trộn override vào doc TRƯỚC khi dựng chunk (thẻ "Thông tin chương trình" + valid_until theo
    giá trị admin) và ghi đè lại dòng flight_promotions SAU khi điền từ kết quả LLM → chạy lại chunk / promo
    không làm mất chỗ admin sửa.
  - API admin (routes/admin/promotions.py): kiểm tra tên trường, ghi override lên dòng.

Phần 3 — Chunk nào chatbot KHÔNG được thấy, và cập nhật ngay payload Qdrant khi admin đổi (không chờ chạy lại index).

Luật: chunk ẩn khi URL bị tắt (crawler_urls.is_active = false) HOẶC khuyến mãi của URL bị ẩn
(flight_promotions.hidden). Ghi ở 2 nơi:
  - kb_chunks.meta["hidden"]  → lần index sau (kể cả force) vẫn mang cờ này lên Qdrant;
  - payload Qdrant "hidden"   → kb_search lọc must_not hidden = true.
Chunk chưa từng có cờ (dữ liệu cũ) → không có key "hidden" → vẫn hiện như trước.
Đọc / ghi: kb_chunks (meta), Qdrant (set_payload theo url_id).
"""
import logging
from dataclasses import dataclass, field
from datetime import date, datetime

from sqlmodel import Session, delete, select

from app.database.models.airline import Airline
from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.flight_promotion import FlightPromotion
from app.database.models.kb_chunk import KbChunk
from app.services.data_pipeline.airlines.base import PromoItem
from app.services.data_pipeline.promo.discover import AirlineDiscovery
# import kiểu module (gọi chunker.parse_date lúc chạy): steps/chunker import ngược file này → tránh vòng
from app.services.data_pipeline.steps import chunker
from app.services.data_pipeline.storage import raw_path, read_raw, write_raw

logger = logging.getLogger(__name__)

PROMOTION = "promotion"
CHUNKED_STATES = ("CHUNKED", "INDEXED")       # bật lại URL đã tắt: chunk đã bị xoá → chunk + index lại từ bản format
REFRESH_KEEP_STATES = ("FORMATTED", "NEEDS_REVIEW", "CHUNKED", "INDEXED")   # popup đổi HTML: extract so hash


@dataclass
class SyncPlan:
    """Kế hoạch đồng bộ khuyến mãi của một hãng: thêm, bật lại, giữ, tắt."""
    code: str
    airline_id: int | None
    deactivate_allowed: bool
    new: list[PromoItem] = field(default_factory=list)
    reactivate: list[tuple[PromoItem, CrawlerUrl]] = field(default_factory=list)
    current: list[tuple[PromoItem, CrawlerUrl]] = field(default_factory=list)     # đang bật, vẫn còn trên trang
    expired_off: list[tuple[PromoItem, CrawlerUrl]] = field(default_factory=list) # còn trên trang, đã tắt vì hết hạn
    gone: list[CrawlerUrl] = field(default_factory=list)                          # đang bật, không còn trên trang
    protected: list[tuple[CrawlerUrl, str]] = field(default_factory=list)         # lẽ ra tắt nhưng giữ (sửa tay)


def plan_sync(session: Session, discovery: AirlineDiscovery, today: date) -> SyncPlan:
    """CHỈ ĐỌC DB. Trang danh sách lỗi / không đọc được bài nào (discovery.ok = False) → không tắt bài nào."""
    airline = session.exec(select(Airline).where(Airline.code == discovery.code)).first()
    plan = SyncPlan(discovery.code, airline.id if airline else None, discovery.ok)
    if airline is None:
        plan.new = list(discovery.live)
        return plan
    existing = {row.url: row for row in session.exec(select(CrawlerUrl).where(CrawlerUrl.airline_id == airline.id))}
    for item in discovery.live:
        _plan_item(session, plan, item, existing.get(item.url), today)
    if plan.deactivate_allowed:
        live_urls = {item.url for item in discovery.live}
        for url_row in existing.values():
            if url_row.category == PROMOTION and url_row.is_active and url_row.url not in live_urls:
                _add_deactivation(session, plan.gone, plan.protected, url_row)
    return plan


def _plan_item(session: Session, plan: SyncPlan, item: PromoItem, url_row: CrawlerUrl | None, today: date) -> None:
    """Xếp một khuyến mãi tìm thấy vào nhóm mới / đang chạy / đã tắt vì hết hạn / bật lại."""
    if url_row is None:
        plan.new.append(item)
    elif url_row.category == PROMOTION and url_row.is_active and url_row.kind == item.kind:
        plan.current.append((item, url_row))
    elif not url_row.is_active and url_row.category == PROMOTION and is_expired(session, url_row, today):
        plan.expired_off.append((item, url_row))
    else:
        plan.reactivate.append((item, url_row))


def is_expired(session: Session, url_row: CrawlerUrl, today: date) -> bool:
    """Hạn của khuyến mãi (hạn đặt vé → hạn bay): dòng flight_promotions nếu còn, không thì kết quả format đã lưu."""
    end = promo_end_date(session, url_row)
    return end is not None and end < today


def promo_end_date(session: Session, url_row: CrawlerUrl) -> date | None:
    """Ngày hết hạn của khuyến mãi: từ flight_promotions, không có thì từ trang đã format."""
    promotion = _promotion(session, url_row.id)
    if promotion is not None:
        return promotion.booking_end_date or promotion.travel_end_date
    staging = url_row.staging
    if staging is None or not staging.formatted:
        return None
    return chunker.parse_date(chunker.promo_valid_until(staging.formatted))


def protect_reason(session: Session, url_row: CrawlerUrl) -> str | None:
    """Admin đã đụng tới → không tự tắt / xoá."""
    promotion = _promotion(session, url_row.id)
    if promotion is not None and promotion.manual_overrides:
        return "admin đã sửa"
    if promotion is not None and promotion.hidden:
        return "admin đã ẩn"
    if url_row.staging is not None and url_row.staging.locked:
        return "text tay"
    return None


def _add_deactivation(session: Session, target: list[CrawlerUrl], protected: list[tuple[CrawlerUrl, str]],
                      url_row: CrawlerUrl) -> None:
    """Thêm URL vào danh sách tắt, hoặc danh sách được bảo vệ nếu admin đã sửa / ẩn / nhập tay."""
    reason = protect_reason(session, url_row)
    if reason:
        protected.append((url_row, reason))
    else:
        target.append(url_row)


def _promotion(session: Session, url_id: int) -> FlightPromotion | None:
    """Dòng flight_promotions của URL."""
    return session.exec(select(FlightPromotion).where(FlightPromotion.url_id == url_id)).first()


# ── ghi ───────────────────────────────────────────────────────────────────────────────────────────────────────

def apply_sync(session: Session, plan: SyncPlan, now: datetime) -> set[int]:
    """Ghi theo plan (commit). Trả id các URL khuyến mãi đang chạy (để fetch … index)."""
    if plan.airline_id is None:
        logger.warning("[promo] %s: chưa có hãng trong bảng airlines — bỏ qua", plan.code)
        return set()
    live_rows: list[tuple[PromoItem, CrawlerUrl]] = list(plan.current)
    for item in plan.new:
        url_row = CrawlerUrl(airline_id=plan.airline_id, url=item.url, category=PROMOTION, kind=item.kind,
                             is_active=True, title=item.title if item.kind == "inline" else None)
        session.add(url_row)
        live_rows.append((item, url_row))
    for item, url_row in plan.reactivate:
        _reactivate(session, url_row, item.kind, now)
        live_rows.append((item, url_row))
    session.flush()                                     # popup cần url_row.id để tạo crawler_staging
    for item, url_row in live_rows:
        if item.kind == "inline":
            write_inline_page(session, plan.code, item, url_row, now)
    deactivate(session, plan.gone, now)
    session.commit()
    return {url_row.id for _item, url_row in live_rows}


def _reactivate(session: Session, url_row: CrawlerUrl, kind: str, now: datetime) -> None:
    """Bật lại URL khuyến mãi và đưa staging về FORMATTED để chunk + index lại."""
    url_row.category, url_row.is_active, url_row.kind, url_row.updated_at = PROMOTION, True, kind, now
    session.add(url_row)
    staging = url_row.staging
    if staging is not None and staging.status in CHUNKED_STATES and staging.formatted:
        staging.status, staging.updated_at = "FORMATTED", now     # chunk cũ đã bị xoá lúc tắt → chunk + index lại
        session.add(staging)


def write_inline_page(session: Session, code: str, item: PromoItem, url_row: CrawlerUrl, now: datetime) -> None:
    """Popup: ghi HTML như đã tải xong. HTML không đổi → để nguyên; đổi → trang đã xử lý GIỮ trạng thái để
    extract so content_hash (chữ không đổi → khỏi format lại). Text tay (locked) → không ghi đè."""
    data, path = item.inline_html.encode("utf-8"), raw_path(code, item.url, "html")
    staging = session.exec(select(CrawlerStaging).where(CrawlerStaging.url_id == url_row.id)).first()
    if staging is not None and (staging.locked or _same_saved_html(staging, path, data)):
        return
    write_raw(path, data)
    staging = staging or CrawlerStaging(url_id=url_row.id)
    if staging.status not in REFRESH_KEEP_STATES:
        staging.status = "FETCHED"
    staging.fetch_method, staging.html_path, staging.final_url = "inline", path, item.url
    staging.http_status, staging.fetched_at, staging.updated_at = 200, now, now
    staging.error_stage = staging.error_message = staging.skip_reason = None
    url_row.last_crawled_at = now
    session.add(staging)
    session.add(url_row)


def _same_saved_html(staging: CrawlerStaging, path: str, data: bytes) -> bool:
    """HTML đã lưu giống hệt dữ liệu mới không."""
    try:
        return staging.html_path == path and read_raw(path) == data
    except OSError:                                       # file đã bị xoá → coi như khác, ghi lại
        return False


def deactivate(session: Session, url_rows: list[CrawlerUrl], now: datetime) -> None:
    """Tắt URL + xoá điểm Qdrant, kb_chunks, flight_promotions (chưa commit). Giữ crawler_staging (bản format)."""
    if not url_rows:
        return
    for url_row in url_rows:
        url_row.is_active, url_row.updated_at = False, now
        session.add(url_row)
    url_ids = [url_row.id for url_row in url_rows]
    _drop_index(url_ids)
    session.exec(delete(KbChunk).where(KbChunk.url_id.in_(url_ids)))
    session.exec(delete(FlightPromotion).where(FlightPromotion.url_id.in_(url_ids)))


def _drop_index(url_ids: list[int]) -> None:
    """Xoá điểm Qdrant của các URL. Qdrant lỗi / chưa chạy → chỉ cảnh báo (DB vẫn tắt + xoá chunk)."""
    try:
        # import trong hàm: qdrant_client nạp ~1,6 s, chỉ cần khi có khuyến mãi bị tắt
        from qdrant_client import models

        from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, get_client
        get_client().delete(COLLECTION_NAME, points_selector=models.FilterSelector(filter=models.Filter(must=[
            models.FieldCondition(key="url_id", match=models.MatchAny(any=url_ids))])))
    except Exception as e:  # noqa: BLE001
        logger.warning("[promo] không xoá được điểm Qdrant của khuyến mãi đã tắt: %s", e)

# ════ Trường khuyến mãi admin sửa tay (manual_overrides) ══════════════════════════════════════════════════════════════

# trường flight_promotions admin được sửa → khoá tương ứng trong doc["promo"] (kết quả LLM format)
PROMO_DOC_KEYS = {
    "promo_name": "promo_name",
    "promo_code": "promo_code",
    "discount_text": "discount_text",
    "booking_start_date": "booking_start",
    "booking_end_date": "booking_end",
    "travel_start_date": "travel_start",
    "travel_end_date": "travel_end",
    "routes": "routes",
    "conditions": "conditions",
}
DOC_LEVEL_KEYS = {"scope": "scope"}           # nằm ở gốc doc, không trong doc["promo"]
EDITABLE_FIELDS = (*PROMO_DOC_KEYS, *DOC_LEVEL_KEYS)
DATE_FIELDS = ("booking_start_date", "booking_end_date", "travel_start_date", "travel_end_date")


def with_overrides(doc: dict | None, overrides: dict | None) -> dict | None:
    """Bản sao doc đã thay các trường admin sửa (doc gốc trong crawler_staging.formatted giữ nguyên)."""
    if not doc or not overrides:
        return doc
    merged = dict(doc)
    promo = dict(doc.get("promo") or {})
    for field_name, value in overrides.items():
        if field_name in DOC_LEVEL_KEYS:
            merged[DOC_LEVEL_KEYS[field_name]] = value
        elif field_name in PROMO_DOC_KEYS:
            promo[PROMO_DOC_KEYS[field_name]] = _route_doc_format(value) if field_name == "routes" else value
    merged["promo"] = promo
    return merged


def apply_to_row(row, overrides: dict | None) -> None:
    """Ghi đè các trường admin sửa lên dòng FlightPromotion (sau khi chunker điền từ kết quả LLM)."""
    for field_name, value in (overrides or {}).items():
        if field_name in EDITABLE_FIELDS:
            setattr(row, field_name, to_column_value(field_name, value))


def to_column_value(field: str, value):
    """Giá trị lưu trong JSON → giá trị cột (ngày "yyyy-mm-dd" → date)."""
    if field in DATE_FIELDS and isinstance(value, str):
        return date.fromisoformat(value[:10])
    if field == "routes":
        return list(value or [])
    return value


def to_json_value(value):
    """Giá trị admin gửi lên → lưu được trong JSONB (date → "yyyy-mm-dd")."""
    return value.isoformat() if isinstance(value, date) else value


def _route_doc_format(routes) -> list[dict]:
    """Cột routes [{"from","to"}] → định dạng của LLM trong doc ["from_code","to_code"]."""
    return [{"from_code": route.get("from"), "to_code": route.get("to")} for route in routes or []]

# ════ Ẩn chunk với chatbot (visibility) ═══════════════════════════════════════════════════════════════════════════════



def is_hidden(url_is_active: bool, promo_hidden: bool) -> bool:
    """Chunk bị ẩn khi URL tắt hoặc khuyến mãi bị admin ẩn."""
    return (not url_is_active) or promo_hidden


def update_url_payload(session: Session, url_id: int, payload: dict) -> bool:
    """Gộp `payload` vào meta mọi chunk của URL (commit) + set_payload trên Qdrant.
    Trả False nếu Qdrant lỗi / chưa chạy (DB vẫn đã cập nhật — chạy lại index của URL sẽ đẩy lên)."""
    for chunk in session.exec(select(KbChunk).where(KbChunk.url_id == url_id)).all():
        chunk.meta = {**chunk.meta, **payload}           # gán dict mới: SQLAlchemy mới thấy JSONB đổi
        session.add(chunk)
    session.commit()
    try:
        set_qdrant_payload(url_id, payload)
    except Exception as e:  # noqa: BLE001
        logger.warning("Không cập nhật được payload Qdrant của url_id=%s: %s", url_id, e)
        return False
    return True


def set_qdrant_payload(url_id: int, payload: dict) -> None:
    """Cập nhật payload mọi point Qdrant của một URL."""
    # import trong hàm: qdrant_client nạp ~1,6 s, chỉ cần khi admin ẩn / sửa
    from qdrant_client import models

    from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, get_client
    url_filter = models.Filter(must=[models.FieldCondition(key="url_id", match=models.MatchValue(value=url_id))])
    get_client().set_payload(COLLECTION_NAME, payload=payload, points=models.FilterSelector(filter=url_filter))
