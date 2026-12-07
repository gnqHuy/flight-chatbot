"""
Luật sinh action giao diện (Generative UI) — hàm thuần, không gọi DB / LLM. LLM KHÔNG quyết định UI: node gọi các
hàm này theo trạng thái (thiếu trường nào, có kết quả gì), LLM chỉ viết câu trả lời.

  form_for_invalid_search  mỗi lượt 1 form, theo thứ tự: thiếu điểm đi / đến → REQUIRE_LOCATION (điểm đi trước);
                           thiếu ngày đi, hoặc khứ hồi thiếu ngày về → REQUIRE_DATE;
                           cần hỏi tuổi trẻ em → REQUIRE_AGE_CONFIRMATION
  flight_list_action       danh sách vé + bộ lọc hiển thị đang có (panel vé mở ra đã lọc đúng như state)
                           + passengers (tổng số khách: max_price so với giá/người, thẻ vé hiện giá/người)
"""
import re
from datetime import date

from app.ai_orchestrator.graph.turn_facts import passenger_count
from app.core.constants import now
from app.schemas.ui_actions import new_require_age, new_require_date, new_require_location, with_id
from app.services import airports

# bộ lọc hiển thị (lọc / sắp xếp client-side trên panel vé) — cùng tập với action apply_filters
DISPLAY_FILTER_KEYS = ("max_price", "start_hour", "end_hour", "non_stop",
                       "preferred_airlines", "excluded_airlines", "travel_class")
# "2 trẻ em", "hai bé", "3 cháu" → gợi ý số ô tuổi ban đầu (khách vẫn thêm / bớt được)
NUMBER_WORDS = {"một": 1, "hai": 2, "ba": 3, "bốn": 4, "năm": 5, "sáu": 6}
CHILD_COUNT = re.compile(r"(\d+|một|hai|ba|bốn|năm|sáu)\s*(?:đứa\s*)?(?:trẻ|bé|cháu|con|em bé|em)", re.I)
MAX_COUNT_HINT = 8


def form_for_invalid_search(filters: dict, user_message: str = "", today: date | None = None) -> dict | None:
    """Form cần khách điền khi chưa tìm được vé; None = lỗi khác (số khách, hãng…) → chỉ LLM hỏi lại bằng lời.
    `filters` phải là bộ lọc SAU khi áp state_updates của validator (ngày quá khứ đã bị xoá → hỏi lại ngày)."""
    origin, destination = filters.get("origin"), filters.get("destination")
    if not origin:
        return new_require_location("origin", airports.suggestions("origin", destination=destination))
    if not destination:
        return new_require_location("destination", airports.suggestions("destination", origin=origin))
    departure_date = filters.get("departure_date")
    if not departure_date:
        return new_require_date("departure_date", (today or now().date()).isoformat())
    if filters.get("round_trip") and not filters.get("return_date"):
        return new_require_date("return_date", departure_date)       # ngày về sớm nhất = ngày đi
    if filters.get("need_age_confirmation"):
        return new_require_age(count_hint(user_message))
    return None


def count_hint(text: str) -> int | None:
    """Số trẻ em khách nói trong câu (bằng số hoặc chữ), nếu đoán được."""
    match = CHILD_COUNT.search(text or "")
    if not match:
        return None
    raw = match.group(1).lower()
    count = int(raw) if raw.isdigit() else NUMBER_WORDS.get(raw)
    return count if count and 1 <= count <= MAX_COUNT_HINT else None


def display_filters(filters: dict) -> dict:
    """Phần bộ lọc hiển thị trong trạng thái tìm kiếm."""
    return {key: filters[key] for key in DISPLAY_FILTER_KEYS if key in filters}


def flight_list_action(search_id: str, filters: dict) -> dict:
    """flight_list kèm bộ lọc / sắp xếp đang có trong state → panel vé (và chip lọc nhanh) khớp với state."""
    sort = filters.get("sort_preference")
    return with_id({"type": "flight_list", "payload": {
        "search_id": search_id, "filters": display_filters(filters), "sort": getattr(sort, "value", sort),
        "passengers": passenger_count(filters)}})
