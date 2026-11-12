"""
Gợi ý khuyến mãi ngay dưới kết quả tìm vé ("Bật mí: hãng X đang có mã Y...").

Bản cũ chỉ lọc theo hãng + còn hạn đặt → có thể gợi ý khuyến mãi chặng quốc tế cho khách bay nội địa,
hoặc chương trình không áp dụng ngày bay của khách; khuyến mãi KHÔNG ghi hạn bị coi là còn hạn mãi mãi.
Bản này lọc chính xác trên bảng flight_promotions:
  - hãng có trong kết quả tìm vé;
  - đang mở bán (booking_start ≤ hôm nay ≤ booking_end); không rõ hạn → KHÔNG chủ động gợi ý;
  - ngày bay của khách nằm trong khoảng travel_start–travel_end (nếu chương trình có ghi);
  - chặng: khớp routes nếu chương trình liệt kê chặng; nếu không thì khớp phạm vi nội địa/quốc tế.
"""
import json
import re
from datetime import date, datetime

from sqlmodel import Session, or_, select

from app.core.constants import now
from app.database.database import engine
from app.database.models.airline import Airline
from app.database.models.flight_promotion import FlightPromotion
from app.services.redis_service import redis_service

VN_AIRPORTS = {"HAN", "SGN", "DAD", "PQC", "CXR", "DLI", "HPH", "HUI", "UIH", "VCA", "VII", "THD", "BMV", "VDH",
               "PXU", "TBB", "VCL", "VKG", "CAH", "VCS", "DIN", "VDO"}
MAX_PER_AIRLINE = 2


def _parse_day(s: str | None) -> date | None:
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
    if not day:
        return True
    return (not p.travel_start_date or p.travel_start_date <= day) and (not p.travel_end_date or day <= p.travel_end_date)


def check_and_inject_promos(current_search_id: str, filters: dict | None = None) -> str:
    if not current_search_id or current_search_id == "CLEAR":
        return ""
    cached = redis_service.get_flight_offers(current_search_id)
    if not cached:
        return ""
    flights = json.loads(cached) if isinstance(cached, str) else cached
    codes = {str(a).upper() for f in (flights or [])[:5] for a in f.get("airlines", [])}
    if not codes:
        return ""
    filters = filters or {}
    origin = (filters.get("origin") or "").upper() or None
    dest = (filters.get("destination") or "").upper() or None
    day = _parse_day(filters.get("departure_date"))
    today = now().date()

    msgs = []
    with Session(engine) as s:
        airlines = {a.id: a.code for a in s.exec(select(Airline).where(Airline.code.in_(list(codes)))).all()}
        if not airlines:
            return ""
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
            code = f" (mã nhập khi thanh toán: {p.promo_code})" if p.promo_code else " (áp dụng trực tiếp)"
            offer = f" — {p.discount_text}" if p.discount_text else ""
            msgs.append(f"  + Hãng {airlines[p.airline_id]}: {p.promo_name}{offer}{code}. Đặt trước "
                        f"{p.booking_end_date.strftime('%d/%m/%Y')}. Điều kiện: {p.conditions}")
    if not msgs:
        return ""
    return ("[THÔNG TIN GỢI Ý KHÁCH HÀNG VỀ KHUYẾN MÃI]\n"
            "Các hãng trong kết quả trên đang có khuyến mãi CÒN HẠN và KHỚP chặng/ngày bay của khách:\n"
            + "\n".join(msgs) +
            "\n\n[YÊU CẦU CHO AI]: Khéo léo nhắc 1–2 khuyến mãi phù hợp nhất ở cuối câu trả lời, tự nhiên như "
            "nhân viên tư vấn (vd 'Bật mí: hãng X đang có mã Y...'). Không liệt kê máy móc, không bịa thêm điều kiện.")
