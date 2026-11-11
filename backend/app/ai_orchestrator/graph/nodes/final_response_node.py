"""
app/ai_orchestrator/graph/nodes/final_response_node.py
"""
import logging

from fastapi.concurrency import run_in_threadpool
from langchain_core.prompts import ChatPromptTemplate

from app.ai_orchestrator.graph.prompts.final_prompt import FINAL_NODE_SYSTEM_PROMPT
from app.ai_orchestrator.graph.state import ChatState
from app.core.constants import MAX_HISTORY_TURNS, ContextTag, now_str
from app.core.llm_setup import llm
from app.utils.promo_injector import check_and_inject_promos

logger = logging.getLogger(__name__)
_prompt = ChatPromptTemplate.from_messages([("system", FINAL_NODE_SYSTEM_PROMPT), ("human", "{question}")])
_chain = _prompt | llm
GREETING_HINT = ("[HỆ THỐNG]: Khách đang chào hỏi hoặc hỏi ngoài lề. Giao tiếp lịch sự, tự nhiên và hướng họ "
                 "về dịch vụ vé máy bay nếu phù hợp.")


async def final_response_node(state: ChatState) -> dict:
    results = [r for r in state.get("node_results") or [] if r]
    if state.get("error_msg"):
        results.insert(0, f"{ContextTag.SYS_ERROR}: Hệ thống gặp sự cố khi xử lý một phần yêu cầu. "
                          "Xin lỗi khách ngắn gọn, không nêu chi tiết kỹ thuật.")
    if not results and not state.get("ui_actions"):
        results.append(GREETING_HINT)
    context = "\n\n".join(results)

    if ContextTag.FLIGHT_FOUND in context:
        promo = await run_in_threadpool(check_and_inject_promos, state.get("current_search_id"),
                                         state.get("search_filters") or {})
        if promo:
            context += f"\n\n{promo}"

    history = (state.get("chat_history") or {}).get("messages", [])
    known = {k: v for k, v in (state.get("search_filters") or {}).items() if v}
    question = state.get("user_message", "")

    msg = await _chain.ainvoke({
        "context": context,
        "history": "\n".join(history[-MAX_HISTORY_TURNS:]) or "Chưa có lịch sử.",
        "known_info": known,
        "question": question,
        "lang": state.get("language") or "vi",
        "current_time": now_str(),
    })
    reply = msg.content
    logger.debug("final reply %d chars", len(reply))
    return {"response_text": reply, "chat_history": {"messages": [f"User: {question}\nBot: {reply}"]}}
