"""
Tab Khuyến mãi của admin: xem, sửa tay (ghi manual_overrides), ẩn / hiện.

Sau khi sửa ngày / ẩn: cập nhật NGAY payload Qdrant (valid_until, hidden) của các chunk thuộc URL đó
(data_pipeline/promo/sync.py — phần visibility) — chatbot thấy thay đổi không cần chờ worker; người gọi (API) xếp thêm
chunk + index để thẻ "Thông tin chương trình" trong chunk mang nội dung mới.
Đọc / ghi: flight_promotions, airlines (đọc), crawler_urls (đọc), crawler_staging, kb_chunks (meta) + Qdrant.
"""
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone

from sqlalchemy import or_
from sqlmodel import Session, select

from app.core.constants import now
from app.database.models.airline import Airline
from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.flight_promotion import FlightPromotion
from app.services.data_pipeline.promo import sync as promo_sync

STATES = ("active", "upcoming", "expired", "no_date")
DATE_FIELDS = set(promo_sync.DATE_FIELDS)


@dataclass
class EditResult:
    """Kết quả sửa khuyến mãi: các trường đã đổi, đã đồng bộ Qdrant chưa."""
    changed: list[str]
    qdrant_synced: bool | None          # None: không cần cập nhật Qdrant (không đổi ngày)


def list_promotions(session: Session, today: date, airline: str | None = None, state: str | None = None,
                    q: str | None = None) -> list[dict]:
    """Danh sách khuyến mãi lọc theo hãng, tình trạng hiệu lực, từ khoá."""
    query = (select(FlightPromotion, Airline.code).join(Airline, Airline.id == FlightPromotion.airline_id)
             .order_by(FlightPromotion.booking_end_date.desc().nulls_last(), FlightPromotion.id))
    if airline:
        query = query.where(Airline.code == airline.upper())
    if state:
        query = query.where(_state_condition(state, today))
    if q:
        pattern = f"%{q}%"
        query = query.where(or_(FlightPromotion.promo_name.ilike(pattern), FlightPromotion.url.ilike(pattern),
                                FlightPromotion.promo_code.ilike(pattern)))
    return [promotion_json(promo, code, today) for promo, code in session.exec(query).all()]


def update_promotion(session: Session, promo: FlightPromotion, changes: dict, user_id: uuid.UUID) -> EditResult:
    """Ghi các trường admin sửa lên dòng + manual_overrides (chạy chunk / promo sau đó không ghi đè). Commit.
    Đổi ngày → cập nhật valid_until trên Qdrant; khuyến mãi đã bị bỏ vì hết hạn mà nay còn hạn → đưa trang về
    FORMATTED để lần chunk + index sau nạp lại."""
    overrides = dict(promo.manual_overrides or {})
    for field, value in changes.items():
        json_value = promo_sync.to_json_value(value)
        overrides[field] = json_value
        setattr(promo, field, promo_sync.to_column_value(field, json_value))
    now = datetime.now(timezone.utc)
    promo.manual_overrides = overrides                 # gán dict mới: SQLAlchemy mới thấy JSONB đổi
    promo.edited_by, promo.edited_at, promo.updated_at = user_id, now, now
    session.add(promo)
    session.commit()
    if not DATE_FIELDS & set(changes):
        return EditResult(changed=list(changes), qdrant_synced=None)
    _revive_expired_page(session, promo)
    return EditResult(changed=list(changes), qdrant_synced=_sync_valid_until(session, promo))


def set_hidden(session: Session, promo: FlightPromotion, hidden: bool, user_id: uuid.UUID) -> bool:
    """Ẩn / hiện với chatbot. Trả True nếu đã cập nhật được Qdrant."""
    now = datetime.now(timezone.utc)
    promo.hidden, promo.edited_by, promo.edited_at = hidden, user_id, now
    session.add(promo)
    session.commit()
    url_row = session.get(CrawlerUrl, promo.url_id)
    url_active = url_row.is_active if url_row else False
    return promo_sync.update_url_payload(session, promo.url_id,
                                         {"hidden": promo_sync.is_hidden(url_active, promo.hidden)})


def promotion_json(promo: FlightPromotion, airline_code: str, today: date) -> dict:
    """Một khuyến mãi dạng JSON cho trang admin."""
    return {"id": promo.id, "airline": airline_code, "url_id": promo.url_id, "url": promo.url,
            "promo_name": promo.promo_name, "promo_code": promo.promo_code, "discount_text": promo.discount_text,
            "booking_start_date": promo.booking_start_date, "booking_end_date": promo.booking_end_date,
            "travel_start_date": promo.travel_start_date, "travel_end_date": promo.travel_end_date,
            "scope": promo.scope, "routes": promo.routes, "markets": promo.markets,
            "fare_classes": promo.fare_classes, "description": promo.description, "conditions": promo.conditions,
            "state": state_of(promo, today), "hidden": promo.hidden,
            "manual_overrides": promo.manual_overrides or {}, "edited_at": promo.edited_at,
            "edited_by": str(promo.edited_by) if promo.edited_by else None, "updated_at": promo.updated_at}


def state_of(promo: FlightPromotion, today: date) -> str:
    """Theo HẠN ĐẶT VÉ (giống promo_injector): chưa mở bán / đang chạy / đã hết; không ghi hạn → no_date."""
    if promo.booking_start_date and promo.booking_start_date > today:
        return "upcoming"
    if promo.booking_end_date is None:
        return "no_date"
    return "active" if promo.booking_end_date >= today else "expired"


# ── phụ ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _state_condition(state: str, today: date):
    """Điều kiện SQL khớp đúng state_of()."""
    start, end = FlightPromotion.booking_start_date, FlightPromotion.booking_end_date
    not_upcoming = or_(start.is_(None), start <= today)
    if state == "upcoming":
        return start > today
    if state == "no_date":
        return not_upcoming & end.is_(None)
    if state == "active":
        return not_upcoming & (end >= today)
    if state == "expired":
        return not_upcoming & (end < today)
    raise ValueError(f"state phải là một trong {STATES}")


def _valid_until(promo: FlightPromotion) -> date | None:
    """Giống chunker.promo_valid_until: hạn đặt vé, không có thì hạn bay."""
    return promo.booking_end_date or promo.travel_end_date


def _sync_valid_until(session: Session, promo: FlightPromotion) -> bool | None:
    """Cập nhật hạn hiệu lực trong payload Qdrant theo ngày mới của khuyến mãi."""
    valid_until = _valid_until(promo)
    if valid_until is None:
        return None                 # không có hạn mới → để lần chunk sau tính (có thể lấy valid_until của trang)
    payload = {"valid_until": valid_until.isoformat(), "valid_until_int": int(valid_until.strftime("%Y%m%d"))}
    return promo_sync.update_url_payload(session, promo.url_id, payload)


def _revive_expired_page(session: Session, promo: FlightPromotion) -> None:
    """Trang bị index bỏ vì hết hạn (SKIPPED / EXPIRED) không được chunk lại (chunk chỉ nhận FORMATTED …) →
    admin gia hạn thì đưa về FORMATTED. Kết quả format vẫn còn nguyên, không phải gọi LLM lại."""
    valid_until = _valid_until(promo)
    staging = session.exec(select(CrawlerStaging).where(CrawlerStaging.url_id == promo.url_id)).first()
    if staging is None or not staging.formatted or valid_until is None:
        return
    if staging.status == "SKIPPED" and staging.skip_reason == "EXPIRED" and valid_until >= now().date():
        staging.status, staging.skip_reason = "FORMATTED", None
        staging.updated_at = datetime.now(timezone.utc)
        session.add(staging)
        session.commit()
