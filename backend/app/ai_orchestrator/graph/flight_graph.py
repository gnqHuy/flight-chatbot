"""
app/ai_orchestrator/graph/flight_graph.py — graph LangGraph của chatbot.

extract_intent → 2 nhánh CHẠY SONG SONG (14/12/2026) → final_response:
  - nhánh vé: search_flights → filter_sort_flights → analyze_flights, tuần tự theo hàng đợi tasks (filter / analyze
    cần kết quả tìm vé của lượt; filter có thể chèn lại task tìm vé lên đầu);
  - nhánh tri thức: policy_retrieval và promo_retrieval — mỗi node 1 nhánh, chạy cùng lúc với nhánh vé.
Trước đó mọi task chạy lần lượt: câu "tìm vé HN–SG mai, hành lý ký gửi VJ thế nào" chờ Duffel xong mới truy xuất
chính sách. final_response đặt defer=True: chỉ chạy 1 lần khi MỌI nhánh đã xong (nhánh nào xong trước thì chờ).
Ghi state an toàn khi song song: tasks dùng reducer merge_tasks (node trả helpers.task_done), node_results cộng dồn rồi
final_response sắp lại thứ tự cố định + dựng phần chuyến khách hỏi (graph/turn_join.py).
"""
from langgraph.graph import END, START, StateGraph

from app.ai_orchestrator.graph.nodes.analyze_flights_node import analyze_flights_node
from app.ai_orchestrator.graph.nodes.extract_intent_node import extract_intent_node
from app.ai_orchestrator.graph.nodes.filter_sort_flights_node import filter_sort_flights_node
from app.ai_orchestrator.graph.nodes.final_response_node import final_response_node
from app.ai_orchestrator.graph.nodes.policy_retrieval_node import policy_retrieval_node
from app.ai_orchestrator.graph.nodes.pomo_retrieval_node import promo_retrieval_node
from app.ai_orchestrator.graph.nodes.search_flight_node import search_flights_node
from app.ai_orchestrator.graph.state import ChatState
from app.core.enums import ChatIntent
from app.utils.helpers import intent_of

FINAL = "final_response"
POLICY_NODE = "policy_retrieval"
PROMO_NODE = "promo_retrieval"
FLIGHT_ROUTES = {
    ChatIntent.SEARCH_FLIGHT: "search_flights",
    ChatIntent.FILTER_SORT_FLIGHTS: "filter_sort_flights",
    ChatIntent.ANALYZE_FLIGHTS: "analyze_flights",
}
KNOWLEDGE_ROUTES = {
    ChatIntent.POLICY_QUESTION: POLICY_NODE,
    ChatIntent.PROMO_SEARCH: PROMO_NODE,
}
NODES = {
    "extract_intent": extract_intent_node,
    "search_flights": search_flights_node,
    "filter_sort_flights": filter_sort_flights_node,
    "analyze_flights": analyze_flights_node,
    POLICY_NODE: policy_retrieval_node,
    PROMO_NODE: promo_retrieval_node,
}


def route_after_extract(state: ChatState) -> list[str]:
    """Mở các nhánh cần cho lượt: task vé đầu hàng đợi + mỗi loại task tri thức có mặt. Không có gì → final_response."""
    tasks = state.get("tasks") or []
    targets = []
    flight_node = _next_flight_node(tasks)
    if flight_node:
        targets.append(flight_node)
    for intent, node in KNOWLEDGE_ROUTES.items():
        if _has_intent(tasks, intent):
            targets.append(node)
    return targets or [FINAL]


def route_flight_tasks(state: ChatState) -> str:
    """Nhánh vé: task vé kế tiếp trong hàng đợi (bỏ qua task của nhánh tri thức); hết → final_response."""
    return _next_flight_node(state.get("tasks") or []) or FINAL


def route_policy(state: ChatState) -> str:
    """Nhánh chính sách: còn câu hỏi chính sách (khách hỏi 2 ý chính sách tách riêng) → chạy tiếp, hết → final_response."""
    return POLICY_NODE if _has_intent(state.get("tasks") or [], ChatIntent.POLICY_QUESTION) else FINAL


def route_promo(state: ChatState) -> str:
    """Nhánh khuyến mãi: còn task khuyến mãi → chạy tiếp, hết → final_response."""
    return PROMO_NODE if _has_intent(state.get("tasks") or [], ChatIntent.PROMO_SEARCH) else FINAL


def build_flight_graph(checkpointer):
    """Dựng và biên dịch graph LangGraph của chatbot với checkpointer."""
    graph = StateGraph(ChatState)
    for name, fn in NODES.items():
        graph.add_node(name, fn)
    graph.add_node(FINAL, final_response_node, defer=True)    # chờ mọi nhánh xong mới chạy (1 lần)

    flight_targets = [*FLIGHT_ROUTES.values(), FINAL]
    graph.add_edge(START, "extract_intent")
    graph.add_conditional_edges("extract_intent", route_after_extract,
                                [*FLIGHT_ROUTES.values(), *KNOWLEDGE_ROUTES.values(), FINAL])
    for node in FLIGHT_ROUTES.values():
        graph.add_conditional_edges(node, route_flight_tasks, flight_targets)
    graph.add_conditional_edges(POLICY_NODE, route_policy, [POLICY_NODE, FINAL])
    graph.add_conditional_edges(PROMO_NODE, route_promo, [PROMO_NODE, FINAL])
    graph.add_edge(FINAL, END)
    return graph.compile(checkpointer=checkpointer)


def _next_flight_node(tasks: list) -> str | None:
    """Node của task vé ĐẦU TIÊN trong hàng đợi (thứ tự extract: tìm trước, lọc sau)."""
    for task in tasks:
        node = FLIGHT_ROUTES.get(_safe_intent(task))
        if node:
            return node
    return None


def _has_intent(tasks: list, intent: ChatIntent) -> bool:
    return any(_safe_intent(task) == intent for task in tasks)


def _safe_intent(task) -> ChatIntent | None:
    """Intent lạ (model sinh ngoài enum) → None: không mở nhánh nào cho task đó (trước đây: về final_response)."""
    try:
        return intent_of(task)
    except (KeyError, ValueError):
        return None
