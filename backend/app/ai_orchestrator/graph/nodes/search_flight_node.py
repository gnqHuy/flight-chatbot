"""
app/ai_orchestrator/graph/nodes/search_flight_node.py — tìm vé (Duffel) + luật sinh giao diện.

  - Thiếu điểm đi / đến → REQUIRE_LOCATION; thiếu ngày đi / ngày về (khứ hồi) → REQUIRE_DATE; cần hỏi tuổi trẻ em
    → REQUIRE_AGE_CONFIRMATION (không gọi Duffel).
  - Tìm được vé → flight_list (kèm bộ lọc đang có); có khuyến mãi khớp chặng / ngày → SHOW_PROMO_CARD
    placement="flight_panel" + 1 dòng ngắn cho LLM nhắc khéo (promo_injector).
  - Ghi state.last_search (bản rút gọn danh sách vé / "không có chuyến") — nguồn sự thật cho final_response và
    analyze_flights (graph/turn_facts.py). Lỗi gọi Duffel → không ghi (giữ kết quả cũ).
Luật nằm ở graph/ui_rules.py; node chỉ quyết định khi nào gọi.
"""
import logging

from fastapi.concurrency import run_in_threadpool

from app.ai_orchestrator.graph import turn_facts, ui_rules
from app.ai_orchestrator.graph.state import ChatState
from app.core.constants import MAX_FLIGHTS_RETURNED, ContextTag, SUPPORTED_AIRLINES_SET
from app.core.enums import ChatIntent
from app.schemas.ui_actions import new_promo_card
from app.services.flight_service import flight_service
from app.services.redis_service import redis_service
from app.services.tracing import step_timer
from app.utils import promo_injector   # gọi qua tên module: test thay find_promotions bằng hàm giả
from app.utils.flight_view import brief_flights
from app.utils.helpers import consume_task, merge_dicts
from app.utils.validators import validate_flight_params

logger = logging.getLogger(__name__)
PROMO_PANEL = "flight_panel"
# ghi chú cho bước trả lời — graph/response_templates.py nhận ra đúng chuỗi này (đổi chữ = đổi cả bên đó)
NOT_FOUND_NOTE = f"{ContextTag.SYS_NOT_FOUND}: Không tìm thấy chuyến bay hợp lệ nào."
SEARCH_ERROR_NOTE = f"{ContextTag.SYS_ERROR}: Lỗi kết nối hệ thống."


async def search_flights_node(state: ChatState) -> dict:
    """Node tìm vé: kiểm tra tham số, hỏi thêm bằng form nếu thiếu, gọi Duffel và lưu kết quả."""
    search_filters = state.get("search_filters", {})
    current_search_id = state.get("current_search_id")
    remaining_tasks = consume_task(state.get("tasks", []), [ChatIntent.SEARCH_FLIGHT])

    is_valid, error_msgs, state_updates = validate_flight_params(search_filters)
    if not is_valid:
        output = {"node_results": error_msgs, "tasks": remaining_tasks, "search_filters": state_updates or {}}
        # áp state_updates trước khi chọn form: ngày đã qua bị validator xoá → hỏi lại ngày bằng REQUIRE_DATE
        filters_after_check = merge_dicts(search_filters, state_updates or {})
        form = ui_rules.form_for_invalid_search(filters_after_check, state.get("user_message", ""))
        if form:
            output["ui_actions"] = [form]
        return output

    if current_search_id and current_search_id != "CLEAR":
        cached = redis_service.get_flight_offers(current_search_id)
        if cached:
            output = await _found(current_search_id, search_filters, remaining_tasks,
                                  f"{ContextTag.FLIGHT_FOUND}: Đã tải lại danh sách vé từ bộ nhớ tạm.")
            # hội thoại cũ (trước khi có last_search) cũng có nguồn sự thật
            output["last_search"] = _found_summary(current_search_id, search_filters, cached)
            return output
        logger.info("Phiên %s đã hết hạn trong Redis → gọi Duffel lại", current_search_id)

    try:
        with step_timer.timed("search"):
            flights = await flight_service.search_flights(
                origin=search_filters.get("origin"),
                destination=search_filters.get("destination"),
                departure_date=search_filters.get("departure_date"),
                round_trip=search_filters.get("round_trip", False),
                return_date=search_filters.get("return_date"),
                adults=search_filters.get("adults", 1),
                children=search_filters.get("children", 0),
                infants=search_filters.get("infants", 0),
                travel_class=search_filters.get("travel_class"),
                included_airlines=SUPPORTED_AIRLINES_SET,
                max_offers=MAX_FLIGHTS_RETURNED,
            )
    except Exception:  # noqa: BLE001
        logger.exception("Lỗi gọi Duffel")
        return {"node_results": [SEARCH_ERROR_NOTE], "tasks": remaining_tasks}

    if not flights:
        return {"node_results": [NOT_FOUND_NOTE],
                "tasks": remaining_tasks, "current_search_id": "CLEAR",
                "last_search": turn_facts.new_last_search(turn_facts.SEARCH_NOT_FOUND, search_filters)}
    search_id = redis_service.save_flight_offers(flights)
    output = await _found(search_id, search_filters, remaining_tasks,
                          f"{ContextTag.FLIGHT_FOUND}: Đã tải xong danh sách chuyến bay.")
    output.update(current_search_id=search_id, chat_history={"search_ids": [search_id]},
                  last_search=_found_summary(search_id, search_filters, flights))
    return output


def _found_summary(search_id: str, filters: dict, flights: list[dict]) -> dict:
    """Bản rút gọn kết quả tìm vé lưu vào last_search."""
    return turn_facts.new_last_search(turn_facts.SEARCH_FOUND, filters, search_id, brief_flights(flights))


async def _found(search_id: str, filters: dict, remaining_tasks: list, note: str) -> dict:
    """Có danh sách vé: flight_list + (nếu khớp) dải khuyến mãi đầu panel."""
    node_results = [note]
    ui_actions = [ui_rules.flight_list_action(search_id, filters)]
    try:
        matches = await run_in_threadpool(promo_injector.find_promotions, search_id, filters)
    except Exception:  # noqa: BLE001 — gợi ý khuyến mãi là phụ, không làm hỏng kết quả tìm vé
        logger.exception("Tìm khuyến mãi khớp chặng lỗi")
        matches = []
    if matches:
        cards = [promo_injector.promo_card_item(match.promo, match.airline) for match in matches]
        ui_actions.append(new_promo_card(PROMO_PANEL, cards))
        node_results.append(promo_injector.promo_hint(matches))
    return {"node_results": node_results, "ui_actions": ui_actions, "tasks": remaining_tasks}
