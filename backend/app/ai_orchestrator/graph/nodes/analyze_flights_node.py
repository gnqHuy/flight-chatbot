from app.ai_orchestrator.graph.state import ChatState
from app.utils.helpers import consume_task
from app.core.constants import ContextTag
from app.core.enums import ChatIntent
from app.services.redis_service import redis_service
from app.utils.flight_analysis import build_analysis_context

def analyze_flights_node(state: ChatState) -> dict:
    print("\n🔹🔹🔹 --- VÀO TRẠM PHÂN TÍCH CHUYẾN BAY ---")
    
    action_targets = state.get("action_targets", {})
    current_search_id = state.get("current_search_id")
    tasks = state.get("tasks", [])
    remaining_tasks = consume_task(tasks, ChatIntent.ANALYZE_FLIGHTS)
    
    comp_airlines = action_targets.get("compare_airlines", [])
    comp_flights = action_targets.get("compare_flights", [])
    
    if not current_search_id or current_search_id == "CLEAR":
        return {
            "node_results": [f"{ContextTag.SYS_NOT_FOUND}: Vui lòng tìm vé trước khi yêu cầu phân tích."],
            "tasks": remaining_tasks,
        }

    flights = redis_service.get_flight_offers(current_search_id)
    if not flights:
        return {
            "node_results": [f"{ContextTag.SYS_NOT_FOUND}: Phiên tìm kiếm hết hạn. Vui lòng tìm vé lại."],
            "tasks": remaining_tasks,
        }

    if not comp_airlines and not comp_flights:
        return {
            "node_results": [f"{ContextTag.SYS_NOT_FOUND}: Dạ, để so sánh chi tiết, bạn tick chọn các chuyến bay trên màn hình giúp mình nhé!"],
            "ui_actions": [{"type": "require_flight_selection", "payload": {"search_id": current_search_id}}],
            "tasks": remaining_tasks
        }

    analysis_context = build_analysis_context(
        flights=flights,
        target_flights=comp_flights,
        target_airlines=comp_airlines
    )

    return {
        "node_results": [f"{ContextTag.FLIGHT_ANALYSIS}:\n{analysis_context}"],
        "tasks": remaining_tasks,
        "action_targets": {} # Reset target sau khi xử lý xong
    }