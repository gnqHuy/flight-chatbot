"""
app/ai_orchestrator/graph/nodes/extract_intent_node.py — node đầu mỗi lượt chat: LLM tách câu khách thành `tasks`
(+ entities), code chuẩn hoá rồi ghi vào search_filters / action_targets.

Đọc state: user_message, chat_history, search_filters. Ghi: tasks, search_filters, action_targets, node_results,
current_search_id (CLEAR khi đổi thông số cốt lõi). Gọi LLM (extraction_chain), không đụng DB.

Code tự sửa đầu ra của model (không phụ thuộc hoàn toàn vào prompt):
  - ngày: '+N' / dd/mm[/yyyy] / ISO → YYYY-MM-DD; ngày sai / đã qua, hoặc ngày về trước ngày đi → xoá trường
    (search_flights hiện form REQUIRE_DATE hỏi lại);
  - reset_params chỉ nhận trường của search_filters; trường vừa reset vừa có giá trị mới → ghi đè bằng giá trị mới;
  - need_age_confirmation chỉ nhận True (tắt cờ do code: khi có số trẻ em / em bé, hoặc khi gửi form tuổi);
  - task PROMO_SEARCH: origin / destination không ghi vào search_filters (hỏi khuyến mãi không đổi chặng tìm vé).
"""
import json
import logging

from langchain_core.prompts import ChatPromptTemplate

from app.ai_orchestrator.graph.prompts.extract_prompt import EXTRACT_SYSTEM_PROMPT
from app.ai_orchestrator.graph.state import ActionTargetsState, ChatState, SearchFiltersState
from app.core.constants import ContextTag, now
from app.core.enums import ChatIntent
from app.core.llm_setup import llm
from app.schemas.chat_state import ExtractionOutput
from app.utils.helpers import CLEAR, REPLACE, intent_of, normalize_date, replace_value

logger = logging.getLogger(__name__)

SEARCH_FILTER_KEYS = frozenset(SearchFiltersState.__annotations__)
ACTION_TARGET_KEYS = frozenset(ActionTargetsState.__annotations__)
CORE_FIELDS = frozenset({"origin", "destination", "departure_date", "return_date", "round_trip",
                         "adults", "children", "infants", "travel_class"})
DATE_FIELDS = ("departure_date", "return_date")
# model không được tắt cờ hỏi tuổi qua reset_params — xem need_age_confirmation ở docstring đầu file
NOT_RESETTABLE = frozenset({"need_age_confirmation"})
PROMO_IGNORED_FIELDS = ("origin", "destination")
EXTRACT_HISTORY_TURNS = 4      # đủ để hiểu đổi ý / "chuyến đó", ít token hơn MAX_HISTORY_TURNS của final_response
BOT_REPLY_MAX_CHARS = 200      # câu trả lời bot hay dài (danh sách vé, chính sách) — tách ý chỉ cần phần đầu
BOT_PREFIX = "\nBot: "         # final_response lưu mỗi lượt dạng "User: …\nBot: …"
VI_WEEKDAYS = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")

_prompt = ChatPromptTemplate.from_messages([
    ("system", EXTRACT_SYSTEM_PROMPT + "\n<chat_history>\n{chat_history}\n</chat_history>\n"
               "<current_filters>\n{current_filters}\n</current_filters>"),
    ("human", "{query}"),
])
extraction_chain = _prompt | llm.with_structured_output(ExtractionOutput)


async def extract_intent_node(state: ChatState) -> dict:
    if state.get("tasks"):
        return {}

    old_filters = state.get("search_filters") or {}
    try:
        result: ExtractionOutput = await extraction_chain.ainvoke({
            "query": state.get("user_message", ""),
            "current_time": _current_time(),
            "chat_history": _history_str(state),
            "current_filters": json.dumps(old_filters, ensure_ascii=False, default=str) if old_filters else "{}",
        })
    except Exception:  # noqa: BLE001
        logger.exception("Extract intent lỗi")
        return {"tasks": [], "error_msg": "extract_failed"}

    tasks, node_results = [], []
    new_filters: dict = {}
    new_targets: dict = {}
    resets: set[str] = set()

    for task in sorted(result.tasks or [], key=_task_order):
        if intent_of(task) == ChatIntent.OUT_OF_SCOPE:
            node_results.append(f"{ContextTag.OUT_OF_SCOPE}: '{task.query_context}' nằm ngoài phạm vi hỗ trợ. "
                                "Từ chối lịch sự và hướng khách về dịch vụ vé máy bay.")
            continue
        tasks.append(task)
        ent = task.entities.model_dump(exclude_none=True) if task.entities else {}
        resets.update(ent.pop("reset_params", []) or [])
        if intent_of(task) == ChatIntent.PROMO_SEARCH:
            for field in PROMO_IGNORED_FIELDS:
                ent.pop(field, None)
        for k, v in ent.items():
            if k in SEARCH_FILTER_KEYS:
                new_filters[k] = v
            elif k in ACTION_TARGET_KEYS:
                new_targets[k] = [str(i).upper().replace(" ", "") for i in v if i] if isinstance(v, list) else v

    if new_filters.get("need_age_confirmation") is not True:
        new_filters.pop("need_age_confirmation", None)
    resets = (resets & SEARCH_FILTER_KEYS) - NOT_RESETTABLE
    for field in resets - new_filters.keys():
        new_filters[field] = CLEAR
    _normalize_dates(new_filters, old_filters)
    # reset + giá trị mới ("bỏ lọc Vietjet, chỉ bay VN") → ghi đè: merge_dicts không cộng dồn danh sách hãng cũ
    for field in resets:
        if new_filters[field] != CLEAR:
            new_filters[field] = replace_value(new_filters[field])
    # Khách đã nói rõ số trẻ em / em bé → bỏ cờ hỏi lại tuổi (merge_dicts bỏ qua None nên cờ True sẽ dính mãi)
    if ("children" in new_filters or "infants" in new_filters) and new_filters.get("need_age_confirmation") is not True:
        new_filters["need_age_confirmation"] = CLEAR

    core_changes = _changes(new_filters, old_filters, core=True)
    filter_changes = _changes(new_filters, old_filters, core=False)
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


def _current_time() -> str:
    """'2026-11-19 (Thứ Năm) 09:30' — thứ tiếng Việt để model tính "thứ 6 tuần sau" khớp lịch khách nói."""
    current = now()
    return f"{current:%Y-%m-%d} ({VI_WEEKDAYS[current.weekday()]}) {current:%H:%M}"


def _history_str(state: ChatState) -> str:
    msgs = (state.get("chat_history") or {}).get("messages", [])
    return "\n".join(_shorten_bot_reply(turn) for turn in msgs[-EXTRACT_HISTORY_TURNS:]) or "Chưa có lịch sử."


def _shorten_bot_reply(turn: str) -> str:
    user_part, separator, bot_part = turn.partition(BOT_PREFIX)
    if not separator or len(bot_part) <= BOT_REPLY_MAX_CHARS:
        return turn
    return f"{user_part}{separator}{bot_part[:BOT_REPLY_MAX_CHARS]}…"


def _task_order(task) -> tuple[bool, bool]:
    """Sắp xếp ổn định: OUT_OF_SCOPE cuối; FILTER_SORT sau SEARCH — lọc / sắp xếp phải áp lên kết quả tìm MỚI của
    cùng lượt (đi trước thì current_search_id đã bị xoá → filter đổi hướng tìm lại, mất bộ lọc)."""
    intent = intent_of(task)
    return intent == ChatIntent.OUT_OF_SCOPE, intent == ChatIntent.FILTER_SORT_FLIGHTS


def _normalize_dates(new_filters: dict, old_filters: dict) -> None:
    """Ngày model trả → YYYY-MM-DD; sai / đã qua → CLEAR. Ngày về (mới hoặc đang có) trước ngày đi → CLEAR ngày về."""
    today = now().date()
    for field in DATE_FIELDS:
        if field in new_filters and new_filters[field] != CLEAR:
            new_filters[field] = normalize_date(new_filters[field], today) or CLEAR
    if not any(field in new_filters for field in DATE_FIELDS):
        return
    departure = new_filters.get("departure_date", old_filters.get("departure_date"))
    return_date = new_filters.get("return_date", old_filters.get("return_date"))
    if _has_date(departure) and _has_date(return_date) and return_date < departure:   # chuỗi ISO so được trực tiếp
        new_filters["return_date"] = CLEAR


def _has_date(value) -> bool:
    return bool(value) and value != CLEAR


def _changes(new_filters: dict, old_filters: dict, core: bool) -> list[str]:
    lines = []
    for key, value in new_filters.items():
        plain = value[REPLACE] if isinstance(value, dict) and REPLACE in value else value
        if (key in CORE_FIELDS) != core or plain == old_filters.get(key):
            continue
        shown = "Đã huỷ" if plain == CLEAR and not core else plain
        lines.append(f"{key}: {shown}")
    return lines
