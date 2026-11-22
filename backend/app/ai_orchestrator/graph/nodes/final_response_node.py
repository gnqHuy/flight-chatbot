"""
app/ai_orchestrator/graph/nodes/final_response_node.py — soạn câu trả lời cuối lượt (final-v2).

Code quyết định chế độ (graph/response_templates.plan_response):
  - TEMPLATE: lượt chỉ có thao tác giao diện (tìm / lọc vé, form, lỗi, hãng không hỗ trợ…) → câu mẫu ghép bằng code,
    KHÔNG gọi LLM (log thời gian: "generate - (template)");
  - LLM: có chính sách / khuyến mãi / so sánh / ngoài phạm vi / chào hỏi → system prompt LẮP GHÉP
    (prompts/final/compose.build_final_prompt: base + module của đúng các loại dữ liệu lượt này) với <trang_thai>
    (turn_facts), <cau_soan_san> (câu mẫu phần giao diện + bảng so sánh chuyến — CODE đặt nguyên văn ở đầu câu trả
    lời, LLM chỉ viết phần tiếp theo; LLM lỡ viết lại đoạn nào thì bỏ đoạn đó), <du_lieu>, <lich_su>
    (FINAL_HISTORY_TURNS lượt, câu Bot cắt 300 ký tự). Model = FINAL_MODEL (.env).
  Lời mời điền form luôn do code thêm CUỐI câu trả lời.
Nguồn chính sách: LLM ghi mã đoạn "[VN-6]" cuối mỗi ý → rag/sources.link_citations đổi thành link "([Vietnam Airlines](url))"
ngay trong nội dung (cùng URL chỉ gắn lần đầu, mã bịa bị xoá). KHÔNG còn dòng NGUỒN / thẻ SHOW_SOURCES; policy_sources
vẫn ghi vào trace (chat_turn_logs.node_spans).
compose_reply(state, prompt_version, model) dùng chung với app/scripts/eval/eval_final.py: "final-v1" (prompt 1 khối,
dòng NGUỒN) và "final-v0" (luôn gọi LLM) giữ để so sánh. generate_reply = phần gọi LLM, playground dùng lại.
Trace (span final_response): final_prompt_version, response_mode, modules, cited_sources, policy_sources.

Gỡ lỗi: DEBUG_FINAL_PROMPT=1 (.env) → log INFO đủ input gửi LLM mỗi lượt (module, context, known_info, prewritten,
history, câu hỏi — không cắt), vì chat_turn_logs không lưu known_info / history.
"""
import logging
import re
from dataclasses import dataclass, field

from langchain_core.messages import AIMessage
from langchain_core.prompts import ChatPromptTemplate

from app.ai_orchestrator.graph import response_templates, turn_facts
from app.ai_orchestrator.graph.prompts.final import compose
from app.ai_orchestrator.graph.prompts.final_prompt import (FINAL_PROMPT_V0_VERSION, FINAL_PROMPT_V1_VERSION,
                                                            FINAL_PROMPT_VERSION, FINAL_PROMPTS)
from app.ai_orchestrator.graph.state import ChatState
from app.ai_orchestrator.rag.sources import link_citations, split_sources_line
from app.core import config
from app.core.constants import MAX_HISTORY_TURNS, ContextTag
from app.core.enums import ComponentType
from app.core.llm_setup import chat_model
from app.services.tracing import step_timer

logger = logging.getLogger(__name__)


class PromptRunner:
    """Gọi LLM với system prompt ghép động (final-v2): inputs["system_template"] + câu hỏi ở lượt human."""

    def __init__(self, model: str) -> None:
        self.model = model

    async def ainvoke(self, inputs: dict) -> AIMessage:
        prompt = ChatPromptTemplate.from_messages([("system", inputs["system_template"]), ("human", "{question}")])
        return await (prompt | chat_model(self.model)).ainvoke(inputs)


def _fixed_chain(version: str, model: str):
    prompt = ChatPromptTemplate.from_messages([("system", FINAL_PROMPTS[version]), ("human", "{question}")])
    return prompt | chat_model(model)


# test thay các chain bằng hàm giả (gọi qua tên module)
_chain = PromptRunner(config.FINAL_MODEL)                                  # final-v2 (đang dùng)
_chain_v1 = _fixed_chain(FINAL_PROMPT_V1_VERSION, config.FINAL_MODEL)      # chỉ eval so sánh dùng
_chain_v0 = _fixed_chain(FINAL_PROMPT_V0_VERSION, config.FINAL_MODEL)
GREETING_HINT = response_templates.GREETING_HINT
NO_HISTORY = "Chưa có lịch sử."
NO_PREWRITTEN = "Không có"
# 4 lượt gần nhất (spec mục 3) — đủ hiểu "chuyến đó" / đổi ý; v0 giữ MAX_HISTORY_TURNS như cũ
FINAL_HISTORY_TURNS = 4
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
# v1 / v2: lời mời điền form do code viết → LLM chỉ cần biết các thẻ hiển thị nội dung (khuyến mãi)
FORM_NOTE_TYPES = frozenset({ComponentType.REQUIRE_LOCATION.value, ComponentType.REQUIRE_AGE_CONFIRMATION.value,
                             ComponentType.REQUIRE_DATE.value, ComponentType.REQUIRE_FLIGHT_SELECTION.value})
PROMO_IN_MESSAGE_NOTE = ("Các khuyến mãi ĐÃ hiển thị thành thẻ (tên, mã, mức giảm, hạn) → chỉ tóm tắt 1–2 câu, "
                         "KHÔNG liệt kê lại chi tiết từng khuyến mãi.")
SOURCES_NOTE = UI_NOTES[ComponentType.SHOW_SOURCES.value]
MARKDOWN_NOISE = re.compile(r"[*_\s]+")      # so câu soạn sẵn với câu LLM viết, bỏ qua in đậm / khoảng trắng


@dataclass
class FinalReply:
    text: str                           # câu khách thấy (link nguồn đã gắn, có câu soạn sẵn + lời mời form)
    mode: str                           # response_templates.MODE_TEMPLATE | MODE_LLM
    prompt_version: str
    cited_codes: list[str] | None = None  # v2: mã đoạn LLM dẫn (đã thành link); v0/v1: dòng NGUỒN (None = không có)
    llm_output: str | None = None       # nguyên văn LLM trả — eval / gỡ lỗi
    message: AIMessage | None = None    # có usage_metadata (token)
    prewritten: str = ""                # câu soạn sẵn + bảng so sánh code đặt ở đầu
    modules: list[str] = field(default_factory=list)    # v2: module prompt đã ghép


async def final_response_node(state: ChatState) -> dict:
    reply = await compose_reply(state)
    question = state.get("user_message", "")
    output = {"response_text": reply.text, "chat_history": {"messages": [f"User: {question}\nBot: {reply.text}"]}}
    trace = {"final_prompt_version": reply.prompt_version, "response_mode": reply.mode}
    if reply.modules:
        trace["modules"] = reply.modules
    policy_sources = state.get("policy_sources") or []
    if policy_sources and reply.mode == response_templates.MODE_LLM:
        trace.update(cited_sources=reply.cited_codes, policy_sources=policy_sources)
    output["_trace"] = trace
    logger.debug("final reply %d chars (%s)", len(reply.text), reply.mode)
    return output


async def compose_reply(state: dict, prompt_version: str = FINAL_PROMPT_VERSION, model: str | None = None) -> FinalReply:
    """Câu trả lời của lượt theo phiên bản prompt ("final-v2" đang dùng; "final-v1" / "final-v0" để so sánh) và model
    (None = FINAL_MODEL)."""
    if prompt_version == FINAL_PROMPT_V0_VERSION:
        return await _compose_v0(state, model)
    plan = response_templates.plan_response(state)
    if plan.mode == response_templates.MODE_TEMPLATE:
        return FinalReply(plan.template_text(), plan.mode, prompt_version, prewritten=plan.prewritten)
    is_v1 = prompt_version == FINAL_PROMPT_V1_VERSION
    context = _llm_context(plan.llm_parts, state, with_sources_note=is_v1)
    facts = turn_facts.facts_text(state, include_pending_ui=False)
    history = (state.get("chat_history") or {}).get("messages", [])
    question = state.get("user_message", "")
    system_template, modules = (None, []) if is_v1 else compose.build_final_prompt(plan)
    if config.DEBUG_FINAL_PROMPT:                   # đọc qua module: test bật / tắt bằng monkeypatch
        _log_prompt_input(context, facts, history, question, plan.prewritten, FINAL_HISTORY_TURNS, modules)
    with step_timer.timed("generate"):
        message = await generate_reply(context, question, history, facts, state.get("language") or "vi",
                                       prewritten=plan.prewritten, prompt_version=prompt_version,
                                       system_template=system_template, model=model)
    llm_text = split_sources_line(message.content)  # v1 viết dòng NGUỒN; v2 lỡ viết thì cũng bỏ
    codes = llm_text.codes
    body = _llm_continuation(llm_text.reply, plan.lead)
    if not is_v1:
        linked = link_citations(body, state.get("policy_sources") or [])
        body, codes = linked.text, linked.codes
    # ghép thường (không qua join_paragraphs — không sửa câu LLM): soạn sẵn → phần LLM → lời mời form
    paragraphs = [plan.prewritten, body, *plan.forms]
    text = "\n\n".join(paragraph for paragraph in paragraphs if paragraph)
    return FinalReply(text, plan.mode, prompt_version, codes, message.content, message, plan.prewritten, modules)


async def generate_reply(context: str, question: str, history: list[str] | None = None,
                         known_info: str | None = None, lang: str = "vi", prewritten: str | None = None,
                         prompt_version: str = FINAL_PROMPT_VERSION, system_template: str | None = None,
                         model: str | None = None) -> AIMessage:
    """Gọi LLM trả lời câu hỏi dựa trên context. known_info = khối trạng thái (turn_facts.facts_text).
    v2 không truyền system_template (playground) → ghép module theo các thẻ trong context.
    Trả nguyên AIMessage (có usage_metadata → số token)."""
    is_v0 = prompt_version == FINAL_PROMPT_V0_VERSION
    inputs = {
        "context": context,
        "history": history_text(history, MAX_HISTORY_TURNS if is_v0 else FINAL_HISTORY_TURNS),
        "known_info": known_info or NO_FACTS,
        "prewritten": prewritten or NO_PREWRITTEN,
        "question": question,
        "lang": lang,
    }
    if prompt_version in FINAL_PROMPTS:
        chain = _fixed_chain(prompt_version, model) if model else (_chain_v0 if is_v0 else _chain_v1)
        return await chain.ainvoke(inputs)
    if system_template is None:
        system_template, _ = compose.build_final_prompt_for_parts([context])
    runner = PromptRunner(model) if model else _chain
    return await runner.ainvoke({**inputs, "system_template": system_template})


def history_text(history: list[str] | None, turns: int = FINAL_HISTORY_TURNS) -> str:
    """Đúng chuỗi lịch sử đưa vào prompt: `turns` lượt gần nhất, câu "Bot:" cắt còn HISTORY_BOT_MAX_CHARS."""
    recent = (history or [])[-turns:]
    return "\n".join(_shorten_bot_reply(entry) for entry in recent) or NO_HISTORY


def ui_notes(ui_actions: list[dict], skip_types: frozenset = frozenset()) -> list[str]:
    """Ghi chú cho LLM theo các thẻ / form đã có trong lượt (mỗi loại 1 lần, theo thứ tự xuất hiện)."""
    notes: list[str] = []
    for action in ui_actions:
        action_type = action.get("type")
        if action_type in skip_types:
            continue
        if action_type == ComponentType.SHOW_PROMO_CARD.value:
            # dải ưu đãi ở panel vé đã có câu riêng (câu mẫu / gợi ý); chỉ thẻ TRONG tin nhắn cần ghi chú này
            note = PROMO_IN_MESSAGE_NOTE if (action.get("payload") or {}).get("placement") == "message" else None
        else:
            note = UI_NOTES.get(action_type)
        if note and note not in notes:
            notes.append(note)
    return notes


# ── phụ ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _llm_context(parts: list[str], state: dict, with_sources_note: bool) -> str:
    """<du_lieu>: phần cần LLM + ghi chú các thẻ hiển thị nội dung (khuyến mãi; v1 còn thẻ nguồn)."""
    notes = ui_notes(state.get("ui_actions") or [], skip_types=FORM_NOTE_TYPES)
    if with_sources_note and state.get("policy_sources") and SOURCES_NOTE not in notes:
        notes.append(SOURCES_NOTE)
    return _with_notes(parts, notes)


def _with_notes(parts: list[str], notes: list[str]) -> str:
    if notes:
        parts = [*parts, f"{ContextTag.UI_SHOWN}:\n" + "\n".join(f"- {note}" for note in notes)]
    return "\n\n".join(parts)


def _llm_continuation(reply: str, lead: list[str]) -> str:
    """Phần LLM viết, đứng SAU phần soạn sẵn: bỏ đoạn LLM lỡ chép lại phần soạn sẵn (so bỏ in đậm / khoảng trắng),
    bỏ "Dạ," ở đầu (phần soạn sẵn đã mở đầu bằng "Dạ")."""
    if not lead:
        return reply
    # 1 mục soạn sẵn có thể gồm nhiều đoạn (bảng so sánh + "Giống nhau" + chuyến bị cắt) → so từng đoạn con
    lead_plain = {_plain(piece) for paragraph in lead for piece in paragraph.split("\n\n")}
    paragraphs = [paragraph for paragraph in reply.split("\n\n") if _plain(paragraph) not in lead_plain]
    text = "\n\n".join(paragraphs).strip()
    if text.startswith(response_templates.POLITE_PREFIX):
        rest = text[len(response_templates.POLITE_PREFIX):]
        text = rest[:1].upper() + rest[1:]
    return text


def _plain(text: str) -> str:
    return MARKDOWN_NOISE.sub("", text)


def _shorten_bot_reply(entry: str) -> str:
    user_part, separator, bot_reply = entry.partition(BOT_PREFIX)
    if not separator or len(bot_reply) <= HISTORY_BOT_MAX_CHARS:
        return entry
    return f"{user_part}{separator}{bot_reply[:HISTORY_BOT_MAX_CHARS]}…"


async def _compose_v0(state: dict, model: str | None) -> FinalReply:
    """Luồng final-v0 (trước spec): luôn gọi LLM với FINAL_PROMPT_V0, context = mọi node_results + mọi ghi chú thẻ."""
    results = [result for result in state.get("node_results") or [] if result]
    if state.get("error_msg"):
        results.insert(0, f"{ContextTag.SYS_ERROR}: Hệ thống gặp sự cố khi xử lý một phần yêu cầu. "
                          "Xin lỗi khách ngắn gọn, không nêu chi tiết kỹ thuật.")
    if not results and not state.get("ui_actions"):
        results.append(GREETING_HINT)
    notes = ui_notes(state.get("ui_actions") or [])
    if state.get("policy_sources") and SOURCES_NOTE not in notes:
        notes.append(SOURCES_NOTE)
    context = _with_notes(results, notes)
    history = (state.get("chat_history") or {}).get("messages", [])
    facts = turn_facts.facts_text(state)
    question = state.get("user_message", "")
    if config.DEBUG_FINAL_PROMPT:
        _log_prompt_input(context, facts, history, question, "", MAX_HISTORY_TURNS, [])
    with step_timer.timed("generate"):
        message = await generate_reply(context, question, history, facts, state.get("language") or "vi",
                                       prompt_version=FINAL_PROMPT_V0_VERSION, model=model)
    sources_line = split_sources_line(message.content)
    return FinalReply(sources_line.reply, response_templates.MODE_LLM, FINAL_PROMPT_V0_VERSION, sources_line.codes,
                      message.content, message)


def _log_prompt_input(context: str, known_info: str, history: list[str], question: str, prewritten: str,
                      turns: int, modules: list[str]) -> None:
    """Đúng các phần generate_reply đưa vào prompt, không cắt — ghi TRƯỚC khi gọi LLM (lỗi LLM vẫn thấy)."""
    logger.info("[DEBUG_FINAL_PROMPT] input final_response (module: %s):\n"
                "===== context =====\n%s\n===== known_info =====\n%s\n===== prewritten =====\n%s\n"
                "===== history =====\n%s\n===== question =====\n%s", ", ".join(modules) or "-", context,
                known_info or NO_FACTS, prewritten or NO_PREWRITTEN, history_text(history, turns), question)
