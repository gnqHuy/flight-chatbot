"""
app/ai_orchestrator/llm/local_extract.py — gọi model extract_intent đã finetune (Qwen3.5-2B) chạy local bằng llama-server.

Ở bước đầu mỗi lượt chat (node extract_intent, EXTRACT_PROVIDER=llamacpp); lỗi → node quay về OpenAI (CHAT_MODEL).
NGUỒN DUY NHẤT của định dạng prompt thô (render_chatml) + body /completion: node, evaluate_extract_intent.py --provider llamacpp
và scripts/extract_model/smoke_test_local_model.py cùng dùng — prompt phải khớp từng ký tự với lúc train
(data/finetune/7_final/*.jsonl — ft-v4 đang dùng từ 01/12/2026; 6_final = ft-v3, 5_final = ft-v2, cùng prompt FT; ft-v1 train
với 4_final, prompt cũ).
Không đọc / ghi DB, file. Gọi HTTP POST {LLAMACPP_URL}/completion, GET {LLAMACPP_URL}/health.

Vòng đời: main.lifespan gọi startup() (tạo 1 httpx.AsyncClient dùng chung + kiểm tra /health + warm-up) và shutdown().
Server tắt: lỗi KẾT NỐI → coi là "down" DOWN_SECONDS giây (mọi lượt đi thẳng OpenAI, không chờ connect), log warning
1 lần khi chuyển down / up lại — không log mỗi lượt. Timeout / JSON hỏng / sai schema KHÔNG đánh dấu down.
"""
import json
import logging
import time
from dataclasses import dataclass

import httpx

from app.ai_orchestrator.graph.prompts.extract_prompt import EXTRACT_PROMPT_FT
from app.core.config import EXTRACT_PROVIDER, LLAMACPP_TIMEOUT, LLAMACPP_URL
from app.core.enums import AnalysisCriteria, ChatIntent
from app.schemas.chat_state import ExtractedEntities

logger = logging.getLogger(__name__)

PROVIDER_LLAMACPP = "llamacpp"
# token kết thúc lượt của Qwen — llama-server dừng sinh khi gặp
STOP = ["<|im_end|>", "<|im_start|>", "<|endoftext|>"]
# Qwen3 / Qwen3.5 tắt thinking: khối think rỗng ngay sau "assistant" — mẫu train cũng có khối này
NO_THINK = "<think>\n\n</think>\n\n"
N_PREDICT = 320              # trần token ra — như lúc đo bằng evaluate_extract_intent / smoke_test_local_model
# model đôi khi ghi trường rỗng / false (vd round_trip:false) dù dữ liệu train không có mẫu nào như vậy
EMPTY_VALUES = (None, "", [])
ZERO_ALLOWED = frozenset({"start_hour"})     # 0h là giờ hợp lệ; trường số khác bằng 0 = vô nghĩa (bỏ)
# model đôi khi bịa trường không có trong schema (vd need_baggage) — ExtractedEntities extra="forbid" → cả output
# sai schema → cả lượt rơi sang OpenAI. Bỏ riêng trường đó (log info), giữ phần còn lại
ENTITY_FIELDS = frozenset(ExtractedEntities.model_fields)
# Câu "so sánh <phí đổi vé / khuyến mãi> của VN và VJ": model ft-v4 chọn analyze_flights + tự đặt tiêu chí ngoài enum
# ("FEE", "PROMO" — mô phỏng người dùng 07/12/2026, 4/4 lượt, có dấu lẫn không dấu) → sai schema → cả lượt rơi sang
# OpenAI (OpenAI cũng chọn analyze_flights → form chọn chuyến, sai ý khách). Tiêu chí lạ cho biết khách hỏi chính
# sách / khuyến mãi của hãng, không phải so sánh chuyến → đổi intent (giữ compare_airlines: node policy / promo đọc
# hãng từ trường này). Tiêu chí lạ không thuộc 2 nhóm dưới → chỉ bỏ giá trị đó.
VALID_CRITERIA = frozenset(criteria.value for criteria in AnalysisCriteria)
PROMO_CRITERIA = frozenset({"PROMO", "PROMOTION", "PROMOTIONS", "DISCOUNT", "DEAL", "DEALS", "VOUCHER"})
POLICY_CRITERIA = frozenset({"FEE", "FEES", "POLICY", "POLICIES", "REFUND", "CHANGE", "CHANGE_FEE", "CANCELLATION",
                             "RULE", "RULES", "REGULATION", "CONDITION", "CONDITIONS"})
# lỗi kết nối (server tắt) → bỏ qua model local trong khoảng này: trên Windows connect tới cổng đóng mất ~2 s,
# không bắt mọi lượt chat chờ thêm 2 s rồi mới fallback. Hết khoảng → lượt kế tiếp thử lại 1 lần.
DOWN_SECONDS = 60
WARM_UP_USER_TEXT = "Tin nhắn của khách:\nxin chào"   # chỉ để nạp prompt cache phần system — nội dung không quan trọng

_client: httpx.AsyncClient | None = None
_down_until = 0.0           # time.monotonic(): trước mốc này coi server đang tắt
_server_down = False        # trạng thái đã log gần nhất — chỉ log khi đổi (down ↔ up)


class LocalExtractError(Exception):
    """Model local không dùng được cho lượt này → node fallback OpenAI. output: đầu ra thô (để log)."""

    def __init__(self, reason: str, output: str = "") -> None:
        """Giữ lý do lỗi và đầu ra thô của model."""
        super().__init__(reason)
        self.reason = reason
        self.output = output


class LocalServerDown(LocalExtractError):
    """Không kết nối được / đang trong DOWN_SECONDS → node fallback OpenAI KHÔNG log warning mỗi lượt (đã log 1 lần
    lúc chuyển sang down)."""


@dataclass
class HealthResult:
    """Kết quả kiểm tra /health."""
    ok: bool
    detail: str


def is_enabled() -> bool:
    """Có bật model extract local không."""
    return EXTRACT_PROVIDER == PROVIDER_LLAMACPP


def render_chatml(system: str, user: str) -> str:
    """Prompt 1 lượt ChatML, mở sẵn lượt assistant với khối think rỗng — đúng định dạng lúc train."""
    return (f"<|im_start|>system\n{system}<|im_end|>\n<|im_start|>user\n{user}<|im_end|>\n"
            f"<|im_start|>assistant\n{NO_THINK}")


def completion_body(prompt: str) -> dict:
    """Body POST /completion. Không json_schema: model đã học định dạng, grammar chỉ làm chậm + che lỗi model."""
    return {"prompt": prompt, "n_predict": N_PREDICT, "temperature": 0, "stop": STOP, "cache_prompt": True}


def completion_url() -> str:
    """URL /completion của llama-server."""
    return f"{LLAMACPP_URL}/completion"


async def extract_local(user_content: str) -> dict:
    """user_content = extract_intent_node.build_user_text (như lúc train) → JSON model trả (chưa validate).
    Lỗi kết nối / đang down → LocalServerDown; timeout / HTTP != 200 / JSON hỏng → LocalExtractError."""
    if _client is None:
        raise LocalExtractError("chưa khởi tạo client (startup chưa chạy)")
    if time.monotonic() < _down_until:
        raise LocalServerDown("llama-server đang được coi là tắt — dùng OpenAI")
    prompt = render_chatml(EXTRACT_PROMPT_FT, user_content)
    try:
        response = await _client.post(completion_url(), json=completion_body(prompt))
    except httpx.TimeoutException as error:          # server vẫn chạy (đang bận / câu dài) → không đánh dấu down
        raise LocalExtractError(f"timeout > {LLAMACPP_TIMEOUT:g}s") from error
    except httpx.TransportError as error:             # ConnectError, đứt kết nối…
        mark_down(type(error).__name__)
        raise LocalServerDown(f"lỗi kết nối: {type(error).__name__}") from error
    mark_up()                                         # có phản hồi HTTP = server đang chạy
    if response.status_code != 200:
        raise LocalExtractError(f"HTTP {response.status_code}", response.text)
    content = _content_of(response)
    try:
        return json.loads(content)
    except json.JSONDecodeError as error:
        raise LocalExtractError("JSON lỗi", content) from error


def sanitize(output: dict) -> dict:
    """Bỏ trong entities của mỗi task: khoá không có trong schema (ENTITY_FIELDS, log info), các khoá False / None /
    "" / [] và số 0 (trừ start_hour) — prompt FT chỉ ghi trường có giá trị; analyze_flights có tiêu chí ngoài enum
    → đổi intent / bỏ giá trị lạ (_fix_unknown_criteria). Trả dict mới; cấu trúc lạ (không phải
    dict / list) giữ nguyên để validate báo lỗi."""
    if not isinstance(output, dict) or not isinstance(output.get("tasks"), list):
        return output
    tasks = [_sanitize_task(task) for task in output["tasks"]]
    return {**output, "tasks": tasks}


async def startup(transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Lifespan: EXTRACT_PROVIDER=llamacpp → tạo client, kiểm tra /health, warm-up. KHÔNG raise: server chưa chạy thì
    mỗi lượt vẫn fallback OpenAI, bật server sau là lượt kế tiếp dùng được (client vẫn được tạo)."""
    global _client, _down_until, _server_down
    if not is_enabled():
        return
    _client = httpx.AsyncClient(timeout=LLAMACPP_TIMEOUT, transport=transport)
    _down_until, _server_down = 0.0, False
    health = await check_health()
    if not health.ok:
        mark_down(f"chưa chạy — {health.detail}")
        return
    started = time.perf_counter()
    try:
        await extract_local(WARM_UP_USER_TEXT)
    except LocalExtractError as error:
        logger.warning("Warm-up model extract local lỗi: %s", error.reason)
        return
    logger.info("Model extract local sẵn sàng (%s, warm-up %d ms)", LLAMACPP_URL, (time.perf_counter() - started) * 1000)


def mark_down(detail: str) -> None:
    """Bỏ qua llama-server DOWN_SECONDS giây; log 1 lần khi chuyển từ up sang down."""
    global _down_until, _server_down
    _down_until = time.monotonic() + DOWN_SECONDS
    if not _server_down:
        _server_down = True
        logger.warning("llama-server không kết nối được (%s: %s) → dùng OpenAI, %d s sau thử lại", LLAMACPP_URL,
                       detail, DOWN_SECONDS)


def mark_up() -> None:
    """Đánh dấu llama-server dùng lại được."""
    global _down_until, _server_down
    _down_until = 0.0
    if _server_down:
        _server_down = False
        logger.warning("llama-server đã kết nối lại (%s) → dùng model extract local", LLAMACPP_URL)


async def check_health() -> HealthResult:
    """GET /health: 200 = đã nạp model; 503 = đang nạp; không kết nối được = chưa chạy."""
    try:
        response = await _client.get(f"{LLAMACPP_URL}/health")
    except httpx.HTTPError as error:
        return HealthResult(False, type(error).__name__)
    if response.status_code != 200:
        return HealthResult(False, f"HTTP {response.status_code}")
    return HealthResult(True, "ok")


async def shutdown() -> None:
    """Đóng HTTP client dùng chung."""
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


# ── hàm phụ ───────────────────────────────────────────────────────────────────────────────────────────────────

def _content_of(response: httpx.Response) -> str:
    """Nội dung model trả trong body /completion."""
    try:
        return str(response.json().get("content", ""))
    except (ValueError, AttributeError) as error:      # body không phải JSON object
        raise LocalExtractError("body /completion không phải JSON", response.text) from error


def _sanitize_task(task):
    """Bỏ tham số ngoài schema hoặc rỗng mà model local điền vào."""
    if not isinstance(task, dict) or not isinstance(task.get("entities"), dict):
        return task
    entities = {}
    for key, value in task["entities"].items():
        if key not in ENTITY_FIELDS:
            logger.info("Bỏ entity ngoài schema của model extract local: %s=%r", key, value)
        elif not _is_empty(key, value):
            entities[key] = value
    return _fix_unknown_criteria({**task, "entities": entities})


def _fix_unknown_criteria(task: dict) -> dict:
    """analyze_flights có tiêu chí ngoài enum: tiêu chí chính sách / khuyến mãi → đổi intent; còn lại → bỏ giá trị lạ.
    Khách nêu số hiệu chuyến (compare_flights) → vẫn là so sánh chuyến, chỉ bỏ giá trị lạ."""
    entities = task["entities"]
    criteria = entities.get("analysis_criteria")
    if task.get("intent") != ChatIntent.ANALYZE_FLIGHTS.value or not isinstance(criteria, list):
        return task
    known = [str(value).upper() for value in criteria if str(value).upper() in VALID_CRITERIA]
    unknown = {str(value).upper() for value in criteria} - VALID_CRITERIA
    if not unknown:
        return task
    new_intent = None if entities.get("compare_flights") else _intent_for_criteria(unknown)
    fixed_entities = {key: value for key, value in entities.items() if key != "analysis_criteria"}
    if new_intent is None:
        logger.info("Bỏ tiêu chí so sánh ngoài schema của model extract local: %s", sorted(unknown))
        if known:
            fixed_entities["analysis_criteria"] = known
        return {**task, "entities": fixed_entities}
    logger.info("Model extract local: analyze_flights với tiêu chí %s → đổi thành %s", sorted(unknown), new_intent)
    return {**task, "intent": new_intent, "entities": fixed_entities}


def _intent_for_criteria(unknown: set[str]) -> str | None:
    """Intent đúng cho câu "so sánh <tiêu chí lạ> giữa các hãng"; None = không đoán được."""
    if unknown & PROMO_CRITERIA:
        return ChatIntent.PROMO_SEARCH.value
    if unknown & POLICY_CRITERIA:
        return ChatIntent.POLICY_QUESTION.value
    return None


def _is_empty(key: str, value) -> bool:
    """Giá trị có coi là rỗng (False, chuỗi rỗng, 0 với trường không nhận 0)."""
    if value is False:                  # trước phép so số: False == 0 trong Python
        return True
    if value in EMPTY_VALUES:
        return True
    is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
    return is_number and value == 0 and key not in ZERO_ALLOWED
