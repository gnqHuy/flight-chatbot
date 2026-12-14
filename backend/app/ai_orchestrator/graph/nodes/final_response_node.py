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
  Chính sách ≥ 2 hãng (lượt chỉ có chính sách, khách không hỏi so sánh) → graph/policy_by_airline: mỗi hãng 1 lần gọi
  LLM SONG SONG (prompt compose.build_airline_prompt), code ghép câu dẫn + "### <Hãng>" + phần từng hãng.
Nguồn chính sách: LLM ghi mã đoạn "[VN-6]" cuối mỗi ý → rag/sources.link_citations đổi thành link "([Vietnam Airlines](url))"
ngay trong nội dung (cùng URL chỉ gắn lần đầu, ≤ 3 link / cụm, mã bịa bị xoá); trước đó graph/reply_cleanup bỏ đoạn kết
là câu hỏi / lời mời chung chung. KHÔNG còn dòng NGUỒN / thẻ SHOW_SOURCES; policy_sources
vẫn ghi vào trace (chat_turn_logs.node_spans).
compose_reply(state, prompt_version, model) dùng chung với scripts/evaluation/evaluate_final_response.py: "final-v1" (prompt 1 khối,
dòng NGUỒN) và "final-v0" (luôn gọi LLM) giữ để so sánh. generate_reply = phần gọi LLM, playground dùng lại.
Trace (span final_response): final_prompt_version, response_mode, modules, cited_sources, policy_sources; sinh theo
hãng thêm per_airline=true, llm_calls (token mọi lần gọi trace_collector tự cộng qua callback).

Gỡ lỗi: DEBUG_FINAL_PROMPT=1 (.env) → log INFO đủ input gửi LLM mỗi lượt (module, context, known_info, prewritten,
history, câu hỏi — không cắt), vì chat_turn_logs không lưu known_info / history.

Streaming (/messages/stream — graph/stream_format.py): trước khi gọi LLM, node phát sự kiện tuỳ chỉnh PLAN_EVENT mang
ReplyDraft (câu soạn sẵn, lời mời form, module, nguồn, cách chia hãng) để bộ định dạng chạy dần dựng được phần đầu câu
trả lời; mỗi lần gọi của sinh theo hãng gắn tag AIRLINE_RUN_TAG + mã hãng (token 2 hãng chạy song song xen kẽ nhau).
finish_reply / airline_body / finish_airline_reply là hậu xử lý DUY NHẤT — node và stream_format cùng gọi, nên nội dung
stream khớp đúng bản node lưu. Gọi ngoài graph (eval, playground, test gọi thẳng node) → không phát sự kiện.
"""
import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from langchain_core.callbacks.manager import adispatch_custom_event
from langchain_core.messages import AIMessage
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import RunnableLambda
from langchain_core.runnables.config import var_child_runnable_config

from app.ai_orchestrator.graph import policy_by_airline, reply_cleanup, response_templates, turn_facts, turn_join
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
from app.utils.helpers import replace_value

logger = logging.getLogger(__name__)


class PromptRunner:
    """Gọi LLM với system prompt ghép động (final-v2): inputs["system_template"] + câu hỏi ở lượt human."""

    def __init__(self, model: str) -> None:
        """Giữ tên model dùng để sinh câu trả lời."""
        self.model = model

    async def ainvoke(self, inputs: dict) -> AIMessage:
        """Gọi LLM với system prompt lắp ghép theo lượt."""
        prompt = ChatPromptTemplate.from_messages([("system", inputs["system_template"]), ("human", "{question}")])
        return await (prompt | chat_model(self.model)).ainvoke(inputs)


def _fixed_chain(version: str, model: str):
    """Chain prompt cố định của bản final cũ (v0 / v1) để so sánh."""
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
# streaming: tên sự kiện tuỳ chỉnh node phát trước khi gọi LLM; tag của từng lần gọi khi sinh theo hãng ("final_airline:VN")
PLAN_EVENT = "final_plan"
AIRLINE_RUN_TAG = "final_airline:"


@dataclass
class FinalReply:
    """Câu trả lời cuối của lượt kèm thông tin cho trace và eval."""
    text: str                           # câu khách thấy (link nguồn đã gắn, có câu soạn sẵn + lời mời form)
    mode: str                           # response_templates.MODE_TEMPLATE | MODE_LLM
    prompt_version: str
    cited_codes: list[str] | None = None  # v2: mã đoạn LLM dẫn (đã thành link); v0/v1: dòng NGUỒN (None = không có)
    llm_output: str | None = None       # nguyên văn LLM trả — eval / gỡ lỗi
    message: AIMessage | None = None    # có usage_metadata (token)
    prewritten: str = ""                # câu soạn sẵn + bảng so sánh code đặt ở đầu
    modules: list[str] = field(default_factory=list)    # v2: module prompt đã ghép
    per_airline: bool = False           # v2: chính sách sinh riêng từng hãng (graph/policy_by_airline)
    llm_calls: int = 0                  # số lần gọi LLM (TEMPLATE: 0; sinh theo hãng: số hãng có dữ liệu)


@dataclass
class ReplyDraft:
    """Mọi thứ ngoài chữ LLM cần để dựng câu trả lời final-v2 — có TRƯỚC khi gọi LLM (stream_format nhận qua PLAN_EVENT)."""
    prewritten: str                     # câu soạn sẵn + bảng so sánh (code đặt đầu câu trả lời)
    lead: list[str]                     # plan.lead — để bỏ đoạn LLM chép lại
    forms: list[str]                    # lời mời điền form — luôn cuối
    modules: list[str]                  # module prompt (drop_generic_closing cần)
    policy_sources: list[dict]          # mã đoạn → trang (link_citations)
    split: policy_by_airline.PolicySplit | None = None     # có = sinh theo hãng
    intro: str = ""                     # câu dẫn "Dạ, quy định … của từng hãng như sau:"
    airline_modules: dict[str, list[str]] = field(default_factory=dict)   # mã hãng → module của lần gọi hãng đó


PlanCallback = Callable[[ReplyDraft], Awaitable[None]]


async def final_response_node(state: ChatState) -> dict:
    """Node cuối (chạy sau khi MỌI nhánh xong — defer, graph/flight_graph.py): soạn câu trả lời, cập nhật lịch sử chat và
    ghi trace. node_results ghi lại bản đã gặp nhau (turn_join) → log final_context đủ như context LLM đọc."""
    node_results = turn_join.joined_node_results(state)
    state = {**state, "node_results": node_results}
    reply = await compose_reply(state, on_plan=_announce_plan)
    question = state.get("user_message", "")
    output = {"response_text": reply.text, "chat_history": {"messages": [f"User: {question}\nBot: {reply.text}"]},
              "node_results": replace_value(node_results)}
    trace = {"final_prompt_version": reply.prompt_version, "response_mode": reply.mode}
    if reply.modules:
        trace["modules"] = reply.modules
    if reply.per_airline:
        trace.update(per_airline=True, llm_calls=reply.llm_calls)
    policy_sources = state.get("policy_sources") or []
    if policy_sources and reply.mode == response_templates.MODE_LLM:
        trace.update(cited_sources=reply.cited_codes, policy_sources=policy_sources)
    output["_trace"] = trace
    logger.debug("final reply %d chars (%s)", len(reply.text), reply.mode)
    return output


async def compose_reply(state: dict, prompt_version: str = FINAL_PROMPT_VERSION, model: str | None = None,
                        on_plan: PlanCallback | None = None) -> FinalReply:
    """Câu trả lời của lượt theo phiên bản prompt ("final-v2" đang dùng; "final-v1" / "final-v0" để so sánh) và model
    (None = FINAL_MODEL). on_plan (chỉ final-v2, lượt gọi LLM): nhận ReplyDraft ngay trước khi gọi LLM (streaming)."""
    if prompt_version == FINAL_PROMPT_V0_VERSION:
        return await _compose_v0(state, model)
    plan = response_templates.plan_response(state)
    if plan.mode == response_templates.MODE_TEMPLATE:
        return FinalReply(plan.template_text(), plan.mode, prompt_version, prewritten=plan.prewritten)
    is_v1 = prompt_version == FINAL_PROMPT_V1_VERSION
    facts = turn_facts.facts_text(state, include_pending_ui=False)
    history = (state.get("chat_history") or {}).get("messages", [])
    question = state.get("user_message", "")
    split = None if is_v1 else policy_by_airline.split_by_airline(plan.llm_parts, question)
    if split:
        return await _compose_per_airline(state, plan, split, facts, history, prompt_version, model, on_plan)
    context = _llm_context(plan.llm_parts, state, with_sources_note=is_v1)
    system_template, modules = (None, []) if is_v1 else compose.build_final_prompt(plan)
    draft = ReplyDraft(plan.prewritten, plan.lead, plan.forms, modules, state.get("policy_sources") or [])
    if config.DEBUG_FINAL_PROMPT:                   # đọc qua module: test bật / tắt bằng monkeypatch
        _log_prompt_input(context, facts, history, question, plan.prewritten, FINAL_HISTORY_TURNS, modules)
    if on_plan and not is_v1:
        await on_plan(draft)
    with step_timer.timed("generate"):
        message = await generate_reply(context, question, history, facts, state.get("language") or "vi",
                                       prewritten=plan.prewritten, prompt_version=prompt_version,
                                       system_template=system_template, model=model)
    if is_v1:
        llm_text = split_sources_line(message.content)  # v1 viết dòng NGUỒN
        body = _llm_continuation(llm_text.reply, plan.lead)
        text, codes = join_reply(plan.prewritten, body, plan.forms), llm_text.codes
    else:
        text, codes = finish_reply(draft, message.content)
    return FinalReply(text, plan.mode, prompt_version, codes, message.content, message, plan.prewritten, modules,
                      llm_calls=1)


def finish_reply(draft: ReplyDraft, llm_output: str, final: bool = True) -> tuple[str, list[str]]:
    """Hậu xử lý final-v2 (1 lần gọi) → (câu khách thấy, mã đoạn đã dẫn). final=False (stream_format, chữ LLM mới có
    các đoạn ĐẦU): chưa bỏ đoạn kết chung chung, chưa thêm lời mời form — 2 việc chỉ làm được khi LLM viết xong."""
    llm_text = split_sources_line(llm_output)          # v2 lỡ viết dòng NGUỒN thì cũng bỏ
    body = _llm_continuation(llm_text.reply, draft.lead)
    if final:
        body = reply_cleanup.drop_generic_closing(body, draft.modules)     # câu hỏi / lời mời chung chung ở cuối
    linked = link_citations(body, draft.policy_sources)
    return join_reply(draft.prewritten, linked.text, draft.forms if final else []), linked.codes


def airline_body(draft: ReplyDraft, airline: policy_by_airline.AirlinePart, llm_output: str, final: bool = True) -> str:
    """Phần thân 1 hãng khi sinh theo hãng (chưa gắn link — link_citations chạy 1 lần trên bản ghép).
    final=False: chưa bỏ đoạn kết chung chung (LLM của hãng này chưa viết xong)."""
    lead = [*draft.lead, draft.intro, policy_by_airline.heading(airline)]
    body = _llm_continuation(split_sources_line(llm_output).reply, lead)
    body = policy_by_airline.drop_other_airline_sections(body, airline.code)
    if not final:
        return body
    return reply_cleanup.drop_generic_closing(body, draft.airline_modules.get(airline.code))


def finish_airline_reply(draft: ReplyDraft, llm_outputs: dict[str, str]) -> tuple[str, list[str]]:
    """Ghép câu trả lời sinh theo hãng: câu dẫn → "### <Hãng>" + phần từng hãng (thiếu dữ liệu → câu mẫu) → link nguồn."""
    bodies = {airline.code: airline_body(draft, airline, llm_outputs[airline.code])
              for airline in draft.split.with_data}
    linked = link_citations(policy_by_airline.assemble(draft.split, draft.intro, bodies), draft.policy_sources)
    return join_reply(draft.prewritten, linked.text, draft.forms), linked.codes


def join_reply(prewritten: str, body: str, forms: list[str]) -> str:
    """Ghép thường (không qua join_paragraphs — không sửa câu LLM): soạn sẵn → phần LLM → lời mời form."""
    paragraphs = [prewritten, body, *forms]
    return "\n\n".join(paragraph for paragraph in paragraphs if paragraph)


def llm_continuation(reply: str, lead: list[str]) -> str:
    """Tên công khai của _llm_continuation (stream_format gọi)."""
    return _llm_continuation(reply, lead)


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

async def _compose_per_airline(state: dict, plan, split: policy_by_airline.PolicySplit, facts: str,
                               history: list[str], prompt_version: str, model: str | None,
                               on_plan: PlanCallback | None = None) -> FinalReply:
    """Lượt chỉ có chính sách của ≥ 2 hãng: mỗi hãng có dữ liệu 1 lần gọi LLM (song song); code ghép câu dẫn +
    "### <Hãng>" + phần từng hãng (hãng không có dữ liệu → câu mẫu), rồi gắn link nguồn 1 lần trên bản ghép."""
    intro = policy_by_airline.intro_sentence(split.topic, has_lead=bool(plan.lead))
    airlines = split.with_data
    prompts = {airline.code: compose.build_airline_prompt(airline.parts, airline.name) for airline in airlines}
    draft = ReplyDraft(plan.prewritten, plan.lead, plan.forms, [], state.get("policy_sources") or [], split, intro,
                       {code: modules for code, (_, modules) in prompts.items()})
    if on_plan:
        await on_plan(draft)
    with step_timer.timed("generate"):
        messages = await asyncio.gather(*(_generate_airline_part(state, plan, airline, intro, facts, history,
                                                                 prompt_version, model, prompts[airline.code])
                                          for airline in airlines))
    text, codes = finish_airline_reply(draft, {airline.code: message.content
                                               for airline, message in zip(airlines, messages)})
    modules = {name for airline_modules in draft.airline_modules.values() for name in airline_modules}
    return FinalReply(text, plan.mode, prompt_version, codes, _joined_output(messages), _merged_message(messages),
                      plan.prewritten, [name for name in compose.MODULES if name in modules], per_airline=True,
                      llm_calls=len(messages))


async def _generate_airline_part(state: dict, plan, airline: policy_by_airline.AirlinePart, intro: str, facts: str,
                                 history: list[str], prompt_version: str, model: str | None,
                                 prompt: tuple[str, list[str]]) -> AIMessage:
    """Phần của 1 hãng: prompt base + POLICY (+ ASKED_FLIGHT nếu chuyến khách hỏi thuộc hãng) + AIRLINE_PART
    (prompt = compose.build_airline_prompt); câu dẫn + tiêu đề hãng đưa vào <cau_soan_san> để LLM viết tiếp (không mở
    đầu lại, không viết tiêu đề hãng). Lần gọi chạy trong 1 runnable gắn tag AIRLINE_RUN_TAG<mã hãng>: tag truyền xuống
    sự kiện token (astream_events) → stream_format biết token của hãng nào. Không đổi prompt / kết quả."""
    context = _llm_context(airline.parts, state, with_sources_note=False)
    system_template, modules = prompt
    prewritten = "\n\n".join([*plan.lead, intro, policy_by_airline.heading(airline)])
    question = state.get("user_message", "")
    if config.DEBUG_FINAL_PROMPT:
        _log_prompt_input(context, facts, history, question, prewritten, FINAL_HISTORY_TURNS,
                          [*modules, f"riêng {airline.code}"])

    async def call(_input) -> AIMessage:
        """Gọi LLM sinh câu trả lời với context của lượt."""
        return await generate_reply(context, question, history, facts, state.get("language") or "vi",
                                    prewritten=prewritten, prompt_version=prompt_version,
                                    system_template=system_template, model=model)
    tagged = RunnableLambda(call, name=f"final_airline_{airline.code}")
    return await tagged.ainvoke(None, config={"tags": [f"{AIRLINE_RUN_TAG}{airline.code}"]})


async def _announce_plan(draft: ReplyDraft) -> None:
    """Phát PLAN_EVENT cho stream_format. Ngoài graph (test gọi thẳng node — không có run cha) → bỏ qua: phát sự kiện
    tuỳ chỉnh khi không có run cha thì LangChain báo lỗi."""
    if var_child_runnable_config.get() is None:
        return
    await adispatch_custom_event(PLAN_EVENT, draft)


def _joined_output(messages: list) -> str:
    """llm_output khi sinh theo hãng: nguyên văn các lần gọi, nối bằng dòng trống (eval đếm từ / soát số)."""
    return "\n\n".join(str(message.content) for message in messages)


def _merged_message(messages: list) -> AIMessage:
    """1 AIMessage cộng dồn token của mọi lần gọi (eval / playground đọc usage_metadata như 1 lần gọi)."""
    totals = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    for message in messages:
        usage = getattr(message, "usage_metadata", None) or {}
        for key in totals:
            totals[key] += int(usage.get(key, 0))
    if not totals["total_tokens"]:
        totals["total_tokens"] = totals["input_tokens"] + totals["output_tokens"]
    return AIMessage(content=_joined_output(messages), usage_metadata=totals)


def _llm_context(parts: list[str], state: dict, with_sources_note: bool) -> str:
    """<du_lieu>: phần cần LLM + ghi chú các thẻ hiển thị nội dung (khuyến mãi; v1 còn thẻ nguồn)."""
    notes = ui_notes(state.get("ui_actions") or [], skip_types=FORM_NOTE_TYPES)
    if with_sources_note and state.get("policy_sources") and SOURCES_NOTE not in notes:
        notes.append(SOURCES_NOTE)
    return _with_notes(parts, notes)


def _with_notes(parts: list[str], notes: list[str]) -> str:
    """Nối các phần context, thêm mục những gì giao diện đã hiển thị."""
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
    """Bỏ ký hiệu Markdown trong chữ."""
    return MARKDOWN_NOISE.sub("", text)


def _shorten_bot_reply(entry: str) -> str:
    """Cắt phần trả lời của bot trong một lượt lịch sử."""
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
                      message.content, message, llm_calls=1)


def _log_prompt_input(context: str, known_info: str, history: list[str], question: str, prewritten: str,
                      turns: int, modules: list[str]) -> None:
    """Đúng các phần generate_reply đưa vào prompt, không cắt — ghi TRƯỚC khi gọi LLM (lỗi LLM vẫn thấy)."""
    logger.info("[DEBUG_FINAL_PROMPT] input final_response (module: %s):\n"
                "===== context =====\n%s\n===== known_info =====\n%s\n===== prewritten =====\n%s\n"
                "===== history =====\n%s\n===== question =====\n%s", ", ".join(modules) or "-", context,
                known_info or NO_FACTS, prewritten or NO_PREWRITTEN, history_text(history, turns), question)
