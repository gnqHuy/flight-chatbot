"""Kiểu dữ liệu trạng thái của graph LangGraph: trạng thái tìm kiếm, mục tiêu so sánh và reducer từng trường."""
from typing import TypedDict, Annotated, List, Dict, Any, Optional
from app.schemas.chat_state import Task
from app.utils.helpers import merge_chat_history, merge_dicts, merge_node_results, merge_saved_flights, merge_search_id, merge_tasks, merge_ui_actions, overwrite_dict


class SearchFiltersState(TypedDict, total=False):
    """Trạng thái tìm kiếm: tham số chuyến bay và bộ lọc hiển thị."""
    origin: Optional[str]
    destination: Optional[str]
    departure_date: Optional[str]
    return_date: Optional[str]
    round_trip: bool
    travel_class: Optional[str]
    adults: int
    children: int
    infants: int
    need_age_confirmation: bool
    preferred_airlines: Optional[List[str]]
    excluded_airlines: Optional[List[str]]
    max_price: Optional[int]
    non_stop: Optional[bool]
    start_hour: Optional[int]
    end_hour: Optional[int]
    sort_preference: Optional[str]

class ActionTargetsState(TypedDict, total=False):
    """Mục tiêu của tác vụ so sánh: chuyến, hãng, tiêu chí."""
    compare_flights: Optional[List[str]]
    compare_airlines: Optional[List[str]]
    analysis_criteria: Optional[List[str]]

class ChatState(TypedDict):
    """Trạng thái của một hội thoại, lưu qua các lượt bằng checkpointer."""
    user_message: str  
    # hàng đợi task của lượt; node xoá task của mình bằng helpers.task_done (2 nhánh song song cùng ghi được)
    tasks: Annotated[List[Task], merge_tasks]
    node_results: Annotated[list[str], merge_node_results]
    search_filters: Annotated[SearchFiltersState, merge_dicts] 
    action_targets: Annotated[ActionTargetsState, overwrite_dict]
    language: str
    ui_actions: Annotated[list[dict], merge_ui_actions]   # action giao diện của mọi node trong lượt (cộng dồn)
    error_msg: Optional[str]
    response_text: str
    current_search_id: Annotated[Optional[str], merge_search_id]
    chat_history: Annotated[dict, merge_chat_history]
    saved_flights: Annotated[list[dict], merge_saved_flights]
    # kết quả tìm vé gần nhất, rút gọn (graph/turn_facts.py) — ghi đè mỗi lần search_flights tìm
    last_search: Optional[dict]
    # mã đoạn chính sách của LƯỢT NÀY ({code, airline, title, url} — retrieval.PolicyRef): policy_retrieval ghi,
    # final_response map dòng "NGUỒN:" của LLM → thẻ SHOW_SOURCES. chat_service gửi [CLEAR] đầu mỗi lượt
    policy_sources: Annotated[list[dict], merge_node_results]
    # task chính sách đã xử lý trong LƯỢT NÀY — final_response dựng [THÔNG TIN CHUYẾN KHÁCH HỎI] từ đây SAU khi nhánh vé
    # xong (policy_retrieval chạy song song với search_flights nên chưa có kết quả tìm vé). chat_service gửi [CLEAR]
    policy_tasks: Annotated[list[Task], merge_node_results]