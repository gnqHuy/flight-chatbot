"""
app/ai_orchestrator/graph/nodes/extract_intent_node.py — node đầu mỗi lượt chat: LLM tách câu khách thành `tasks`
(+ entities), code chuẩn hoá rồi ghi vào search_filters / action_targets.

Đọc state: user_message, chat_history, search_filters. Ghi: tasks, search_filters, action_targets, node_results,
current_search_id (CLEAR khi đổi thông số cốt lõi), _trace (prompt_version, extract_provider_used, latency_ms →
span của node trong chat_turn_logs). Không đụng DB.

Model (EXTRACT_PROVIDER trong .env):
  - openai: [SystemMessage(EXTRACT_PROMPT_MINI), HumanMessage(USER_TEMPLATE)] → extraction_chain (CHAT_MODEL), dựng
    trực tiếp — không qua ChatPromptTemplate: prompt chứa dấu { } của JSON mẫu, template sẽ hiểu là biến.
  - llamacpp: Qwen finetune qua llama-server (llm/local_extract.py) với EXTRACT_PROMPT_FT + CÙNG phần user
    (build_user_text — y hệt lúc train) → sanitize → validate ExtractionOutput. Lỗi kết nối / timeout / HTTP != 200 /
    JSON hỏng / sai schema → lượt đó dùng đường openai (extract_provider_used = "openai-fallback").
  Parse lỗi (cả 2 đường) → log warning kèm TOÀN BỘ output thô của model (không cắt) để xem model sai ở đâu.

Code tự sửa đầu ra của model (không phụ thuộc hoàn toàn vào prompt):
  - ngày: '+N' / dd/mm[/yyyy] / ISO → YYYY-MM-DD; ngày sai / đã qua, hoặc ngày về trước ngày đi → xoá trường
    (search_flights hiện form REQUIRE_DATE hỏi lại);
  - CHỈ task search_flight / filter_sort_flights ghi vào search_filters. Entities của policy_question /
    promo_search (preferred_airlines, topic_keyword, origin…) chỉ dùng cho truy xuất của chính lượt đó (node đọc
    thẳng từ task) — hỏi "hành lý VJ" không được biến thành lọc vé chỉ VJ; analyze_flights chỉ ghi action_targets;
  - preferred_airlines / excluded_airlines mới → THAY danh sách cũ (kể cả không có reset_params; merge_dicts mặc
    định cộng dồn). Hãng vừa chọn "chỉ bay" mà đang nằm trong danh sách loại trừ cũ → gỡ khỏi danh sách loại trừ
    (ý mới nhất thắng; merge_dicts bỏ hãng loại trừ khỏi danh sách ưu tiên);
  - reset_params chỉ nhận trường của search_filters; trường vừa reset vừa có giá trị mới → ghi đè bằng giá trị mới;
  - prompt: round_trip / non_stop / need_age_confirmation chỉ ghi true. Model vẫn ghi false → round_trip=false
    = CLEAR round_trip + return_date, non_stop=false = CLEAR non_stop; need_age_confirmation=false bỏ qua (cờ tuổi
    tắt do code: khi có số trẻ em / em bé, hoặc khi gửi form tuổi);
  - compare_flights chỉ giữ số hiệu có trong tin nhắn hiện tại VÀ trong last_search (keep_valid_compare_flights) —
    model hay chép từ lịch sử / từ ví dụ "VN123" của EXTRACT_PROMPT_FT (không sửa prompt FT: phải khớp lúc train).
  - search_flight "không căn cứ" → đổi thành out_of_scope (unfounded_searches), 2 luật:
      A. không có tham số vé nào (chỉ topic_keyword / reset_params / rỗng), câu không có từ nào về vé (FLIGHT_WORDS +
         FLIGHT_HINT_WORDS) và — nếu có reset_params — không có từ nào kiểu "bỏ / xoá / đổi…" (RESET_WORDS);
      B. chỉ có ngày (DATE_FIELDS), không có điểm đi / đến ở task lẫn trạng thái tìm cũ, câu không có từ chắc chắn về
         vé (FLIGHT_WORDS);
      C. câu nói về dịch vụ du lịch khác (OTHER_TRAVEL_PHRASES: tour, lịch trình, khách sạn…) và không có từ chắc chắn
         về vé (FLIGHT_WORDS) — dù model đã điền điểm đến ("Đặt tour đi Thái Lan" → destination BKK).
    Vì sao (09/12/2026, chạy 95 câu ngoài phạm vi qua model local): extract-ft gán search_flight cho đoạn văn về chạy
    eval có "ngày 23/11", cho "Nhắc tôi ngày 20/12 đi khám răng" (→ form chọn điểm đi); khi đang có kết quả tìm vé,
    "ok" / "Cảm ơn nhé" / "asdfghjkl" thành search_flight + reset_params departure_date (→ bot xoá ngày, hiện form
    ngày). "Đặt vé giúp tôi", "bỏ lọc ngày đi" vẫn giữ. Đánh đổi: câu mở đầu chỉ "ngày 20/12" (chưa có chặng) → từ chối.
_trace ghi extract_output (task đầy đủ model trả) → chat_turn_logs.node_spans (export_chat_turns đọc).
"""
import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import date, datetime

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import ValidationError

from app.ai_orchestrator.graph import turn_facts
from app.ai_orchestrator.graph.prompts.extract_prompt import EXTRACT_PROMPT_MINI, PROMPT_VERSION, USER_TEMPLATE
from app.ai_orchestrator.graph.state import ActionTargetsState, ChatState, SearchFiltersState
from app.ai_orchestrator.llm import extract_health, local_extract
from app.core.constants import ContextTag, now
from app.core.enums import ChatIntent
from app.core.llm_setup import extract_llm
from app.services.airports import fold
from app.schemas.chat_state import ExtractionOutput
from app.services.tracing import step_timer
from app.utils.flight_view import flight_key, flight_keys_in
from app.utils.helpers import CLEAR, REPLACE, intent_of, normalize_date, replace_value

logger = logging.getLogger(__name__)

SEARCH_FILTER_KEYS = frozenset(SearchFiltersState.__annotations__)
ACTION_TARGET_KEYS = frozenset(ActionTargetsState.__annotations__)
CORE_FIELDS = frozenset(turn_facts.CORE_FIELDS)     # đổi 1 trường này → kết quả tìm cũ không còn đúng
# chỉ các intent này ghi search_filters — xem docstring đầu file
# Từ (đã bỏ dấu, so theo từ) cho thấy khách đang nói về vé / chuyến bay — luật unfounded_searches ở docstring đầu file.
# Danh sách rộng có chủ ý: bỏ sót 1 câu tìm vé thật tệ hơn để lọt 1 câu ngoài phạm vi.
FLIGHT_WORDS = frozenset({"ve", "bay", "chuyen", "khu", "chieu", "san", "hang",          # vé, bay, chuyến, khứ hồi…
                          "flight", "flights", "ticket", "tickets", "book", "booking", "fly"})
FLIGHT_HINT_WORDS = frozenset({"di", "den", "dat", "tim", "hoi", "nguoi", "khach"})      # đi, đến, đặt, tìm… (yếu hơn)
RESET_WORDS = frozenset({"bo", "xoa", "huy", "doi", "reset", "loc", "sang", "khac", "lai", "het", "ngay"})
# Cụm từ (đã bỏ dấu) về dịch vụ du lịch KHÁC vé máy bay — luật C. Có "vé / bay…" trong câu thì không xét luật này.
OTHER_TRAVEL_PHRASES = ("tour", "lich trinh", "khach san", "homestay", "resort", "dat phong", "thue xe", "visa")
# entity không phải tham số vé — chỉ có chúng thì coi như search_flight rỗng
NON_SEARCH_ENTITIES = frozenset({"topic_keyword", "reset_params"})
PLACE_FIELDS = ("origin", "destination")
FILTER_WRITING_INTENTS = frozenset({ChatIntent.SEARCH_FLIGHT, ChatIntent.FILTER_SORT_FLIGHTS})
AIRLINE_LIST_FIELDS = ("preferred_airlines", "excluded_airlines")      # giá trị mới thay hẳn danh sách cũ
DATE_FIELDS = ("departure_date", "return_date")
# model không được tắt cờ hỏi tuổi qua reset_params — xem need_age_confirmation ở docstring đầu file
NOT_RESETTABLE = frozenset({"need_age_confirmation"})
# model vẫn có lúc ghi false dù prompt cấm → hiểu đúng ý khách thay vì bỏ qua: một chiều = bỏ khứ hồi + ngày về,
# không cần bay thẳng = bỏ lọc bay thẳng (như reset_params)
FALSE_MEANS_RESET = {"round_trip": ("round_trip", "return_date"), "non_stop": ("non_stop",)}
TRUE_ONLY_FIELDS = frozenset({"need_age_confirmation"})      # false bỏ qua — cờ tuổi chỉ code tắt
EXTRACT_HISTORY_TURNS = 4      # đủ để hiểu đổi ý / "chuyến đó", ít token hơn MAX_HISTORY_TURNS của final_response
BOT_REPLY_MAX_CHARS = 200      # câu trả lời bot hay dài (danh sách vé, chính sách) — tách ý chỉ cần phần đầu
BOT_PREFIX = "\nBot: "         # final_response lưu mỗi lượt dạng "User: …\nBot: …"
VI_WEEKDAYS = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")

# function_calling KHÔNG strict: model được bỏ trường trống đúng quy tắc prompt (strict bắt điền mọi trường = null)
EXTRACTION_METHOD = "function_calling"
# include_raw: parse lỗi không ném exception mà trả parsing_error + tin nhắn gốc → log được output thô
extraction_chain = extract_llm.with_structured_output(ExtractionOutput, method=EXTRACTION_METHOD, include_raw=True)

# _trace.extract_provider_used
PROVIDER_LOCAL = local_extract.PROVIDER_LLAMACPP
PROVIDER_FALLBACK = "openai-fallback"
PROVIDER_OPENAI = "openai"
FT_PROMPT_VERSION = "extract-ft"        # _trace.prompt_version khi model local trả lời (EXTRACT_PROMPT_FT)


class ExtractParseError(ValueError):
    """CHAT_MODEL trả output không khớp schema ExtractionOutput (đã log output thô)."""


@dataclass
class Extraction:
    """Kết quả bước tách tác vụ kèm nguồn model, phiên bản prompt và thời gian."""
    output: ExtractionOutput
    provider: str               # PROVIDER_LOCAL | PROVIDER_FALLBACK | PROVIDER_OPENAI
    prompt_version: str
    latency_ms: int             # cả bước tách ý — fallback tính cả thời gian đã thử model local


async def extract_intent_node(state: ChatState) -> dict:
    """Node đầu lượt: tách câu hỏi thành tác vụ và hợp nhất tham số vào trạng thái tìm kiếm."""
    if state.get("tasks"):
        return {}

    old_filters = state.get("search_filters") or {}
    try:
        extraction = await run_extraction(state, format_current_time(now()))
    except ExtractParseError:
        return {"tasks": [], "error_msg": "extract_failed"}
    except Exception:  # noqa: BLE001
        logger.exception("Extract intent lỗi")
        return {"tasks": [], "error_msg": "extract_failed"}
    result = extraction.output
    unfounded = unfounded_searches(result.tasks or [], state.get("user_message", ""), old_filters)

    tasks, node_results = [], []
    for task in sorted(result.tasks or [], key=_task_order):
        if intent_of(task) == ChatIntent.OUT_OF_SCOPE:
            node_results.append(f"{ContextTag.OUT_OF_SCOPE}: '{task.query_context}' nằm ngoài phạm vi hỗ trợ. "
                                "Từ chối lịch sự và hướng khách về dịch vụ vé máy bay.")
        else:
            tasks.append(task)
    new_filters, new_targets = apply_extraction(result.tasks or [], old_filters, now().date())
    new_targets, dropped_flights = keep_valid_compare_flights(new_targets, state.get("user_message", ""),
                                                              state.get("last_search"))

    core_changes = _changes(new_filters, old_filters, core=True)
    filter_changes = _changes(new_filters, old_filters, core=False)
    if core_changes:
        node_results.append(f"{ContextTag.USER_UPDATE}: Đổi thông số cốt lõi ({', '.join(core_changes)}).")
    elif filter_changes:
        node_results.append(f"{ContextTag.USER_UPDATE}: Đổi bộ lọc hiển thị ({', '.join(filter_changes)}).")

    trace = {"prompt_version": extraction.prompt_version, "extract_provider_used": extraction.provider,
             "latency_ms": extraction.latency_ms,
             # đầu ra đầy đủ của model (cả task out_of_scope) → chat_turn_logs.node_spans → export_chat_turns
             "extract_output": [task.model_dump(mode="json", exclude_none=True) for task in result.tasks or []]}
    if dropped_flights:
        trace["dropped_compare_flights"] = dropped_flights
    if unfounded:
        trace["search_to_out_of_scope"] = unfounded
    out = {"tasks": tasks, "search_filters": new_filters, "action_targets": new_targets,
           "node_results": node_results, "_trace": trace}
    if core_changes:
        out["current_search_id"] = CLEAR
    logger.debug("intent=%s filters=%s targets=%s", [intent_of(t).value for t in tasks], new_filters, new_targets)
    return out


def unfounded_searches(tasks: list, user_message: str, current_filters: dict | None = None) -> list[str]:
    """Đổi TẠI CHỖ task search_flight không căn cứ (luật A / B ở docstring đầu file) thành out_of_scope.
    Trả query_context của các task đã đổi (ghi trace)."""
    plain = " ".join(re.findall(r"\w+", fold(user_message or "")))
    other_travel, plain = _strip_other_travel(plain)     # "khách sạn" bỏ dấu có "san" (như "sân bay") → bỏ cụm trước
    words = set(plain.split())
    if words & FLIGHT_WORDS:
        return []
    changed = []
    for task in tasks:
        if intent_of(task) != ChatIntent.SEARCH_FLIGHT:
            continue
        entities = task.entities.model_dump(exclude_none=True) if task.entities else {}
        if (other_travel or _no_search_params(entities, words)
                or _date_without_place(entities, current_filters or {})):
            task.intent = ChatIntent.OUT_OF_SCOPE
            changed.append(task.query_context)
            logger.info("search_flight không căn cứ → out_of_scope: %r (entities %s)", task.query_context[:120], entities)
    return changed


def _no_search_params(entities: dict, words: set[str]) -> bool:
    """Luật A: không tham số vé, câu không có từ gợi ý vé, reset_params mà câu không nói bỏ / đổi gì."""
    if any(key not in NON_SEARCH_ENTITIES for key in entities) or words & FLIGHT_HINT_WORDS:
        return False
    return not (entities.get("reset_params") and words & RESET_WORDS)


def _strip_other_travel(plain: str) -> tuple[bool, str]:
    """Luật C: (câu — đã bỏ dấu, từ cách nhau 1 khoảng trắng — có cụm OTHER_TRAVEL_PHRASES trọn từ không, câu đã bỏ
    các cụm đó)."""
    padded = f" {plain} "
    found = False
    for phrase in OTHER_TRAVEL_PHRASES:
        if f" {phrase} " in padded:
            found = True
            padded = padded.replace(f" {phrase} ", " ")
    return found, padded.strip()


def _date_without_place(entities: dict, current_filters: dict) -> bool:
    """Luật B: chỉ có ngày, chưa biết điểm đi / đến (cả trong trạng thái tìm cũ)."""
    params = {key for key in entities if key not in NON_SEARCH_ENTITIES}
    if not params or not params <= set(DATE_FIELDS):
        return False
    return not any(entities.get(field) or current_filters.get(field) for field in PLACE_FIELDS)


async def run_extraction(state: ChatState, current_time: str) -> Extraction:
    """Model local nếu bật (lỗi → fallback), không thì / sau đó CHAT_MODEL. Lỗi của đường OpenAI để node xử lý."""
    with step_timer.timed("extract"):
        return await _run_extraction(state, current_time)


async def _run_extraction(state: ChatState, current_time: str) -> Extraction:
    """Gọi model local, lỗi thì quay về OpenAI; trả kết quả kèm nguồn model đã dùng."""
    started = time.perf_counter()
    user_text = build_user_text(state, current_time)
    provider = PROVIDER_OPENAI
    if local_extract.is_enabled():
        try:
            output = await extract_with_local_model(user_text)
            return Extraction(output, PROVIDER_LOCAL, FT_PROMPT_VERSION, _ms_since(started))
        except local_extract.LocalServerDown as error:
            # server tắt: local_extract đã log 1 lần lúc chuyển trạng thái — không log mỗi lượt
            logger.debug("Extract local bỏ qua (%s) → OpenAI", error.reason)
            extract_health.record_fallback(error.reason)
            provider = PROVIDER_FALLBACK
        except local_extract.LocalExtractError as error:
            # in TOÀN BỘ output thô (không cắt): cần nguyên văn để xem model sai ở đâu / thêm mẫu train
            logger.warning("Extract local lỗi (%s) → OpenAI. Output: %r", error.reason, error.output)
            extract_health.record_fallback(error.reason)
            provider = PROVIDER_FALLBACK
    result = await extraction_chain.ainvoke(openai_messages(user_text))
    return Extraction(openai_output(result), provider, PROMPT_VERSION, _ms_since(started))


def openai_output(result: dict) -> ExtractionOutput:
    """Kết quả include_raw ({raw, parsed, parsing_error}) → ExtractionOutput; parse lỗi → log TOÀN BỘ output thô
    rồi ném ExtractParseError (node trả extract_failed như lỗi gọi API)."""
    parsed = result.get("parsed")
    error = result.get("parsing_error")
    if parsed is not None and error is None:
        return parsed
    raw_text = raw_message_text(result.get("raw"))
    logger.warning("Extract OpenAI parse lỗi (%s). Output: %s", error or "parsed=None", raw_text)
    raise ExtractParseError(str(error or "parsed=None"))


def raw_message_text(message) -> str:
    """Tin nhắn gốc của model: nội dung + tham số tool call (cả tool call JSON hỏng — invalid_tool_calls)."""
    if message is None:
        return "(không có tin nhắn gốc)"
    parts = {"content": getattr(message, "content", ""),
             "tool_calls": [call.get("args") for call in getattr(message, "tool_calls", None) or []],
             "invalid_tool_calls": [call.get("args") for call in getattr(message, "invalid_tool_calls", None) or []]}
    return json.dumps({key: value for key, value in parts.items() if value}, ensure_ascii=False)


async def extract_with_local_model(user_text: str) -> ExtractionOutput:
    """llama-server → sanitize → schema ExtractionOutput; sai schema cũng là LocalExtractError (→ fallback)."""
    raw = await local_extract.extract_local(user_text)
    try:
        return ExtractionOutput.model_validate(local_extract.sanitize(raw))
    except ValidationError as error:
        first = error.errors()[0]
        location = ".".join(str(part) for part in first["loc"])
        raise local_extract.LocalExtractError(f"sai schema: {location}: {first['msg']}",
                                              json.dumps(raw, ensure_ascii=False)) from error


def apply_extraction(tasks: list, old_filters: dict, today: date) -> tuple[dict, dict]:
    """Hàm thuần: task model trả → (search_filters cần ghi, action_targets) — mọi luật hậu xử lý ở docstring đầu file.
    Dùng chung với script chấm scripts/evaluation/evaluate_extract_intent.py (state_em)."""
    new_filters: dict = {}
    new_targets: dict = {}
    resets: set[str] = set()
    for task in sorted(tasks or [], key=_task_order):
        intent = intent_of(task)
        if intent == ChatIntent.OUT_OF_SCOPE:
            continue
        ent = task.entities.model_dump(exclude_none=True) if task.entities else {}
        task_resets = ent.pop("reset_params", []) or []
        writes_filters = intent in FILTER_WRITING_INTENTS
        if writes_filters:
            resets.update(task_resets)
        for k, v in ent.items():
            if k in ACTION_TARGET_KEYS:
                new_targets[k] = [str(i).upper().replace(" ", "") for i in v if i] if isinstance(v, list) else v
                continue
            if not writes_filters:          # policy / promo: entities chỉ dùng cho truy xuất của lượt này
                continue
            if v is False and k in FALSE_MEANS_RESET:
                resets.update(FALSE_MEANS_RESET[k])
                continue
            if k in TRUE_ONLY_FIELDS and v is not True:
                continue
            if k in SEARCH_FILTER_KEYS:
                new_filters[k] = v

    resets = (resets & SEARCH_FILTER_KEYS) - NOT_RESETTABLE
    for field in resets - new_filters.keys():
        new_filters[field] = CLEAR
    _normalize_dates(new_filters, old_filters, today)
    # reset + giá trị mới ("bỏ lọc Vietjet, chỉ bay VN") → ghi đè: merge_dicts không cộng dồn danh sách hãng cũ
    for field in resets:
        if new_filters[field] != CLEAR:
            new_filters[field] = replace_value(new_filters[field])
    _replace_airline_lists(new_filters, old_filters)
    # Khách đã nói rõ số trẻ em / em bé → bỏ cờ hỏi lại tuổi (merge_dicts bỏ qua None nên cờ True sẽ dính mãi)
    if ("children" in new_filters or "infants" in new_filters) and new_filters.get("need_age_confirmation") is not True:
        new_filters["need_age_confirmation"] = CLEAR
    return new_filters, new_targets


def keep_valid_compare_flights(targets: dict, user_message: str,
                               last_search: dict | None) -> tuple[dict, list[str]]:
    """compare_flights chỉ giữ số hiệu (1) CÓ trong tin nhắn hiện tại và (2) CÓ trong kết quả tìm gần nhất
    (last_search; chưa có kết quả nào → bỏ qua điều kiện 2) → (targets, số hiệu đã bỏ). Không còn → bỏ trường.
    So khớp đã chuẩn hoá (flight_view.flight_key): bỏ khoảng trắng / gạch, không phân biệt hoa thường, bỏ số 0 đầu.

    Vì sao (1): model chép số hiệu từ lịch sử chat (bot vừa nhắc "VJ0805 rẻ nhất") khi khách chỉ nói "so sánh giúp
    mình" → so 1 chuyến cũ thay vì hiện form chọn chuyến (lỗi thật 21/11/2026).
    Vì sao (2): model chép ví dụ "VN123" của EXTRACT_PROMPT_FT — số hiệu không có trong kết quả thì không so được.
    Mục không phải số hiệu (vd mã hãng "VN" model ghi nhầm vào compare_flights) cũng bỏ.
    /resume (khách tick chọn) ghi action_targets thẳng, không qua đây."""
    flights = targets.get("compare_flights")
    if not flights:
        return targets, []
    mentioned = flight_keys_in(user_message)
    known = _last_search_flight_keys(last_search)

    def is_valid(flight: str) -> bool:
        """Số hiệu có trong tin nhắn hiện tại và trong kết quả tìm vé không."""
        key = flight_key(flight)
        return key in mentioned and (known is None or key in known)

    kept = [flight for flight in flights if is_valid(flight)]
    dropped = [flight for flight in flights if flight not in kept]
    if not dropped:
        return targets, []
    logger.info("Bỏ compare_flights không có trong tin nhắn / kết quả tìm: %s", dropped)
    targets = {key: value for key, value in targets.items() if key != "compare_flights"}
    if kept:
        targets["compare_flights"] = kept
    return targets, dropped


def _last_search_flight_keys(last_search: dict | None) -> set[str] | None:
    """Số hiệu (đã chuẩn hoá, mọi chặng đi / về) trong last_search; chưa có kết quả tìm vé → None (không lọc)."""
    if not last_search or last_search.get("status") != turn_facts.SEARCH_FOUND:
        return None
    keys = set()
    for brief in last_search.get("flights") or []:
        for leg in brief.get("legs") or []:
            keys.add(flight_key(leg.get("flight_number")))
    return keys - {None}


def build_messages(state: ChatState, current_time: str) -> list:
    """Tin nhắn gửi model tách ý (đường openai) — USER_TEMPLATE giống hệt lúc train / test (xem extract_prompt.py)."""
    return openai_messages(build_user_text(state, current_time))


def openai_messages(user_text: str) -> list:
    """Tin nhắn system + user gửi OpenAI khi tách tác vụ."""
    return [SystemMessage(EXTRACT_PROMPT_MINI), HumanMessage(user_text)]


def build_user_text(state: ChatState, current_time: str, template: str = USER_TEMPLATE) -> str:
    """Phần user gửi model. Dùng chung với script chấm (evaluate_extract_intent.py) và dựng dữ liệu finetune (scripts/extract_model/04_build_base_dataset.py)
    → train / test / chạy thật cùng một cách dựng. template: USER_TEMPLATE của bản prompt cũ khi chấm so sánh."""
    return template.format(
        current_time=current_time,
        current_filters=filters_text(state.get("search_filters") or {}),
        chat_history=history_text(state),
        user_message=state.get("user_message", ""),
    )


def format_current_time(moment: datetime) -> str:
    """'2026-11-19 (Thứ Năm) 09:30' — thứ tiếng Việt để model tính "thứ 6 tuần sau" khớp lịch khách nói."""
    return f"{moment:%Y-%m-%d} ({VI_WEEKDAYS[moment.weekday()]}) {moment:%H:%M}"


def filters_text(filters: dict) -> str:
    """Trạng thái tìm kiếm hiện tại dạng JSON cho prompt."""
    return json.dumps(filters, ensure_ascii=False, default=str) if filters else "{}"


def history_text(state: ChatState) -> str:
    """Vài lượt chat gần nhất cho prompt, câu trả lời bot dài được cắt ngắn."""
    msgs = (state.get("chat_history") or {}).get("messages", [])
    return "\n".join(_shorten_bot_reply(turn) for turn in msgs[-EXTRACT_HISTORY_TURNS:]) or "Chưa có lịch sử."


def _shorten_bot_reply(turn: str) -> str:
    """Cắt phần trả lời của bot trong một lượt lịch sử."""
    user_part, separator, bot_part = turn.partition(BOT_PREFIX)
    if not separator or len(bot_part) <= BOT_REPLY_MAX_CHARS:
        return turn
    return f"{user_part}{separator}{bot_part[:BOT_REPLY_MAX_CHARS]}…"


def _replace_airline_lists(new_filters: dict, old_filters: dict) -> None:
    """Danh sách hãng mới thay danh sách cũ (merge_dicts mặc định cộng dồn). "Chỉ bay VJ" khi VJ đang bị loại
    trừ → gỡ VJ khỏi danh sách loại trừ cũ, không thì merge_dicts loại VJ khỏi danh sách ưu tiên."""
    for field in AIRLINE_LIST_FIELDS:
        if isinstance(new_filters.get(field), list):
            new_filters[field] = replace_value(new_filters[field])
    preferred = _plain_value(new_filters.get("preferred_airlines"))
    old_excluded = old_filters.get("excluded_airlines") or []
    if not isinstance(preferred, list) or "excluded_airlines" in new_filters:
        return
    remaining = [code for code in old_excluded if code not in preferred]
    if len(remaining) != len(old_excluded):
        new_filters["excluded_airlines"] = replace_value(remaining) if remaining else CLEAR


def _plain_value(value):
    """Bỏ lớp replace_value: {REPLACE: v} → v."""
    return value[REPLACE] if isinstance(value, dict) and REPLACE in value else value


def _ms_since(started: float) -> int:
    """Số mili giây kể từ mốc thời gian."""
    return int((time.perf_counter() - started) * 1000)


def _task_order(task) -> tuple[bool, bool]:
    """Sắp xếp ổn định: OUT_OF_SCOPE cuối; FILTER_SORT sau SEARCH — lọc / sắp xếp phải áp lên kết quả tìm MỚI của
    cùng lượt (đi trước thì current_search_id đã bị xoá → filter đổi hướng tìm lại, mất bộ lọc)."""
    intent = intent_of(task)
    return intent == ChatIntent.OUT_OF_SCOPE, intent == ChatIntent.FILTER_SORT_FLIGHTS


def _normalize_dates(new_filters: dict, old_filters: dict, today: date) -> None:
    """Ngày model trả → YYYY-MM-DD; sai / đã qua → CLEAR. Ngày về (mới hoặc đang có) trước ngày đi → CLEAR ngày về."""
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
    """Có ngày thật (không rỗng, không phải dấu CLEAR)."""
    return bool(value) and value != CLEAR


def _changes(new_filters: dict, old_filters: dict, core: bool) -> list[str]:
    """Các dòng mô tả tham số vừa đổi (nhóm cốt lõi hoặc nhóm bộ lọc)."""
    lines = []
    for key, value in new_filters.items():
        plain = value[REPLACE] if isinstance(value, dict) and REPLACE in value else value
        if (key in CORE_FIELDS) != core or plain == old_filters.get(key):
            continue
        shown = "Đã huỷ" if plain == CLEAR and not core else plain
        lines.append(f"{key}: {shown}")
    return lines
