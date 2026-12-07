"""
app/utils/flight_view.py — các chuyến KHỚP BỘ LỌC hiện tại, dạng rút gọn.

Dùng bởi search_flights (dựng bản rút gọn lưu vào state.last_search), turn_facts (khối "nguồn sự thật" cho
final_response) và analyze_flights (hiểu "chuyến rẻ nhất", "bay nhanh nhất"). Hàm thuần: không đọc Redis / DB.

Lọc + sắp xếp PHẢI giống frontend src/utils/flightFilters.ts (applyFlightFilters) — panel lọc phía client theo
bộ lọc trong action flight_list / apply_filters. Sửa luật lọc / sắp xếp ở một bên thì sửa cả bên kia.
max_price so với GIÁ/NGƯỜI = tổng / số khách (khách nói "dưới 1 triệu" là mỗi người).

KHÔNG hiểu theo vị trí ("hai chuyến đầu", "chuyến thứ 3"): panel chia tab theo hãng nên thứ tự khách thấy phụ thuộc
tab đang mở (backend không biết) → chỉ so sánh nhất (rẻ / đắt / sớm / muộn / nhanh nhất) trên mọi chuyến khớp bộ lọc;
không nhận ra → analyze_flights hiện form để khách tick chọn.
"""
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime

from app.services.airports import fold

# sắp xếp: thiếu dữ liệu → xếp cuối (như Number.MAX_SAFE_INTEGER bên frontend)
LAST = float("inf")
# số hiệu chuyến: mã hãng 2 ký tự (có ít nhất 1 chữ cái) + 1–4 chữ số, cho phép cách / gạch: "VJ0805", "vj 805",
# "VN-213". So sánh bỏ số 0 đầu: model / khách hay viết VJ805 trong khi Duffel trả VJ0805
FLIGHT_NUMBER = re.compile(r"\b([A-Z][A-Z0-9]|[0-9][A-Z])\s?-?\s?(\d{1,4})\b")
SUPERLATIVES = {                       # cụm từ (đã bỏ dấu, airports.fold) → (khoá so sánh, lấy lớn nhất?)
    "re nhat": ("price", False), "gia thap nhat": ("price", False),
    "dat nhat": ("price", True), "gia cao nhat": ("price", True),
    "som nhat": ("departure", False), "muon nhat": ("departure", True), "tre nhat": ("departure", True),
    "nhanh nhat": ("duration", False), "ngan nhat": ("duration", False), "it thoi gian nhat": ("duration", False),
}


@dataclass
class Leg:
    """Một chiều bay rút gọn của vé."""
    flight_number: str
    origin: str
    destination: str
    departure_at: str           # "2026-11-20T07:45:00" (giờ địa phương sân bay, như Duffel)
    arrival_at: str
    duration: str               # "2h 10m"
    stops: int


@dataclass
class FlightBrief:
    """Vé rút gọn lưu trong trạng thái (last_search)."""
    id: str
    airlines: list[str]
    price: float                # VND (flight_parser đã đổi), TỔNG cho mọi hành khách
    currency: str
    cabin: str
    legs: list[Leg] = field(default_factory=list)      # chiều đi (+ chiều về nếu khứ hồi)

    def to_dict(self) -> dict:
        """Vé rút gọn dạng dict."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "FlightBrief":
        """Dựng lại vé rút gọn từ dict."""
        return cls(**{**data, "legs": [Leg(**leg) for leg in data.get("legs") or []]})


def brief_flights(flights: list[dict]) -> list[FlightBrief]:
    """Vé đã parse (flight_parser.format_duffel_flight_display) → bản rút gọn, giữ nguyên thứ tự Duffel."""
    return [_brief(flight) for flight in flights]


def displayed(briefs: list[FlightBrief], filters: dict, passengers: int) -> list[FlightBrief]:
    """Như applyFlightFilters của frontend: lọc theo bộ lọc hiển thị rồi sắp xếp theo sort_preference (ổn định).
    passengers: tổng số khách (max_price so với giá/người)."""
    kept = [brief for brief in briefs if _matches(brief, filters, passengers)]
    sort = _plain(filters.get("sort_preference"))
    sort_key = SORT_KEYS.get(sort)
    return sorted(kept, key=sort_key) if sort_key else kept


def resolve_references(message: str, matching: list[FlightBrief]) -> list[FlightBrief]:
    """Chuyến khách nhắc bằng so sánh nhất ("rẻ nhất", "bay nhanh nhất"…) trong các chuyến khớp bộ lọc.
    Không nhận ra → []."""
    if not matching:
        return []
    text = fold(message)
    picked = []
    for phrase, (key, largest) in SUPERLATIVES.items():
        if phrase in text:
            picked.append(_extreme(matching, key, largest))
    return list({brief.id: brief for brief in picked}.values())


def flight_key(flight_number: str | None) -> str | None:
    """'VJ0805' / 'vj 805' / 'VJ-805' → 'VJ805'; không phải số hiệu chuyến (vd 'VN', 'off_123') → None."""
    match = FLIGHT_NUMBER.fullmatch((flight_number or "").strip().upper())
    return f"{match.group(1)}{int(match.group(2))}" if match else None


def flight_keys_in(text: str) -> set[str]:
    """Mọi số hiệu chuyến xuất hiện trong câu (đã chuẩn hoá như flight_key)."""
    return {f"{code}{int(digits)}" for code, digits in FLIGHT_NUMBER.findall((text or "").upper())}


def brief_line(brief: FlightBrief, passengers: int) -> str:
    """'[VN] VN213 HAN→DAD 07:45 20/11/2026 → 09:55 20/11/2026 · 2h 10m · bay thẳng · 1.590.000 VND/người'
    (+ ' | về …' nếu khứ hồi)."""
    legs = [_leg_text(leg) for leg in brief.legs] or ["(không có hành trình)"]
    line = f"[{', '.join(brief.airlines)}] {legs[0]} · {_price_text(brief, passengers)}"
    if len(legs) > 1:
        line += " | về " + " | ".join(legs[1:])
    return line


def total_minutes(brief: FlightBrief) -> float:
    """Tổng thời gian bay của mọi chiều (phút)."""
    if not brief.legs:
        return LAST
    return sum(duration_minutes(leg.duration) for leg in brief.legs)


def duration_minutes(duration: str | None) -> float:
    """'2h 30m' / '45m' / '1d 2h' → phút; như durationMinutes của frontend."""
    days = re.search(r"(\d+)d", duration or "")
    hours = re.search(r"(\d+)h", duration or "")
    minutes = re.search(r"(\d+)m", duration or "")
    if not (days or hours or minutes):
        return LAST
    return sum(int(match.group(1)) * scale for match, scale in ((days, 1440), (hours, 60), (minutes, 1)) if match)


def format_money(amount: float) -> str:
    """Số tiền có dấu chấm ngăn cách hàng nghìn."""
    return f"{amount:,.0f}".replace(",", ".")


def highlight_line(brief: FlightBrief, passengers: int) -> str:
    """Dòng nổi bật trong khối trạng thái: '[VJ] VJ0805 · 07:45 → 09:55 · 2.562.815 VND/người' (+ ' | về …').
    CỐ Ý chỉ có số hiệu, hãng, giờ đi–đến, giá/người — không hành lý / máy bay / hạng: LLM hay chép thông tin
    thừa đó vào câu trả lời lượt tìm vé (khách chưa hỏi), và dễ gán nhầm sang chuyến khác."""
    legs = [f"{leg.flight_number} {_hour(leg.departure_at)} → {_hour(leg.arrival_at)}" for leg in brief.legs]
    line = f"[{', '.join(brief.airlines)}] {legs[0] if legs else '(không có hành trình)'}"
    if len(legs) > 1:
        line += " | về " + " | ".join(legs[1:])
    return f"{line} · {_per_person_text(brief, passengers)}"


def price_per_person(total: float, passengers: int) -> float:
    """Giá/người = tổng / số khách (trung bình — vé trẻ em / em bé thực tế rẻ hơn người lớn)."""
    return total / max(1, passengers)


# ── hàm phụ ───────────────────────────────────────────────────────────────────────────────────────────────────

def _brief(flight: dict) -> FlightBrief:
    """Rút gọn vé đầy đủ thành FlightBrief."""
    legs = []
    for itinerary in flight.get("itineraries") or []:
        departure, arrival = itinerary.get("departure") or {}, itinerary.get("arrival") or {}
        legs.append(Leg(flight_number=itinerary.get("flightNumber") or "", origin=departure.get("iata") or "",
                        destination=arrival.get("iata") or "", departure_at=departure.get("at") or "",
                        arrival_at=arrival.get("at") or "", duration=itinerary.get("duration") or "",
                        stops=int(itinerary.get("stops") or 0)))
    return FlightBrief(id=str(flight.get("id")), airlines=[code.upper() for code in flight.get("airlines") or []],
                       price=float(flight.get("price") or 0), currency=flight.get("currency") or "VND",
                       cabin=(flight.get("cabin") or "").upper(), legs=legs)


def _matches(brief: FlightBrief, filters: dict, passengers: int) -> bool:
    """Từng điều kiện như matchesFilters (frontend)."""
    max_price = filters.get("max_price")
    if max_price is not None and price_per_person(brief.price, passengers) > max_price:    # GIÁ/NGƯỜI — như frontend
        return False
    if filters.get("non_stop") and any(leg.stops > 0 for leg in brief.legs):
        return False
    travel_class = _plain(filters.get("travel_class"))
    if travel_class and brief.cabin != str(travel_class).upper():
        return False
    preferred = filters.get("preferred_airlines") or []
    if preferred and not any(code in preferred for code in brief.airlines):
        return False
    excluded = filters.get("excluded_airlines") or []
    if excluded and any(code in excluded for code in brief.airlines):
        return False
    return _hour_ok(brief, filters.get("start_hour"), filters.get("end_hour"))


def _hour_ok(brief: FlightBrief, start_hour: int | None, end_hour: int | None) -> bool:
    """Giờ cất cánh có nằm trong khoảng giờ lọc không."""
    hour = _departure_hour(brief)
    if hour is None:
        return True
    if start_hour is not None and hour < start_hour:
        return False
    return end_hour is None or hour <= end_hour


def _departure_hour(brief: FlightBrief) -> int | None:
    """Giờ cất cánh của chiều đi."""
    match = re.search(r"T(\d{2}):", brief.legs[0].departure_at) if brief.legs else None
    return int(match.group(1)) if match else None


def _time_value(at: str | None) -> float:
    """Thời điểm dạng số để sắp xếp; thiếu thì xếp cuối."""
    try:
        return datetime.fromisoformat(at).timestamp()
    except (TypeError, ValueError):
        return LAST


SORT_KEYS = {
    "price_asc": lambda brief: brief.price,
    "price_desc": lambda brief: -brief.price,
    "departure_time": lambda brief: _time_value(brief.legs[0].departure_at if brief.legs else None),
    "arrival_time": lambda brief: _time_value(brief.legs[0].arrival_at if brief.legs else None),
    "duration_asc": total_minutes,
}
EXTREME_KEYS = {"price": lambda brief: brief.price,
                "departure": SORT_KEYS["departure_time"],
                "duration": total_minutes}


def _plain(value):
    """Enum (sort_preference / travel_class trong state) → giá trị chuỗi."""
    return getattr(value, "value", value)


def _extreme(matching: list[FlightBrief], key: str, largest: bool) -> FlightBrief:
    """Chuyến có giá trị nhỏ nhất / lớn nhất theo tiêu chí."""
    choose = max if largest else min
    return choose(matching, key=EXTREME_KEYS[key])     # hoà → chuyến đứng trước (theo sắp xếp hiện tại)


def _leg_text(leg: Leg) -> str:
    """Mô tả một chiều bay: số hiệu, chặng, giờ, thời gian bay, điểm dừng."""
    stops = "bay thẳng" if leg.stops == 0 else f"{leg.stops} điểm dừng"
    return (f"{leg.flight_number} {leg.origin}→{leg.destination} {_clock(leg.departure_at)} → "
            f"{_clock(leg.arrival_at)} · {leg.duration} · {stops}")


def _clock(at: str) -> str:
    """'2026-11-20T07:45:00' → '07:45 20/11/2026'."""
    try:
        return datetime.fromisoformat(at).strftime("%H:%M %d/%m/%Y")
    except (TypeError, ValueError):
        return at or "?"


def _hour(at: str) -> str:
    """'2026-11-20T07:45:00' → '07:45'."""
    try:
        return datetime.fromisoformat(at).strftime("%H:%M")
    except (TypeError, ValueError):
        return at or "?"


def _per_person_text(brief: FlightBrief, passengers: int) -> str:
    """Giá mỗi người dạng chữ."""
    approx = "~" if passengers > 1 else ""            # > 1 khách: trung bình (vé trẻ em / em bé rẻ hơn)
    return f"{approx}{format_money(price_per_person(brief.price, passengers))} {brief.currency}/người"


def _price_text(brief: FlightBrief, passengers: int) -> str:
    """Giá mỗi người kèm tổng tiền khi có nhiều khách."""
    if passengers <= 1:
        return f"{format_money(brief.price)} {brief.currency}/người"
    per_person = price_per_person(brief.price, passengers)
    return (f"~{format_money(per_person)} {brief.currency}/người "
            f"(tổng {format_money(brief.price)} {brief.currency} cho {passengers} khách)")
