from app.ai_orchestrator.graph.state import ChatState
from app.utils.cache_manager import recover_cache
from app.utils.helpers import consume_task
from app.core.constants import ContextTag
from app.services.redis_service import redis_service

async def filter_sort_flights_node(state: ChatState) -> dict:
    print("\n🔹🔹🔹 --- VÀO TRẠM LỌC & SẮP XẾP CHUYẾN BAY (Generative UI) ---")
    
    search_filters = state.get("search_filters", {})
    current_search_id = state.get("current_search_id")
    tasks = state.get("tasks", [])    
    
    # 1. Kịch bản lỗi Cache / Chưa tìm vé
    if not current_search_id or current_search_id == "CLEAR":
        # Bắn cờ đẩy luồng về trạm SEARCH_FLIGHT
        return {
            "current_search_id": "CLEAR", 
            "tasks": consume_task(tasks, "FILTER_SORT_FLIGHTS", push_next="SEARCH_FLIGHT")
        }

    cached_data = redis_service.get_flight_offers(current_search_id)
    if not cached_data:
        cached_data = await recover_cache(current_search_id)
        if not cached_data:
            return {
                "node_results": [f"{ContextTag.SYS_NOT_FOUND}: Phiên đã hết hạn. Hệ thống sẽ tìm lại."],
                "current_search_id": "CLEAR", 
                "tasks": consume_task(tasks, "FILTER_SORT_FLIGHTS", push_next="SEARCH_FLIGHT")
            }

    # 2. Xây dựng Payload gửi cho Frontend Filter
    target_filter_keys = [
        "max_price", "start_hour", "end_hour", "non_stop", 
        "preferred_airlines", "excluded_airlines", "travel_class"
    ]
    
    fe_filters = {k: search_filters[k] for k in target_filter_keys if k in search_filters}

    sort_pref = search_filters.get("sort_preference")
    sort_val = sort_pref.value if hasattr(sort_pref, 'value') else str(sort_pref) if sort_pref else None

    # 3. Kích hoạt Generative UI Action
    return {
        "node_results": [f"{ContextTag.FILTER_APPLIED}: Đã áp dụng bộ lọc."],
        "action": {
            "type": "apply_filters",
            "payload": {
                "search_id": current_search_id,
                "filters": fe_filters,
                "sort": sort_val
            }
        },
        "tasks": consume_task(tasks, "FILTER_SORT_FLIGHTS")
    }