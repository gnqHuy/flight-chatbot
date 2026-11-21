"""
app/ai_orchestrator/graph/nodes/final_response_node.py

Gom node_results → context → LLM soạn câu trả lời. Phần gọi LLM tách thành generate_reply() để trang thử
truy vấn của admin (playground) dùng lại ĐÚNG prompt + model mà chatbot dùng.

Generative UI (đợt A-1): node khác đã sinh thẻ / form (ui_actions) → thêm ghi chú [GIAO DIỆN ĐÃ HIỂN THỊ] vào
context để LLM không lặp lại bằng chữ (link nguồn, chi tiết khuyến mãi, danh sách sân bay). Gợi ý khuyến mãi
khớp chặng giờ do search_flights làm (promo_injector) — node này không gọi nữa.

Nguồn sự thật (graph/turn_facts.py): khối [TRẠNG THÁI HIỆN TẠI] = search_filters sau merge (ngày dd/mm/yyyy kèm
thứ, code tính), kết quả tìm vé mới nhất — các chuyến khớp bộ lọc (flight_search=found|not_found|none) và form
đang chờ khách → LLM mô tả hành trình theo khối này, không suy từ lịch sử chat, không tự tính ngày.

Gỡ lỗi: DEBUG_FINAL_PROMPT=1 (.env) → log INFO đủ input gửi LLM mỗi lượt (context, known_info, history, câu hỏi —
không cắt), vì chat_turn_logs không lưu known_info / history.
"""
import logging

from langchain_core.messages import AIMessage
from langchain_core.prompts import ChatPromptTemplate

from app.ai_orchestrator.graph import turn_facts
from app.ai_orchestrator.graph.prompts.final_prompt import FINAL_NODE_SYSTEM_PROMPT
from app.ai_orchestrator.graph.state import ChatState
from app.ai_orchestrator.rag.sources import split_sources_line, sources_for_reply
from app.core import config
from app.core.constants import MAX_HISTORY_TURNS, ContextTag, now_str
from app.core.enums import ComponentType
from app.core.llm_setup import llm
from app.schemas.ui_actions import new_sources
from app.services.tracing import step_timer

logger = logging.getLogger(__name__)
_prompt = ChatPromptTemplate.from_messages([("system", FINAL_NODE_SYSTEM_PROMPT), ("human", "{question}")])
_chain = _prompt | llm
GREETING_HINT = ("[HỆ THỐNG]: Khách đang chào hỏi hoặc hỏi ngoài lề. Giao tiếp lịch sự, tự nhiên và hướng họ "
                 "về dịch vụ vé máy bay nếu phù hợp.")
NO_HISTORY = "Chưa có lịch sử."
# mỗi câu trả lời cũ của bot trong lịch sử đưa vào prompt chỉ giữ chừng này ký tự: câu trả lời cũ dài (liệt kê chuyến,
# hành lý từng chuyến) khiến LLM chép lại thông tin đã cũ / của chuyến khác sang lượt mới. Câu của khách giữ nguyên.
HISTORY_BOT_MAX_CHARS = 300
BOT_PREFIX = "\nBot: "           # chat_history.messages: "User: …\nBot: …" (ghi ở cuối final_response_node)
NO_FACTS = "Chưa có."           # playground gọi generate_reply không có trạng thái hội thoại
UI_NOTES = {
    ComponentType.SHOW_SOURCES.value:
        "Các trang nguồn ĐÃ hiển thị thành thẻ dưới câu trả lời → KHÔNG chèn link / URL vào câu trả lời.",
    ComponentType.REQUIRE_LOCATION.value:
        "Ô chọn sân bay ĐÃ hiển thị ngay dưới câu trả lời → hỏi ngắn gọn 1 câu, KHÔNG liệt kê danh sách sân bay.",
    ComponentType.REQUIRE_AGE_CONFIRMATION.value:
        "Ô nhập tuổi từng trẻ ĐÃ hiển thị → mời khách chọn tuổi trên đó, giải thích ngắn vì sao cần tuổi.",
    ComponentType.REQUIRE_DATE.value:
        "Lịch chọn ngày ĐÃ hiển thị → chỉ mời khách chọn ngày trên lịch (1 câu), KHÔNG tự đề xuất / tính ngày.",
    ComponentType.REQUIRE_FLIGHT_SELECTION.value:
        "Ô tick chọn chuyến ĐÃ hiển thị → 1 câu mời khách tick chọn chuyến muốn so sánh, KHÔNG tự so sánh.",
}
PROMO_IN_MESSAGE_NOTE = ("Các khuyến mãi ĐÃ hiển thị thành thẻ (tên, mã, mức giảm, hạn) → chỉ tóm tắt 1–2 câu, "
                         "KHÔNG liệt kê lại chi tiết từng khuyến mãi.")


async def generate_reply(context: str, question: str, history: list[str] | None = None,
                         known_info: str | None = None, lang: str = "vi") -> AIMessage:
    """Gọi LLM trả lời câu hỏi dựa trên context. known_info = khối trạng thái (turn_facts.facts_text).
    Trả nguyên AIMessage (có usage_metadata → số token)."""
    return await _chain.ainvoke({
        "context": context,
        "history": history_text(history),
        "known_info": known_info or NO_FACTS,
        "question": question,
        "lang": lang,
        "current_time": now_str(),
    })


def history_text(history: list[str] | None) -> str:
    """Đúng chuỗi lịch sử đưa vào prompt: MAX_HISTORY_TURNS lượt gần nhất, câu "Bot:" cắt còn HISTORY_BOT_MAX_CHARS."""
    recent = (history or [])[-MAX_HISTORY_TURNS:]
    return "\n".join(_shorten_bot_reply(entry) for entry in recent) or NO_HISTORY


def _shorten_bot_reply(entry: str) -> str:
    user_part, separator, bot_reply = entry.partition(BOT_PREFIX)
    if not separator or len(bot_reply) <= HISTORY_BOT_MAX_CHARS:
        return entry
    return f"{user_part}{separator}{bot_reply[:HISTORY_BOT_MAX_CHARS]}…"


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
    policy_sources = state.get("policy_sources") or []
    sources_note = UI_NOTES[ComponentType.SHOW_SOURCES.value]
    if policy_sources and sources_note not in notes:   # thẻ nguồn dựng SAU khi LLM trả lời (theo dòng NGUỒN)
        notes.append(sources_note)
    if notes:
        results.append(f"{ContextTag.UI_SHOWN}:\n" + "\n".join(f"- {note}" for note in notes))
    context = "\n\n".join(results)

    history = (state.get("chat_history") or {}).get("messages", [])
    facts = turn_facts.facts_text(state)
    question = state.get("user_message", "")
    if config.DEBUG_FINAL_PROMPT:                   # đọc qua module: test bật / tắt bằng monkeypatch
        _log_prompt_input(context, facts, history, question)

    with step_timer.timed("generate"):
        msg = await generate_reply(context, question, history, facts, state.get("language") or "vi")
    # dòng NGUỒN chỉ để chọn thẻ nguồn: bỏ khỏi câu trả lời (khách không thấy, không vào lịch sử)
    sources_line = split_sources_line(msg.content)
    reply = sources_line.reply
    logger.debug("final reply %d chars", len(reply))
    output = {"response_text": reply, "chat_history": {"messages": [f"User: {question}\nBot: {reply}"]}}
    if policy_sources:
        items = sources_for_reply(policy_sources, sources_line.codes)
        if items:
            output["ui_actions"] = [new_sources(items)]
        output["_trace"] = {"cited_sources": sources_line.codes, "sources_fallback": sources_line.codes is None}
    return output


def _log_prompt_input(context: str, known_info: str, history: list[str], question: str) -> None:
    """Đúng 3 phần (+ câu hỏi) generate_reply đưa vào prompt, không cắt — ghi TRƯỚC khi gọi LLM (lỗi LLM vẫn thấy)."""
    logger.info("[DEBUG_FINAL_PROMPT] input final_response:\n"
                "===== context =====\n%s\n===== known_info =====\n%s\n===== history =====\n%s\n"
                "===== question =====\n%s", context, known_info or NO_FACTS, history_text(history), question)
