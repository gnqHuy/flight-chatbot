"""
Gợi ý khuyến mãi ngay dưới kết quả tìm vé ("Bật mí: hãng X đang có mã Y...").

Bản cũ chỉ lọc theo hãng + còn hạn đặt → có thể gợi ý khuyến mãi chặng quốc tế cho khách bay nội địa,
hoặc chương trình không áp dụng ngày bay của khách; khuyến mãi KHÔNG ghi hạn bị coi là còn hạn mãi mãi.
Bản này lọc chính xác trên bảng flight_promotions:
  - hãng có trong kết quả tìm vé;
  - đang mở bán (booking_start ≤ hôm nay ≤ booking_end); không rõ hạn → KHÔNG chủ động gợi ý;
  - ngày bay của khách nằm trong khoảng travel_start–travel_end (nếu chương trình có ghi);
  - chặng: khớp routes nếu chương trình liệt kê chặng; nếu không thì khớp phạm vi nội địa/quốc tế.

Generative UI (đợt A-1): trả DỮ LIỆU có cấu trúc (find_promotions) → search_flights dựng thẻ SHOW_PROMO_CARD ở đầu
panel danh sách vé; LLM chỉ nhận 1 dòng ngắn (promo_hint) để nhắc khéo, không liệt kê lại chi tiết.
Bản ghi admin ẩn (hidden) bị bỏ; trường admin sửa tay đã nằm sẵn trong cột (manual_overrides áp lúc chunk / sửa).
"""
import json
import re
from dataclasses import dataclass
from datetime import date, datetime

from sqlmodel import Session, or_, select

from app.core.constants import now
from app.database.database import engine
from app.database.models.airline import Airline
from app.database.models.flight_promotion import FlightPromotion
from app.schemas.ui_actions import PromoCardItem
from app.services.redis_service import redis_service

VN_AIRPORTS = {"HAN", "SGN", "DAD", "PQC", "CXR", "DLI", "HPH", "HUI", "UIH", "VCA", "VII", "THD", "BMV", "VDH",
               "PXU", "TBB", "VCL", "VKG", "CAH", "VCS", "DIN", "VDO"}
MAX_PER_AIRLINE = 2


def _parse_day(s: str | None) -> date | None:
    """Đọc ngày ở các định dạng thường gặp."""
    if not s:
        return None
    s = str(s).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            pass
    m = re.match(r"^(\d{1,2})/(\d{1,2})$", s)                 # "15/5" → năm nay (hoặc năm sau nếu đã qua)
    if m:
        today = now().date()
        d = date(today.year, int(m.group(2)), int(m.group(1)))
        return d if d >= today else date(today.year + 1, d.month, d.day)
    return None


def _route_ok(p: FlightPromotion, origin: str | None, dest: str | None) -> bool:
    """Khuyến mãi có áp dụng cho chặng đang tìm không."""
    if p.routes:
        if not (origin or dest):
            return False
        return any((not r.get("from") or not origin or r["from"] == origin)
                   and (not r.get("to") or not dest or r["to"] == dest) for r in p.routes)
    if origin and dest:
        domestic = origin in VN_AIRPORTS and dest in VN_AIRPORTS
        return p.scope in ("both", "unknown") or p.scope == ("domestic" if domestic else "international")
    return True


def _travel_ok(p: FlightPromotion, day: date | None) -> bool:
    """Ngày bay có nằm trong thời gian bay của khuyến mãi không."""
    if not day:
        return True
    return (not p.travel_start_date or p.travel_start_date <= day) and (not p.travel_end_date or day <= p.travel_end_date)


@dataclass
class MatchedPromo:
    """Khuyến mãi khớp chuyến đang tìm, kèm mã hãng."""
    promo: FlightPromotion
    airline: str                 # mã hãng (VN / VJ)


def find_promotions(current_search_id: str | None, filters: dict | None = None) -> list[MatchedPromo]:
    """Khuyến mãi CÒN HẠN của các hãng trong kết quả tìm vé, KHỚP chặng / ngày bay (tối đa MAX_PER_AIRLINE / hãng)."""
    if not current_search_id or current_search_id == "CLEAR":
        return []
    cached = redis_service.get_flight_offers(current_search_id)
    if not cached:
        return []
    flights = json.loads(cached) if isinstance(cached, str) else cached
    codes = {str(a).upper() for f in (flights or [])[:5] for a in f.get("airlines", [])}
    if not codes:
        return []
    filters = filters or {}
    origin = (filters.get("origin") or "").upper() or None
    dest = (filters.get("destination") or "").upper() or None
    day = _parse_day(filters.get("departure_date"))
    today = now().date()

    matches: list[MatchedPromo] = []
    with Session(engine) as s:
        airlines = {a.id: a.code for a in s.exec(select(Airline).where(Airline.code.in_(list(codes)))).all()}
        if not airlines:
            return []
        rows = s.exec(select(FlightPromotion)
                      .where(FlightPromotion.airline_id.in_(list(airlines)))
                      .where(FlightPromotion.hidden == False)  # noqa: E712 — admin ẩn khuyến mãi
                      .where(FlightPromotion.booking_end_date.is_not(None))           # không rõ hạn → không gợi ý
                      .where(FlightPromotion.booking_end_date >= today)
                      .where(or_(FlightPromotion.booking_start_date.is_(None),
                                 FlightPromotion.booking_start_date <= today))
                      .order_by(FlightPromotion.booking_end_date)).all()
        per: dict[int, int] = {}
        for p in rows:
            if per.get(p.airline_id, 0) >= MAX_PER_AIRLINE or not _route_ok(p, origin, dest) or not _travel_ok(p, day):
                continue
            per[p.airline_id] = per.get(p.airline_id, 0) + 1
            matches.append(MatchedPromo(promo=p, airline=airlines[p.airline_id]))
    return matches


def promo_card_item(promo: FlightPromotion, airline: str) -> PromoCardItem:
    """1 dòng flight_promotions → 1 thẻ khuyến mãi (dùng chung: dải ưu đãi panel vé + thẻ trong tin nhắn)."""
    return PromoCardItem(id=promo.id, airline=airline, name=promo.promo_name, code=promo.promo_code or None,
                         discount_text=promo.discount_text or None, booking_end=_iso(promo.booking_end_date),
                         travel_start=_iso(promo.travel_start_date), travel_end=_iso(promo.travel_end_date),
                         routes=list(promo.routes or []), url=promo.url)


# thẻ của dòng gợi ý khuyến mãi khớp chặng (search_flights) — graph/response_templates.py nhận ra thẻ này
PROMO_HINT_TAG = "[THÔNG TIN GỢI Ý KHÁCH HÀNG VỀ KHUYẾN MÃI]"


def promo_hint(matches: list[MatchedPromo]) -> str:
    """1 dòng cho LLM: có khuyến mãi khớp, ĐÃ hiển thị thành thẻ → chỉ nhắc khéo 1 câu, không liệt kê lại."""
    names = "; ".join(f"{match.airline}: {match.promo.promo_name}" for match in matches)
    return (f"{PROMO_HINT_TAG}: Có {len(matches)} khuyến mãi khớp chặng / ngày bay của khách "
            f"({names}) — ĐÃ hiển thị thành thẻ ở đầu danh sách vé. Chỉ nhắc khéo 1 câu, KHÔNG liệt kê lại mã, "
            "mức giảm, điều kiện.")


def _iso(day: date | None) -> str | None:
    """Ngày dạng YYYY-MM-DD, không có thì None."""
    return day.isoformat() if day else None
