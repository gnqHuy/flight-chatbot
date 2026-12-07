"""
app/ai_orchestrator/graph/nodes/analyze_flights_node.py — so sánh / phân tích các chuyến khách chọn.

Đọc state: tasks (task analyze_flights), action_targets (compare_flights / compare_airlines do extract ghi),
current_search_id (vé đầy đủ ở Redis), search_filters + last_search (graph/turn_facts — CÙNG nguồn sự thật với
final_response: các chuyến khớp bộ lọc hiện tại). Ghi: node_results, tasks, action_targets (xoá sau khi dùng),
ui_actions (require_flight_selection khi không biết so chuyến nào).

Chọn chuyến:
  1. extract đã ghi số hiệu / hãng (compare_flights / compare_airlines) → như trước; số hiệu không khớp chuyến nào
     trong kết quả (và không có hãng) → coi như không có, đi tiếp bước 2–3 (trước đây trả "[KHÔNG TÌM THẤY]" mà
     không hiện form);
  2. không có → so sánh nhất trên các chuyến khớp bộ lọc: "chuyến rẻ nhất", "bay nhanh nhất", "chuyến sớm nhất"…
     (flight_view.resolve_references). KHÔNG hiểu theo vị trí ("hai chuyến đầu") — panel chia tab theo hãng, thứ tự
     khách thấy phụ thuộc tab đang mở;
  3. vẫn không biết → hiện form chọn chuyến (require_flight_selection), khách tick chọn trên màn hình.
Giá trong context: giá/người + tổng (VND), số khách lấy từ search_filters (turn_facts.passenger_count).
"""
from app.ai_orchestrator.graph import turn_facts
from app.ai_orchestrator.graph.state import ChatState
from app.core.constants import ContextTag
from app.core.enums import ChatIntent
from app.services.redis_service import redis_service
from app.utils.flight_analysis import build_analysis_context
from app.utils.flight_view import brief_line, flight_key, resolve_references
from app.utils.helpers import CLEAR, consume_task, intent_of

# ghi chú cho bước trả lời — graph/response_templates.py nhận ra đúng chuỗi này (đổi chữ = đổi cả bên đó)
NO_SEARCH_NOTE = f"{ContextTag.SYS_NOT_FOUND}: Vui lòng tìm vé trước khi yêu cầu phân tích."
EXPIRED_NOTE = f"{ContextTag.SYS_NOT_FOUND}: Phiên tìm kiếm hết hạn. Vui lòng tìm vé lại."


def analyze_flights_node(state: ChatState) -> dict:
    """Node so sánh chuyến bay: dựng bảng so sánh và ưu / nhược điểm từ các chuyến khách chọn."""
    action_targets = state.get("action_targets", {})
    current_search_id = state.get("current_search_id")
    remaining_tasks = consume_task(state.get("tasks", []), ChatIntent.ANALYZE_FLIGHTS)
    passengers = turn_facts.passenger_count(state.get("search_filters") or {})

    comp_airlines = action_targets.get("compare_airlines", [])
    comp_flights = action_targets.get("compare_flights", [])
    criteria = action_targets.get("analysis_criteria") or []

    if not current_search_id or current_search_id == CLEAR:
        return {
            "node_results": [NO_SEARCH_NOTE],
            "tasks": remaining_tasks,
        }

    flights = redis_service.get_flight_offers(current_search_id)
    if not flights:
        return {
            "node_results": [EXPIRED_NOTE],
            "tasks": remaining_tasks,
        }

    if comp_flights and not comp_airlines and not _any_flight_matches(flights, comp_flights):
        comp_flights = []                      # số hiệu không có trong kết quả tìm → hỏi khách chọn
    if comp_airlines or comp_flights:
        analysis_context = build_analysis_context(flights=flights, target_flights=comp_flights,
                                                  target_airlines=comp_airlines, passengers=passengers,
                                                  criteria=criteria)
        return _analysis_output(analysis_context, remaining_tasks)

    picked_note, picked_ids = _picked_by_superlative(state)
    if picked_ids:
        analysis_context = build_analysis_context(flights=flights, target_offer_ids=picked_ids,
                                                  passengers=passengers, criteria=criteria)
        return _analysis_output(f"{picked_note}\n{analysis_context}", remaining_tasks)

    return {
        "node_results": [f"{ContextTag.NEED_FLIGHT_SELECTION}: Form chọn chuyến đã hiện — mời khách tick chọn các "
                         "chuyến muốn so sánh trên màn hình."],
        "ui_actions": [{"type": "require_flight_selection", "payload": {"search_id": current_search_id}}],
        "tasks": remaining_tasks,
    }


def _any_flight_matches(flights: list[dict], targets: list[str]) -> bool:
    """Có vé nào trùng id offer (/resume) hoặc số hiệu chặng (đã chuẩn hoá: VJ805 = VJ0805) với targets không."""
    target_ids = set(targets)
    target_keys = {flight_key(target) for target in targets} - {None}
    for flight in flights:
        if flight.get("id") in target_ids:
            return True
        for itinerary in flight.get("itineraries") or []:
            if flight_key(itinerary.get("flightNumber")) in target_keys:
                return True
    return False


def _picked_by_superlative(state: ChatState) -> tuple[str, list[str]]:
    """(ghi chú cho LLM, id vé) của các chuyến khách nhắc bằng so sánh nhất trong các chuyến khớp bộ lọc."""
    view = turn_facts.search_view(state)
    if view.status != turn_facts.SEARCH_FOUND:
        return "", []
    # đoạn câu của task trước (câu nhiều ý); extract tách đoạn có thể hụt mất cụm "rẻ nhất" → thử cả tin nhắn
    picked = (resolve_references(_task_text(state), view.matching)
              or resolve_references(state.get("user_message", ""), view.matching))
    if not picked:
        return "", []
    lines = ["(Chuyến khách nhắc tới, trong các chuyến khớp bộ lọc hiện tại:"]
    lines += [f"  - {brief_line(brief, view.passengers)}" for brief in picked]
    lines[-1] += ")"
    return "\n".join(lines), [brief.id for brief in picked]


def _task_text(state: ChatState) -> str:
    """Đoạn câu của task phân tích (extract đã tách khỏi câu nhiều ý)."""
    task = next((task for task in state.get("tasks") or [] if intent_of(task) == ChatIntent.ANALYZE_FLIGHTS), None)
    return task.query_context if task else ""


def _analysis_output(analysis_context: str, remaining_tasks: list) -> dict:
    """Kết quả của node: context phân tích, tác vụ còn lại, xoá mục tiêu so sánh."""
    return {
        "node_results": [f"{ContextTag.FLIGHT_ANALYSIS}:\n{analysis_context}"],
        "tasks": remaining_tasks,
        "action_targets": {},           # reset target sau khi xử lý xong
    }
