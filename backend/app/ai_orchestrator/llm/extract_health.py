"""
extract_health — giám sát llama-server của model extract local (EXTRACT_PROVIDER=llamacpp): kiểm lúc khởi động, kiểm định
kỳ, đếm số lượt extract phải fallback OpenAI. Không gọi /completion, không sửa trạng thái down / up của local_extract
(chỉ dùng hàm công khai local_extract.check_health + is_enabled).

Vì sao (28/11/2026, e8_api_smoke lần 2): server log "Model extract local sẵn sàng" lúc khởi động, llama-server thoát
sau đó (máy cạn bộ nhớ) → 12/12 lượt fallback OpenAI (prompt khác, không thêm dấu câu không dấu) mà chỉ có 1 dòng
warning lẫn trong log → số liệu eval / demo sai mà không ai biết.

    main.lifespan: await startup_check() (sau local_extract.startup) → start_monitor() … await stop_monitor()
    extract_intent_node: record_fallback(lý do) mỗi lượt local lỗi → OpenAI
    script eval / smoke: require_llama_health() trước khi chạy (đồng bộ, không cần startup)

EXTRACT_REQUIRE_LOCAL=1 (.env, mặc định 0 — demo / eval): /health lỗi lúc khởi động → ExtractServerUnavailable, server
không chạy tiếp. Không đọc / ghi DB, file.
"""
import asyncio
import logging
from dataclasses import dataclass

import httpx

from app.ai_orchestrator.llm import local_extract
from app.core import config

logger = logging.getLogger(__name__)

HEALTH_INTERVAL_S = 30          # kiểm /health định kỳ: bắt llama-server chết SAU lúc khởi động (1 request localhost / 30 s)
SCRIPT_HEALTH_TIMEOUT_S = 5     # script kiểm trước khi chạy — localhost, quá 5 s coi như không dùng được
FALLBACK_LOG_EVERY = 10         # log tổng số lượt fallback ở lượt 1 rồi mỗi 10 lượt (không log mỗi lượt)
START_COMMAND = "bash scripts/maintenance/start_llama_server.sh"
BANNER_RULE = "=" * 78


class ExtractServerUnavailable(RuntimeError):
    """EXTRACT_REQUIRE_LOCAL=1 mà llama-server không sẵn sàng lúc khởi động."""


@dataclass
class ExtractHealth:
    """Tình trạng llama-server và số lượt phải fallback sang OpenAI."""
    up: bool | None = None       # None = chưa kiểm
    detail: str = ""             # lý do lần kiểm gần nhất ("ok", "ConnectError", "HTTP 503")
    fallback_count: int = 0      # số lượt extract fallback OpenAI từ lúc khởi động
    last_fallback_reason: str = ""


_state = ExtractHealth()
_monitor: asyncio.Task | None = None


def snapshot() -> ExtractHealth:
    """Bản sao trạng thái hiện tại (cho endpoint / test)."""
    return ExtractHealth(**vars(_state))


def reset() -> None:
    """Về trạng thái ban đầu (test)."""
    global _state
    _state = ExtractHealth()


async def startup_check() -> ExtractHealth:
    """Lifespan (sau local_extract.startup): /health lỗi → log ERROR nổi bật; EXTRACT_REQUIRE_LOCAL=1 → raise."""
    if not local_extract.is_enabled():
        if config.EXTRACT_REQUIRE_LOCAL:
            logger.warning("EXTRACT_REQUIRE_LOCAL=1 nhưng EXTRACT_PROVIDER=%s → bỏ qua (chỉ áp dụng cho llamacpp)",
                           config.EXTRACT_PROVIDER)
        return snapshot()
    health = await local_extract.check_health()
    _state.up, _state.detail = health.ok, health.detail
    if health.ok:
        return snapshot()
    logger.error(unavailable_banner(health.detail))
    if config.EXTRACT_REQUIRE_LOCAL:
        raise ExtractServerUnavailable(f"llama-server không sẵn sàng ({local_extract.LLAMACPP_URL}: {health.detail}) và "
                                       "EXTRACT_REQUIRE_LOCAL=1 → dừng khởi động")
    return snapshot()


def start_monitor(interval_s: float = HEALTH_INTERVAL_S) -> asyncio.Task | None:
    """Task nền kiểm /health mỗi `interval_s` giây; EXTRACT_PROVIDER khác llamacpp → không chạy."""
    global _monitor
    if not local_extract.is_enabled():
        return None
    _monitor = asyncio.create_task(_monitor_loop(interval_s), name="extract-health-monitor")
    return _monitor


async def stop_monitor() -> None:
    """Dừng task kiểm tra llama-server định kỳ."""
    global _monitor
    if _monitor is None:
        return
    _monitor.cancel()
    try:
        await _monitor
    except asyncio.CancelledError:
        pass
    _monitor = None


async def check_and_report() -> bool:
    """1 lần kiểm /health; log khi trạng thái đổi (up → down: WARNING kèm cách bật; down → up: INFO). Trả ok."""
    health = await local_extract.check_health()
    previous = _state.up
    _state.up, _state.detail = health.ok, health.detail
    if previous is not False and not health.ok:
        logger.warning("llama-server KHÔNG phản hồi (%s/health: %s) → các lượt extract dùng OpenAI cho tới khi bật lại "
                       "(%s). Đã fallback %d lượt từ lúc khởi động.", local_extract.LLAMACPP_URL, health.detail,
                       START_COMMAND, _state.fallback_count)
    elif previous is False and health.ok:
        logger.info("llama-server đã phản hồi lại (%s/health ok). Đã fallback %d lượt từ lúc khởi động.",
                    local_extract.LLAMACPP_URL, _state.fallback_count)
    return health.ok


def record_fallback(reason: str) -> int:
    """Node extract_intent gọi mỗi lượt local lỗi → OpenAI. Log WARNING ở lượt 1 và mỗi FALLBACK_LOG_EVERY lượt."""
    _state.fallback_count += 1
    _state.last_fallback_reason = reason
    count = _state.fallback_count
    if count == 1 or count % FALLBACK_LOG_EVERY == 0:
        logger.warning("Extract đã fallback OpenAI %d lượt từ lúc khởi động (lý do gần nhất: %s)", count, reason)
    return count


def unavailable_banner(detail: str) -> str:
    """Khung nhiều dòng cho log lúc khởi động — không lẫn vào log thường."""
    lines = [BANNER_RULE,
             f"llama-server KHÔNG SẴN SÀNG: GET {local_extract.LLAMACPP_URL}/health → {detail}",
             "EXTRACT_PROVIDER=llamacpp nhưng mọi lượt chat sẽ tách ý bằng OpenAI (prompt khác model finetune, không",
             "thêm dấu cho câu không dấu) → kết quả demo / eval KHÔNG phải của model local.",
             f"Bật: {START_COMMAND}   |   kiểm: curl -s {local_extract.LLAMACPP_URL}/health",
             "Đặt EXTRACT_REQUIRE_LOCAL=1 trong .env để server dừng thay vì chạy tiếp.",
             BANNER_RULE]
    return "\n".join(lines)


def require_llama_health(url: str | None = None, timeout_s: float = SCRIPT_HEALTH_TIMEOUT_S,
                         always: bool = False) -> str | None:
    """Script eval / smoke (đồng bộ): EXTRACT_PROVIDER=llamacpp (hoặc always=True — script gọi thẳng llama-server, vd
    evaluate_extract_intent --provider llamacpp) → GET <url>/health; lỗi → trả câu báo lỗi (script in rồi dừng). Không bắt buộc
    llama-server → None."""
    if not (always or local_extract.is_enabled()):
        return None
    base = (url or local_extract.LLAMACPP_URL).rstrip("/")
    try:
        response = httpx.get(f"{base}/health", timeout=timeout_s)
    except httpx.HTTPError as error:
        return f"llama-server không phản hồi ({base}/health: {type(error).__name__}) — bật: {START_COMMAND}"
    if response.status_code != 200:
        return f"llama-server chưa sẵn sàng ({base}/health: HTTP {response.status_code} — 503 = đang nạp model)"
    return None


def non_local_turns(providers: list[str | None]) -> list[int]:
    """Chỉ số (từ 0) các lượt có extract_provider_used khác llamacpp — script dừng nếu có (khi EXTRACT_PROVIDER=llamacpp)."""
    if not local_extract.is_enabled():
        return []
    return [index for index, provider in enumerate(providers) if provider != local_extract.PROVIDER_LLAMACPP]


async def _monitor_loop(interval_s: float) -> None:
    """Kiểm tra llama-server định kỳ cho đến khi bị huỷ."""
    while True:
        await asyncio.sleep(interval_s)
        try:
            await check_and_report()
        except Exception:  # noqa: BLE001 — task nền không được chết vì 1 lần kiểm lỗi lạ
            logger.exception("Kiểm llama-server định kỳ lỗi")
