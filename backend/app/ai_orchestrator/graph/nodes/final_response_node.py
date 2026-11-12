"""
app/ai_orchestrator/graph/nodes/final_response_node.py

Gom node_results → context → LLM soạn câu trả lời. Phần gọi LLM tách thành generate_reply() để trang thử
truy vấn của admin (playground) dùng lại ĐÚNG prompt + model mà chatbot dùng.

Generative UI (đợt A-1): node khác đã sinh thẻ / form (ui_actions) → thêm ghi chú [GIAO DIỆN ĐÃ HIỂN THỊ] vào
context để LLM không lặp lại bằng chữ (link nguồn, chi tiết khuyến mãi, danh sách sân bay). Gợi ý khuyến mãi
khớp chặng giờ do search_flights làm (promo_injector) — node này không gọi nữa.
"""
import logging

from langchain_core.messages import AIMessage
from langchain_core.prompts import ChatPromptTemplate

from app.ai_orchestrator.graph.prompts.final_prompt import FINAL_NODE_SYSTEM_PROMPT
from app.ai_orchestrator.graph.state import ChatState
from app.core.constants import MAX_HISTORY_TURNS, ContextTag, now_str
from app.core.enums import ComponentType
from app.core.llm_setup import llm

logger = logging.getLogger(__name__)
_prompt = ChatPromptTemplate.from_messages([("system", FINAL_NODE_SYSTEM_PROMPT), ("human", "{question}")])
_chain = _prompt | llm
GREETING_HINT = ("[HỆ THỐNG]: Khách đang chào hỏi hoặc hỏi ngoài lề. Giao tiếp lịch sự, tự nhiên và hướng họ "
                 "về dịch vụ vé máy bay nếu phù hợp.")
NO_HISTORY = "Chưa có lịch sử."
UI_NOTES = {
    ComponentType.SHOW_SOURCES.value:
        "Các trang nguồn ĐÃ hiển thị thành thẻ dưới câu trả lời → KHÔNG chèn link / URL vào câu trả lời.",
    ComponentType.REQUIRE_LOCATION.value:
        "Ô chọn sân bay ĐÃ hiển thị ngay dưới câu trả lời → hỏi ngắn gọn 1 câu, KHÔNG liệt kê danh sách sân bay.",
    ComponentType.REQUIRE_AGE_CONFIRMATION.value:
        "Ô nhập tuổi từng trẻ ĐÃ hiển thị → mời khách chọn tuổi trên đó, giải thích ngắn vì sao cần tuổi.",
}
PROMO_IN_MESSAGE_NOTE = ("Các khuyến mãi ĐÃ hiển thị thành thẻ (tên, mã, mức giảm, hạn) → chỉ tóm tắt 1–2 câu, "
                         "KHÔNG liệt kê lại chi tiết từng khuyến mãi.")


async def generate_reply(context: str, question: str, history: list[str] | None = None,
                         known_info: dict | None = None, lang: str = "vi") -> AIMessage:
    """Gọi LLM trả lời câu hỏi dựa trên context. Trả nguyên AIMessage (có usage_metadata → số token)."""
    return await _chain.ainvoke({
        "context": context,
        "history": "\n".join((history or [])[-MAX_HISTORY_TURNS:]) or NO_HISTORY,
        "known_info": known_info or {},
        "question": question,
        "lang": lang,
        "current_time": now_str(),
    })


def ui_notes(ui_actions: list[dict]) -> list[str]:
    """Ghi chú cho LLM theo các thẻ / form đã có trong lượt (mỗi loại 1 lần, theo thứ tự xuất hiện)."""
    notes: list[str] = []
    for action in ui_actions:
        action_type = action.get("type")
        if action_type == ComponentType.SHOW_PROMO_CARD.value:
            # dải ưu đãi ở panel vé đã có dòng nhắc riêng từ promo_injector; chỉ thẻ TRONG tin nhắn cần ghi chú này
            note = PROMO_IN_MESSAGE_NOTE if (action.get("payload") or {}).get("placement") == "message" else None
        else:
            note = UI_NOTES.get(action_type)
        if note and note not in notes:
            notes.append(note)
    return notes


async def final_response_node(state: ChatState) -> dict:
    results = [r for r in state.get("node_results") or [] if r]
    if state.get("error_msg"):
        results.insert(0, f"{ContextTag.SYS_ERROR}: Hệ thống gặp sự cố khi xử lý một phần yêu cầu. "
                          "Xin lỗi khách ngắn gọn, không nêu chi tiết kỹ thuật.")
    if not results and not state.get("ui_actions"):
        results.append(GREETING_HINT)
    notes = ui_notes(state.get("ui_actions") or [])
    if notes:
        results.append(f"{ContextTag.UI_SHOWN}:\n" + "\n".join(f"- {note}" for note in notes))
    context = "\n\n".join(results)

    history = (state.get("chat_history") or {}).get("messages", [])
    known = {k: v for k, v in (state.get("search_filters") or {}).items() if v}
    question = state.get("user_message", "")

    msg = await generate_reply(context, question, history, known, state.get("language") or "vi")
    reply = msg.content
    logger.debug("final reply %d chars", len(reply))
    return {"response_text": reply, "chat_history": {"messages": [f"User: {question}\nBot: {reply}"]}}
