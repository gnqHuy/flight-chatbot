"""
app/ai_orchestrator/graph/flight_graph.py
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
ROUTES = {
    ChatIntent.SEARCH_FLIGHT: "search_flights",
    ChatIntent.FILTER_SORT_FLIGHTS: "filter_sort_flights",
    ChatIntent.ANALYZE_FLIGHTS: "analyze_flights",
    ChatIntent.POLICY_QUESTION: "policy_retrieval",
    ChatIntent.PROMO_SEARCH: "promo_retrieval",
}
NODES = {
    "extract_intent": extract_intent_node,
    "search_flights": search_flights_node,
    "filter_sort_flights": filter_sort_flights_node,
    "analyze_flights": analyze_flights_node,
    "policy_retrieval": policy_retrieval_node,
    "promo_retrieval": promo_retrieval_node,
    FINAL: final_response_node,
}


def route_tasks(state: ChatState) -> str:
    """Chọn node tiếp theo theo intent của tác vụ đầu hàng đợi; hết tác vụ → final_response."""
    tasks = state.get("tasks") or []
    if not tasks:
        return FINAL
    try:
        return ROUTES.get(intent_of(tasks[0]), FINAL)
    except (KeyError, ValueError):
        return FINAL


def build_flight_graph(checkpointer):
    """Dựng và biên dịch graph LangGraph của chatbot với checkpointer."""
    graph = StateGraph(ChatState)
    for name, fn in NODES.items():
        graph.add_node(name, fn)

    graph.add_edge(START, "extract_intent")
    targets = {n: n for n in (*ROUTES.values(), FINAL)}
    for source in ("extract_intent", *ROUTES.values()):
        graph.add_conditional_edges(source, route_tasks, targets)
    graph.add_edge(FINAL, END)
    return graph.compile(checkpointer=checkpointer)
