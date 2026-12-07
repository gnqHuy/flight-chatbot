"""
app/ai_orchestrator/graph/nodes/filter_sort_flights_node.py — áp bộ lọc / sắp xếp lên danh sách vé đang có.

Không gọi Duffel: gửi action apply_filters (search_id, filters, sort, passengers) → frontend lọc client-side
(src/utils/flightFilters.ts). passengers = tổng số khách — max_price so với giá/người.
"""
from app.ai_orchestrator.graph.state import ChatState
from app.ai_orchestrator.graph.turn_facts import passenger_count
from app.core.constants import ContextTag
from app.core.enums import ChatIntent
from app.schemas.chat_state import Task
from app.services.redis_service import redis_service
from app.utils.helpers import CLEAR, consume_task

FE_FILTER_KEYS = ("max_price", "start_hour", "end_hour", "non_stop",
                  "preferred_airlines", "excluded_airlines", "travel_class")


def _redirect_to_search(state: ChatState, note: str | None = None) -> dict:
    """Chuyển tác vụ lọc thành tác vụ tìm vé mới khi chưa có hoặc đã hết phiên tìm."""
    search_task = Task(intent=ChatIntent.SEARCH_FLIGHT, query_context=state.get("user_message", ""))
    out = {"current_search_id": CLEAR,
           "tasks": consume_task(state.get("tasks"), ChatIntent.FILTER_SORT_FLIGHTS, next_task=search_task)}
    if note:
        out["node_results"] = [note]
    return out


async def filter_sort_flights_node(state: ChatState) -> dict:
    """Node lọc / sắp xếp danh sách vé đang hiển thị theo tham số mới."""
    filters = state.get("search_filters") or {}
    search_id = state.get("current_search_id")

    if not search_id or search_id == CLEAR:
        return _redirect_to_search(state)
    if not redis_service.exists(search_id):
        return _redirect_to_search(state, f"{ContextTag.USER_UPDATE}: Phiên tìm kiếm cũ đã hết hạn, đã tìm lại vé.")

    sort = filters.get("sort_preference")
    return {
        "node_results": [f"{ContextTag.FILTER_APPLIED}: Đã áp dụng bộ lọc."],
        "ui_actions": [{"type": "apply_filters", "payload": {
            "search_id": search_id,
            "filters": {k: filters[k] for k in FE_FILTER_KEYS if k in filters},
            "sort": getattr(sort, "value", sort),
            "passengers": passenger_count(filters),
        }}],
        "tasks": consume_task(state.get("tasks"), ChatIntent.FILTER_SORT_FLIGHTS),
    }
