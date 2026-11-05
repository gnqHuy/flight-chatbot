from app.ai_orchestrator.graph.state import ChatState
from app.core.constants import MAX_FLIGHTS_RETURNED, ContextTag, SUPPORTED_AIRLINES_SET
from app.services.flight_service import flight_service
from app.services.redis_service import redis_service
from app.utils.validators import validate_flight_params
from app.utils.helpers import consume_task

async def search_flights_node(state: ChatState) -> dict:
    print("\n🔹🔹🔹 --- VÀO TRẠM TÌM KIẾM TỔNG THỂ (API SEARCH) ---")
    
    search_filters = state.get("search_filters", {})
    current_search_id = state.get("current_search_id")
    current_tasks = state.get("tasks", [])
    remaining_tasks = consume_task(current_tasks, ["SEARCH_FLIGHT"])
    
    is_valid, error_msgs, state_updates = validate_flight_params(search_filters)
    
    if not is_valid:
        return {
            "node_results": error_msgs, 
            "action": None, 
            "tasks": remaining_tasks,
            "search_filters": state_updates if state_updates else {} 
        }

    # Logic Cache Check
    if current_search_id and current_search_id != "CLEAR":
        cached_data = redis_service.get_flight_offers(current_search_id)
        if cached_data:
            return {
                "node_results": [f"{ContextTag.FLIGHT_FOUND}: Đã tải lại danh sách vé từ bộ nhớ tạm."],
                "action": {
                    "type": "flight_list",
                    "payload": {"search_id": current_search_id}
                },
                "tasks": remaining_tasks
            }
        else:
            print(f"⚠️ [CACHE MISS]: Phiên {current_search_id} đã hết hạn. Kéo API mới...")

    origin = search_filters.get("origin")
    destination = search_filters.get("destination")
    departure_date = search_filters.get("departure_date")

    try:
        flights = await flight_service.search_flights(
            origin=origin,
            destination=destination,
            departure_date=departure_date,
            round_trip=search_filters.get("round_trip", False),
            return_date=search_filters.get("return_date"),
            adults=search_filters.get("adults", 1),
            children=search_filters.get("children", 0),
            infants=search_filters.get("infants", 0),
            travel_class=search_filters.get("travel_class"),
            included_airlines=SUPPORTED_AIRLINES_SET,
            max_offers=MAX_FLIGHTS_RETURNED
        )

        if not flights:
            return {
                "node_results": [f"{ContextTag.SYS_NOT_FOUND}: Không tìm thấy chuyến bay hợp lệ nào."], 
                "action": None, 
                "tasks": remaining_tasks,
                "current_search_id": "CLEAR"
            }
        
        search_id = redis_service.save_flight_offers(flights)
        
        return {
            "node_results": [f"{ContextTag.FLIGHT_FOUND}: Đã tải xong danh sách chuyến bay."],
            "action": {
                "type": "flight_list",
                "payload": {"search_id": search_id}
            },
            "current_search_id": search_id,
            "chat_history": {"search_ids": [search_id]},
            "tasks": remaining_tasks
        }
    except Exception as e:
        print(f"❌ [LỖI API]: {str(e)}")
        return {
            "node_results": [f"{ContextTag.SYS_ERROR}: Lỗi kết nối hệ thống."], 
            "tasks": remaining_tasks
        }