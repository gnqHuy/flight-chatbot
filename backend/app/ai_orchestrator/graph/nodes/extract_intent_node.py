"""
app/ai_orchestrator/graph/nodes/extract_intent_node.py
"""
import logging

from langchain_core.prompts import ChatPromptTemplate

from app.ai_orchestrator.graph.prompts.extract_prompt import EXTRACT_SYSTEM_PROMPT
from app.ai_orchestrator.graph.state import ActionTargetsState, ChatState, SearchFiltersState
from app.core.constants import MAX_HISTORY_TURNS, ContextTag, now_str
from app.core.enums import ChatIntent
from app.core.llm_setup import llm
from app.schemas.chat_state import ExtractionOutput
from app.utils.helpers import CLEAR, intent_of

logger = logging.getLogger(__name__)

SEARCH_FILTER_KEYS = frozenset(SearchFiltersState.__annotations__)
ACTION_TARGET_KEYS = frozenset(ActionTargetsState.__annotations__)
CORE_FIELDS = frozenset({"origin", "destination", "departure_date", "return_date", "round_trip",
                         "adults", "children", "infants", "travel_class"})

_prompt = ChatPromptTemplate.from_messages([
    ("system", EXTRACT_SYSTEM_PROMPT + "\n<chat_history>\n{chat_history}\n</chat_history>\n"
               "<current_filters>\n{current_filters}\n</current_filters>"),
    ("human", "{query}"),
])
extraction_chain = _prompt | llm.with_structured_output(ExtractionOutput)


def _history_str(state: ChatState) -> str:
    msgs = (state.get("chat_history") or {}).get("messages", [])
    return "\n".join(msgs[-MAX_HISTORY_TURNS:]) or "Chưa có lịch sử."


async def extract_intent_node(state: ChatState) -> dict:
    if state.get("tasks"):
        return {}

    old_filters = state.get("search_filters") or {}
    try:
        result: ExtractionOutput = await extraction_chain.ainvoke({
            "query": state.get("user_message", ""),
            "current_time": now_str(),
            "chat_history": _history_str(state),
            "current_filters": old_filters or "Chưa có",
        })
    except Exception:  # noqa: BLE001
        logger.exception("Extract intent lỗi")
        return {"tasks": [], "error_msg": "extract_failed"}

    tasks, node_results = [], []
    new_filters: dict = {}
    new_targets: dict = {}
    resets: set[str] = set()

    for task in sorted(result.tasks or [], key=lambda t: intent_of(t) == ChatIntent.OUT_OF_SCOPE):
        if intent_of(task) == ChatIntent.OUT_OF_SCOPE:
            node_results.append(f"{ContextTag.OUT_OF_SCOPE}: '{task.query_context}' nằm ngoài phạm vi hỗ trợ. "
                                "Từ chối lịch sự và hướng khách về dịch vụ vé máy bay.")
            continue
        tasks.append(task)
        ent = task.entities.model_dump(exclude_none=True) if task.entities else {}
        resets.update(ent.pop("reset_params", []) or [])
        for k, v in ent.items():
            if k in SEARCH_FILTER_KEYS:
                new_filters[k] = v
            elif k in ACTION_TARGET_KEYS:
                new_targets[k] = [str(i).upper().replace(" ", "") for i in v if i] if isinstance(v, list) else v

    for field in resets & SEARCH_FILTER_KEYS:
        new_filters[field] = CLEAR

    core_changes = [f"{k}: {v}" for k, v in new_filters.items()
                    if k in CORE_FIELDS and v != old_filters.get(k)]
    filter_changes = [f"{k}: {'Đã huỷ' if v == CLEAR else v}" for k, v in new_filters.items()
                      if k not in CORE_FIELDS and v != old_filters.get(k)]
    if core_changes:
        node_results.append(f"{ContextTag.USER_UPDATE}: Đổi thông số cốt lõi ({', '.join(core_changes)}).")
    elif filter_changes:
        node_results.append(f"{ContextTag.USER_UPDATE}: Đổi bộ lọc hiển thị ({', '.join(filter_changes)}).")

    out = {"tasks": tasks, "search_filters": new_filters, "action_targets": new_targets,
           "node_results": node_results}
    if core_changes:
        out["current_search_id"] = CLEAR
    logger.debug("intent=%s filters=%s targets=%s", [intent_of(t).value for t in tasks], new_filters, new_targets)
    return out
