"""
Theo dõi 1 lần chạy pipeline đang chạy: tiến độ, yêu cầu huỷ, nhịp sống (heartbeat), log → pipeline_events.

Dùng ở pipeline._execute (bọc cả lần chạy) và ở các bước (steps/*) tại điểm giữa các lô:

    with monitor_run(run_id):                       # pipeline._execute
        enter_stage(run_id, "index")
        ...
        report_progress(run_id, "index", 672, 6006) # steps: chỗ log tiến độ có sẵn
        raise_if_cancelled(run_id)                  # steps (sync): sau khi đã commit lô trước
        if cancel_requested(run_id): return         # steps (async): task chưa bắt đầu thì bỏ qua

run_id None (vd inspect extract gọi Fetcher không qua pipeline) → mọi hàm không làm gì.
Ghi DB bằng kết nối RIÊNG (engine.begin), không dùng session của pipeline → không lẫn vào giao dịch đang dở.
Đọc / ghi: pipeline_runs (progress, heartbeat_at, đọc cancel_requested), pipeline_events.
"""
import logging
import threading
import time
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import insert, select, update

from app.database.database import engine
from app.database.models.pipeline_run import PipelineEvent, PipelineRun, utc_now

# Logger cảnh báo của CHÍNH module này đặt tên ngoài EVENT_LOGGERS: nếu nằm dưới app.services.data_pipeline thì
# cảnh báo "không ghi được event" lại đi vào PipelineEventHandler → gọi đệ quy
monitor_logger = logging.getLogger("pipeline_monitor")

HEARTBEAT_SECONDS = 10           # worker/API coi lần chạy là "chết" nếu quá STALE_AFTER_SECONDS không có nhịp
STALE_AFTER_SECONDS = 120
# Ghi progress / đọc cancel_requested tối đa 1 lần / 2 s: bước fetch/format gọi hàng trăm lần mỗi phút
DB_CHECK_INTERVAL_SECONDS = 2.0
EVENT_MESSAGE_MAX_CHARS = 2000
TRACEBACK_MAX_CHARS = 4000
# Logger ghi vào pipeline_events: "kb" (pipeline.py, categorize) + mọi module trong data_pipeline (steps/*, discovery/*)
EVENT_LOGGERS = ("kb", "app.services.data_pipeline")


class RunCancelled(Exception):
    """Admin yêu cầu huỷ — ném ra giữa các lô (sau khi đã commit phần xong); pipeline._execute bắt → CANCELLED."""


@dataclass
class _RunState:
    stage: str | None = None
    cancelled: bool = False              # đã thấy cancel_requested = true → giữ luôn, không hỏi DB nữa
    last_check: float = 0.0              # time.monotonic() lần cuối đọc / ghi DB


_states: dict[str, _RunState] = {}
_states_lock = threading.Lock()


# ── bọc cả lần chạy ───────────────────────────────────────────────────────────────────────────────────────────

@contextmanager
def monitor_run(run_id: str) -> Iterator[None]:
    """Trong khối with: log INFO+ → pipeline_events, heartbeat 10 s/lần; ra khỏi khối thì dừng cả hai."""
    with _states_lock:
        _states[run_id] = _RunState()
    handler = PipelineEventHandler(run_id)
    for name in EVENT_LOGGERS:
        logging.getLogger(name).addHandler(handler)
    heartbeat = Heartbeat(lambda: beat_run(run_id))
    heartbeat.start()
    try:
        yield
    finally:
        heartbeat.stop()
        for name in EVENT_LOGGERS:
            logging.getLogger(name).removeHandler(handler)
        with _states_lock:
            _states.pop(run_id, None)


def enter_stage(run_id: str | None, stage: str) -> None:
    """Đầu mỗi bước: ghi progress {stage, 0, ?} ngay (không chờ khoảng 2 s) để trang admin đổi tên bước."""
    state = _state(run_id)
    if state is None:
        return
    state.stage = stage
    _write_progress(run_id, state, {"stage": stage, "done": 0, "total": None})


def report_progress(run_id: str | None, stage: str, done: int, total: int | None) -> None:
    """Ghi progress (tối đa 1 lần / DB_CHECK_INTERVAL_SECONDS; luôn ghi khi done == total) + cập nhật cờ huỷ."""
    state = _state(run_id)
    if state is None:
        return
    if done != total and not _due(state):
        return
    _write_progress(run_id, state, {"stage": stage, "done": done, "total": total})


def cancel_requested(run_id: str | None) -> bool:
    state = _state(run_id)
    if state is None:
        return False
    if not state.cancelled and _due(state):
        state.last_check = time.monotonic()
        state.cancelled = _read_cancel_flag(run_id)
    return state.cancelled


def raise_if_cancelled(run_id: str | None) -> None:
    if cancel_requested(run_id):
        raise RunCancelled("Đã huỷ theo yêu cầu")


def short_traceback(error: BaseException) -> str:
    """Lỗi + traceback rút gọn (giữ phần CUỐI — nơi lỗi xảy ra) để ghi error_message."""
    text = "".join(traceback.format_exception(error))
    return text if len(text) <= TRACEBACK_MAX_CHARS else "…" + text[-TRACEBACK_MAX_CHARS:]


def beat_run(run_id: str) -> None:
    with engine.begin() as conn:
        conn.execute(update(PipelineRun).where(PipelineRun.id == run_id).values(heartbeat_at=utc_now()))


# ── heartbeat ─────────────────────────────────────────────────────────────────────────────────────────────────

class Heartbeat:
    """Gọi beat() ngay lúc start rồi mỗi HEARTBEAT_SECONDS ở thread nền; lỗi DB chỉ log cảnh báo (thử lại lần sau)."""

    def __init__(self, beat, interval: float = HEARTBEAT_SECONDS):
        self.beat, self.interval = beat, interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="pipeline-heartbeat", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=self.interval)

    def _loop(self) -> None:
        while True:
            try:
                self.beat()
            except Exception as e:  # noqa: BLE001 — mất kết nối DB thoáng qua không được làm chết pipeline
                monitor_logger.warning("Heartbeat lỗi: %s", e)
            if self._stop.wait(self.interval):
                return


# ── log → pipeline_events ─────────────────────────────────────────────────────────────────────────────────────

class PipelineEventHandler(logging.Handler):
    """Ghi mỗi bản ghi log INFO+ thành 1 dòng pipeline_events (kèm bước đang chạy, traceback nếu có)."""

    def __init__(self, run_id: str):
        super().__init__(level=logging.INFO)
        self.run_id = run_id
        self._warned = False

    def emit(self, record: logging.LogRecord) -> None:
        try:
            row = self._event_row(record)
            with engine.begin() as conn:
                conn.execute(insert(PipelineEvent).values(**row))
        except Exception:  # noqa: BLE001 — không ghi được event thì thôi, KHÔNG làm hỏng pipeline
            if not self._warned:
                self._warned = True
                monitor_logger.warning("Không ghi được pipeline_events cho run %s", self.run_id, exc_info=True)

    def _event_row(self, record: logging.LogRecord) -> dict:
        state = _states.get(self.run_id)
        data = None
        if record.exc_info and record.exc_info[1] is not None:
            data = {"traceback": short_traceback(record.exc_info[1])}
        return {"run_id": self.run_id, "ts": utc_now(), "level": record.levelname,
                "stage": state.stage if state else None,
                "message": record.getMessage()[:EVENT_MESSAGE_MAX_CHARS], "data": data}


# ── phụ ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _state(run_id: str | None) -> _RunState | None:
    if run_id is None:
        return None
    return _states.get(run_id)


def _due(state: _RunState) -> bool:
    return time.monotonic() - state.last_check >= DB_CHECK_INTERVAL_SECONDS


def _write_progress(run_id: str, state: _RunState, progress: dict) -> None:
    """Ghi progress và đọc luôn cancel_requested trong cùng 1 lệnh UPDATE … RETURNING.
    Lỗi DB chỉ cảnh báo: tiến độ là phụ, không được làm hỏng bước đang chạy."""
    state.last_check = time.monotonic()
    try:
        with engine.begin() as conn:
            flag = conn.execute(update(PipelineRun).where(PipelineRun.id == run_id).values(progress=progress)
                                .returning(PipelineRun.cancel_requested)).scalar()
    except Exception as e:  # noqa: BLE001
        monitor_logger.warning("Không ghi được progress: %s", e)
        return
    state.cancelled = state.cancelled or bool(flag)


def _read_cancel_flag(run_id: str) -> bool:
    try:
        with engine.connect() as conn:
            flag = conn.execute(select(PipelineRun.cancel_requested).where(PipelineRun.id == run_id)).scalar()
    except Exception as e:  # noqa: BLE001
        monitor_logger.warning("Không đọc được cancel_requested: %s", e)
        return False
    return bool(flag)
