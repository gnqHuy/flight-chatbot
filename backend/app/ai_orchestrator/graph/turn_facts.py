"""
app/ai_orchestrator/graph/turn_facts.py — "nguồn sự thật" của lượt: trạng thái hiện tại do CODE dựng, đưa cho LLM.

final_response (khối [TRẠNG THÁI HIỆN TẠI] trong prompt) và analyze_flights (các chuyến khớp bộ lọc để hiểu
"chuyến rẻ nhất", "bay nhanh nhất") cùng đọc từ đây → LLM không phải tự suy hành trình / ngày từ lịch sử chat.

Đọc state: search_filters (đã merge), last_search (search_flights ghi), current_search_id, ui_actions của lượt.
Không đọc Redis / DB.

last_search (state, search_flights ghi — không lưu vé đầy đủ, vé đầy đủ ở Redis):
    {"status": "found" | "not_found", "search_id", "core": {thông số cốt lõi lúc tìm}, "passengers": N,
     "flights": [FlightBrief.to_dict(), …] theo thứ tự Duffel}
Chỉ coi là kết quả CỦA HÀNH TRÌNH HIỆN TẠI khi "core" khớp search_filters (đổi chặng / ngày / số khách → cũ).
Bản rút gọn còn giá USD (lưu trước khi flight_parser đổi sang VND) → cũ, như vé Redis cùng thời (redis_service).
Phần kết quả tìm vé trong khối: số chuyến tìm được, số chuyến khớp bộ lọc, 3 dòng Rẻ nhất / Cất cánh sớm nhất /
Thời gian bay ngắn nhất (số hiệu, hãng, giờ đi–đến, giá/người) — KHÔNG liệt kê chuyến, KHÔNG hành lý.
"""
from dataclasses import dataclass, field
from datetime import date

from app.core.enums import ComponentType
from app.services import airports
from app.utils.flight_parser import DISPLAY_CURRENCY
from app.utils.flight_view import EXTREME_KEYS, FlightBrief, displayed, format_money, highlight_line
from app.utils.helpers import CLEAR

# thông số quyết định kết quả Duffel — giống CORE_FIELDS của extract_intent (đổi 1 trong số này → tìm lại)
CORE_FIELDS = ("origin", "destination", "departure_date", "return_date", "round_trip",
               "adults", "children", "infants", "travel_class")
VI_WEEKDAYS = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")
SEARCH_FOUND = "found"
SEARCH_NOT_FOUND = "not_found"
SEARCH_NONE = "none"
TRAVEL_CLASS_TEXT = {"ECONOMY": "Phổ thông", "PREMIUM_ECONOMY": "Phổ thông đặc biệt", "BUSINESS": "Thương gia",
                     "FIRST": "Hạng nhất"}
SORT_TEXT = {"price_asc": "giá thấp → cao", "price_desc": "giá cao → thấp", "departure_time": "giờ cất cánh sớm nhất",
             "arrival_time": "giờ hạ cánh sớm nhất", "duration_asc": "thời gian bay ngắn nhất"}
PENDING_FORM_TEXT = {
    ComponentType.REQUIRE_LOCATION.value: "ô chọn sân bay (điểm đi / đến)",
    ComponentType.REQUIRE_DATE.value: "lịch chọn ngày bay",
    ComponentType.REQUIRE_AGE_CONFIRMATION.value: "ô nhập tuổi trẻ em",
    ComponentType.REQUIRE_FLIGHT_SELECTION.value: "ô tick chọn chuyến để so sánh",
}


@dataclass
class SearchView:
    """Kết quả tìm vé của hành trình hiện tại: các chuyến khớp bộ lọc hiển thị, đã sắp xếp như panel."""
    status: str                                  # SEARCH_FOUND | SEARCH_NOT_FOUND | SEARCH_NONE
    total: int = 0                               # số chuyến Duffel trả (trước bộ lọc hiển thị)
    passengers: int = 1
    matching: list[FlightBrief] = field(default_factory=list)


def facts_text(state: dict, include_pending_ui: bool = True) -> str:
    """Khối [TRẠNG THÁI HIỆN TẠI] — dữ liệu duy nhất LLM được dùng để mô tả hành trình / kết quả / form đang chờ.
    include_pending_ui=False (final-v1): lời mời điền form do code thêm cuối câu trả lời → không báo LLM, tránh nói 2 lần."""
    filters = state.get("search_filters") or {}
    view = search_view(state)
    pending = pending_ui_text(state.get("ui_actions") or []) if include_pending_ui else ""
    sections = [itinerary_text(filters), display_filters_text(filters), search_text(view), pending]
    return "\n".join(section for section in sections if section)


def search_view(state: dict) -> SearchView:
    """last_search còn đúng với hành trình hiện tại → các chuyến khớp bộ lọc (lọc + sắp xếp như frontend)."""
    filters = state.get("search_filters") or {}
    last = state.get("last_search") or {}
    if not last or last.get("core") != core_snapshot(filters):
        return SearchView(SEARCH_NONE)
    if last.get("status") == SEARCH_NOT_FOUND:
        return SearchView(SEARCH_NOT_FOUND)
    current_id = state.get("current_search_id")
    if last.get("status") != SEARCH_FOUND or not current_id or current_id == CLEAR or current_id != last.get("search_id"):
        return SearchView(SEARCH_NONE)
    briefs = [FlightBrief.from_dict(item) for item in last.get("flights") or []]
    if any(brief.currency != DISPLAY_CURRENCY for brief in briefs):
        return SearchView(SEARCH_NONE)                    # bản rút gọn giá USD — vé Redis cùng lúc cũng đã hết hạn
    passengers = int(last.get("passengers") or 1)
    return SearchView(SEARCH_FOUND, total=len(briefs), passengers=passengers,
                      matching=displayed(briefs, filters, passengers))


def new_last_search(status: str, filters: dict, search_id: str | None = None,
                    briefs: list[FlightBrief] | None = None) -> dict:
    """Giá trị state.last_search do search_flights ghi."""
    return {"status": status, "search_id": search_id, "core": core_snapshot(filters),
            "passengers": passenger_count(filters), "flights": [brief.to_dict() for brief in briefs or []]}


def core_snapshot(filters: dict) -> dict:
    """Giá trị các tham số cốt lõi của trạng thái tìm kiếm."""
    return {key: _plain(filters.get(key)) for key in CORE_FIELDS}


def passenger_count(filters: dict) -> int:
    """Tổng số hành khách."""
    return int(filters.get("adults") or 1) + int(filters.get("children") or 0) + int(filters.get("infants") or 0)


def format_day(iso_day: str | None) -> str | None:
    """'2026-11-20' → '20/11/2026 (Thứ Sáu)' — LLM chép nguyên, không tự tính thứ / ngày."""
    if not iso_day:
        return None
    try:
        day = date.fromisoformat(str(iso_day))
    except ValueError:
        return str(iso_day)
    return f"{day:%d/%m/%Y} ({VI_WEEKDAYS[day.weekday()]})"


# ── từng phần của khối ────────────────────────────────────────────────────────────────────────────────────────

def itinerary_text(filters: dict) -> str:
    """Hành trình, ngày đi / về, số khách dạng chữ cho prompt."""
    origin, destination = filters.get("origin"), filters.get("destination")
    route = f"{_place(origin)} → {_place(destination)}"
    trip = "khứ hồi" if filters.get("round_trip") else "một chiều"
    lines = [f"- Hành trình: {route}, {trip}",
             f"- Ngày đi: {format_day(filters.get('departure_date')) or 'chưa có'}"]
    if filters.get("round_trip"):
        lines.append(f"- Ngày về: {format_day(filters.get('return_date')) or 'chưa có'}")
    lines.append(f"- Hành khách: {_passengers_text(filters)}")
    travel_class = _plain(filters.get("travel_class"))
    if travel_class:
        lines.append(f"- Hạng ghế: {TRAVEL_CLASS_TEXT.get(str(travel_class).upper(), travel_class)}")
    return "\n".join(lines)


def display_filters_text(filters: dict) -> str:
    """Bộ lọc hiển thị đang áp dụng dạng chữ."""
    parts = []
    if filters.get("preferred_airlines"):
        parts.append(f"chỉ hãng {', '.join(filters['preferred_airlines'])}")
    if filters.get("excluded_airlines"):
        parts.append(f"bỏ hãng {', '.join(filters['excluded_airlines'])}")
    if filters.get("max_price") is not None:
        parts.append(f"giá/người tối đa {format_money(filters['max_price'])} VND")
    if filters.get("non_stop"):
        parts.append("chỉ bay thẳng")
    hours = _hours_text(filters.get("start_hour"), filters.get("end_hour"))
    if hours:
        parts.append(hours)
    sort = _plain(filters.get("sort_preference"))
    if sort:
        parts.append(f"sắp xếp {SORT_TEXT.get(sort, sort)}")
    return f"- Bộ lọc đang áp dụng: {'; '.join(parts)}" if parts else "- Bộ lọc đang áp dụng: không có"


def search_text(view: SearchView) -> str:
    """Trạng thái tìm vé của lượt cho prompt: chưa tìm, không có chuyến, hoặc số chuyến và chuyến nổi bật."""
    if view.status == SEARCH_NONE:
        # "chưa tìm" ≠ "không có chuyến": câu cũ ("chưa có kết quả tìm vé…") khiến LLM nói "chưa tìm thấy chuyến"
        return (f"- flight_search={SEARCH_NONE}: lượt này chưa có danh sách vé để tham chiếu (KHÔNG có nghĩa là không có "
                "chuyến — không nói \"không / chưa tìm thấy chuyến\").")
    if view.status == SEARCH_NOT_FOUND:
        return f"- flight_search={SEARCH_NOT_FOUND}: đã tìm, KHÔNG có chuyến nào cho hành trình hiện tại."
    lines = [f"- flight_search={SEARCH_FOUND}: tìm được {view.total} chuyến; {len(view.matching)} chuyến khớp "
             f"bộ lọc hiện tại."]
    if not view.matching:
        lines.append("  Không chuyến nào khớp bộ lọc hiện tại (vẫn CÓ chuyến nếu nới / bỏ bộ lọc).")
        return "\n".join(lines)
    # KHÔNG đưa danh sách chuyến: LLM liệt kê lại cả danh sách (khách đã thấy trên màn hình) và lượt sau chép số
    # hiệu từ lịch sử sang compare_flights. Chỉ 3 dòng nổi bật; chi tiết 1 chuyến lấy từ analyze_flights.
    lines.append("  (Danh sách chi tiết đang hiển thị trên màn hình.)")
    lines += _highlights(view)
    return "\n".join(lines)


def pending_ui_text(ui_actions: list[dict]) -> str:
    """Các form đang chờ khách điền dạng chữ."""
    pending = []
    for action in ui_actions:
        text = PENDING_FORM_TEXT.get(action.get("type"))
        if text and text not in pending:
            pending.append(text)
    if not pending:
        return ""
    return f"- Giao diện đang chờ khách: {', '.join(pending)} (vừa hiện dưới câu trả lời)"


# ── hàm phụ ───────────────────────────────────────────────────────────────────────────────────────────────────

def _highlights(view: SearchView) -> list[str]:
    """Chuyến rẻ nhất / bay sớm nhất / nhanh nhất trong số KHỚP BỘ LỌC — code tính, LLM không phải so."""
    labels = (("Rẻ nhất", "price"), ("Cất cánh sớm nhất", "departure"), ("Thời gian bay ngắn nhất", "duration"))
    lines = []
    for label, key in labels:
        brief = min(view.matching, key=EXTREME_KEYS[key])
        lines.append(f"  {label}: {highlight_line(brief, view.passengers)}")
    return lines


def _place(iata: str | None) -> str:
    """Tên sân bay theo mã IATA, không có thì "chưa có"."""
    return airports.label(iata) if iata else "chưa có"


def _passengers_text(filters: dict) -> str:
    """Số khách theo loại dạng chữ."""
    adults = filters.get("adults")
    parts = [f"{adults or 1} người lớn" + ("" if adults else " (mặc định)")]
    if filters.get("children"):
        parts.append(f"{filters['children']} trẻ em")
    if filters.get("infants"):
        parts.append(f"{filters['infants']} em bé")
    return ", ".join(parts)


def _hours_text(start_hour: int | None, end_hour: int | None) -> str | None:
    """Khoảng giờ cất cánh của bộ lọc dạng chữ."""
    if start_hour is None and end_hour is None:
        return None
    if end_hour is None:
        return f"cất cánh từ {start_hour}h"
    if start_hour is None:
        return f"cất cánh đến {end_hour}h"
    return f"cất cánh {start_hour}h–{end_hour}h"


def _plain(value):
    """Giá trị thô của enum."""
    return getattr(value, "value", value)
