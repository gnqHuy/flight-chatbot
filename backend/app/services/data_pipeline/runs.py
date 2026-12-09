"""
Lần chạy pipeline: theo dõi (phần 1), hàng đợi (phần 2), worker chạy nền (phần 3).

Phần 1 — Theo dõi 1 lần chạy pipeline đang chạy: tiến độ, yêu cầu huỷ, nhịp sống (heartbeat), log → pipeline_events.

Dùng ở pipeline._execute (bọc cả lần chạy) và ở các bước (steps/*) tại điểm giữa các lô:

    with monitor_run(run_id):                       # pipeline._execute
        enter_stage(run_id, "index")
        ...
        report_progress(run_id, "index", 672, 6006) # steps: chỗ log tiến độ có sẵn
        raise_if_cancelled(run_id)                  # steps (sync): sau khi đã commit lô trước
        if cancel_requested(run_id): return         # steps (async): task chưa bắt đầu thì bỏ qua

run_id None (gọi 1 bước ngoài pipeline, vd trong test) → mọi hàm không làm gì.
Ghi DB bằng kết nối RIÊNG (engine.begin), không dùng session của pipeline → không lẫn vào giao dịch đang dở.
Đọc / ghi: pipeline_runs (progress, heartbeat_at, đọc cancel_requested), pipeline_events.

Phần 2 — Hàng đợi chạy pipeline trên chính bảng pipeline_runs (không dùng RQ / thư viện hàng đợi).

    admin API  → enqueue_run()          tạo dòng QUEUED (đang có run QUEUED/RUNNING → RunBusyError → HTTP 409)
    worker     → claim_next_run()       lấy dòng QUEUED cũ nhất (FOR UPDATE SKIP LOCKED) → RUNNING
    admin API  → request_cancel()       QUEUED → CANCELLED ngay; RUNNING → bật cancel_requested (bước tự dừng)
    worker     → fail_stale_runs()      RUNNING mất nhịp > 2 phút → FAILED ("worker bị dừng")

Mỗi lúc CHỈ 1 lần chạy: các bước ghi chung crawler_staging / Qdrant, chạy song song sẽ giẫm lên nhau.
Kiểm tra "đang có run" + tạo dòng mới nằm trong 1 giao dịch giữ advisory lock → 2 request cùng lúc không lọt cả hai.
Đọc / ghi: pipeline_runs (cột / bảng mới: app/database/schema_patches.py).

Phần 3 — Worker chạy nền pipeline do admin xếp hàng — tiến trình RIÊNG, không chạy trong FastAPI:

    python -m app.services.data_pipeline worker            # chạy mãi, Ctrl+C để dừng

Vòng lặp: run QUEUED cũ nhất → RUNNING → pipeline.run_stage_list / run_promo (PipelineOptions dựng từ
pipeline_runs.params) → completed | failed | cancelled. Không có việc → ngủ vài giây.
Khởi động (và mỗi lần rảnh): run RUNNING mất heartbeat > 2 phút → FAILED ("worker bị dừng").
Nhịp sống của worker ghi ở pipeline_workers mỗi 10 s (trang admin: worker còn chạy không, đang chạy run nào).
Đọc / ghi: pipeline_runs, pipeline_workers (+ mọi bảng pipeline mà các bước ghi).
"""
import logging
import os
import socket
import threading
import time
import traceback
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import timedelta, timezone

from sqlalchemy import insert, or_, text, update
# phần 1 dùng select lõi SQLAlchemy với conn.execute (kết nối riêng); phần 2–3 dùng select của sqlmodel cho Session
from sqlalchemy import select as sa_select
from sqlmodel import Session, select

from app.database.database import engine
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.pipeline_run import PipelineEvent, PipelineRun, PipelineWorker, RunStatus, utc_now
from app.database.schema_patches import ensure_pipeline_schema
from app.services.data_pipeline.config import KB_RERUN_ENV, kb_rerun_enabled
from app.services.data_pipeline.options import DEFAULT_AIRLINES, PipelineOptions

# Logger cảnh báo của CHÍNH module này đặt tên ngoài EVENT_LOGGERS: nếu nằm dưới app.services.data_pipeline thì
# cảnh báo "không ghi được event" lại đi vào PipelineEventHandler → gọi đệ quy
monitor_logger = logging.getLogger("pipeline_monitor")

HEARTBEAT_SECONDS = 10           # worker/API coi lần chạy là "chết" nếu quá STALE_AFTER_SECONDS không có nhịp
STALE_AFTER_SECONDS = 120
# Ghi progress / đọc cancel_requested tối đa 1 lần / 2 s: bước fetch/format gọi hàng trăm lần mỗi phút
DB_CHECK_INTERVAL_SECONDS = 2.0
EVENT_MESSAGE_MAX_CHARS = 2000
TRACEBACK_MAX_CHARS = 4000
# Logger ghi vào pipeline_events: "kb" (pipeline.py, categorize) + mọi module trong data_pipeline (steps/*, promo/*, airlines/*)
EVENT_LOGGERS = ("kb", "app.services.data_pipeline")


class RunCancelled(Exception):
    """Admin yêu cầu huỷ — ném ra giữa các lô (sau khi đã commit phần xong); pipeline._execute bắt → CANCELLED."""


@dataclass
class _RunState:
    """Trạng thái theo dõi của lần chạy trong tiến trình (bước hiện tại, đã huỷ chưa)."""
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
        event_logger = logging.getLogger(name)
        # logger chưa đặt mức thì theo logger gốc (worker: WARNING) → log INFO bị bỏ trước khi tới handler này
        if event_logger.level == logging.NOTSET:
            event_logger.setLevel(logging.INFO)
        event_logger.addHandler(handler)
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
    """Admin đã yêu cầu huỷ lần chạy chưa (đọc DB thưa, nhớ khi đã huỷ)."""
    state = _state(run_id)
    if state is None:
        return False
    if not state.cancelled and _due(state):
        state.last_check = time.monotonic()
        state.cancelled = _read_cancel_flag(run_id)
    return state.cancelled


def raise_if_cancelled(run_id: str | None) -> None:
    """Dừng bước đang chạy nếu admin đã yêu cầu huỷ."""
    if cancel_requested(run_id):
        raise RunCancelled("Đã huỷ theo yêu cầu")


def short_traceback(error: BaseException) -> str:
    """Lỗi + traceback rút gọn (giữ phần CUỐI — nơi lỗi xảy ra) để ghi error_message."""
    text = "".join(traceback.format_exception(error))
    return text if len(text) <= TRACEBACK_MAX_CHARS else "…" + text[-TRACEBACK_MAX_CHARS:]


def beat_run(run_id: str) -> None:
    """Ghi heartbeat cho lần chạy."""
    with engine.begin() as conn:
        conn.execute(update(PipelineRun).where(PipelineRun.id == run_id).values(heartbeat_at=utc_now()))


# ── heartbeat ─────────────────────────────────────────────────────────────────────────────────────────────────

class Heartbeat:
    """Gọi beat() ngay lúc start rồi mỗi HEARTBEAT_SECONDS ở thread nền; lỗi DB chỉ log cảnh báo (thử lại lần sau)."""

    def __init__(self, beat, interval: float = HEARTBEAT_SECONDS):
        """Tạo luồng nền gọi hàm heartbeat theo chu kỳ."""
        self.beat, self.interval = beat, interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="pipeline-heartbeat", daemon=True)

    def start(self) -> None:
        """Bắt đầu gửi heartbeat."""
        self._thread.start()

    def stop(self) -> None:
        """Dừng gửi heartbeat."""
        self._stop.set()
        self._thread.join(timeout=self.interval)

    def _loop(self) -> None:
        """Gọi heartbeat định kỳ cho đến khi dừng; lỗi DB thoáng qua chỉ cảnh báo."""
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
        """Handler log ghi vào pipeline_events của lần chạy."""
        super().__init__(level=logging.INFO)
        self.run_id = run_id
        self._warned = False

    def emit(self, record: logging.LogRecord) -> None:
        """Ghi một dòng log vào pipeline_events; lỗi ghi không làm hỏng pipeline."""
        try:
            row = self._event_row(record)
            with engine.begin() as conn:
                conn.execute(insert(PipelineEvent).values(**row))
        except Exception:  # noqa: BLE001 — không ghi được event thì thôi, KHÔNG làm hỏng pipeline
            if not self._warned:
                self._warned = True
                monitor_logger.warning("Không ghi được pipeline_events cho run %s", self.run_id, exc_info=True)

    def _event_row(self, record: logging.LogRecord) -> dict:
        """Dòng pipeline_events từ bản ghi log, kèm bước hiện tại và traceback rút gọn."""
        state = _states.get(self.run_id)
        data = None
        if record.exc_info and record.exc_info[1] is not None:
            data = {"traceback": short_traceback(record.exc_info[1])}
        return {"run_id": self.run_id, "ts": utc_now(), "level": record.levelname,
                "stage": state.stage if state else None,
                "message": record.getMessage()[:EVENT_MESSAGE_MAX_CHARS], "data": data}


# ── phụ ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _state(run_id: str | None) -> _RunState | None:
    """Trạng thái theo dõi của lần chạy, không có thì None."""
    if run_id is None:
        return None
    return _states.get(run_id)


def _due(state: _RunState) -> bool:
    """Đã đến lúc đọc / ghi DB lại chưa."""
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
    """Đọc cờ cancel_requested trong DB; lỗi thì coi như chưa huỷ."""
    try:
        with engine.connect() as conn:
            flag = conn.execute(sa_select(PipelineRun.cancel_requested).where(PipelineRun.id == run_id)).scalar()
    except Exception as e:  # noqa: BLE001
        monitor_logger.warning("Không đọc được cancel_requested: %s", e)
        return False
    return bool(flag)

# ════ Hàng đợi (pipeline_runs) ════════════════════════════════════════════════════════════════════════════════════════

# Số bất kỳ, cố định: khoá advisory của Postgres cho thao tác "tạo run"
QUEUE_LOCK_KEY = 7_315_001
STALE_RUN_MESSAGE = "worker bị dừng (mất heartbeat > 2 phút)"
CANCELLED_MESSAGE = "Đã huỷ theo yêu cầu"
PROMOTION_CATEGORY = "promotion"
BLOCKED_MESSAGE = (f"Chạy lại pipeline kho tri thức đã khoá — chỉ còn đồng bộ khuyến mãi và chạy lại URL khuyến mãi "
                   f"({KB_RERUN_ENV}=1 trong .env để mở)")


class RunBlockedError(Exception):
    """Run bị khoá (config.kb_rerun_enabled tắt và không phải luồng khuyến mãi) → route trả 403."""

class RunBusyError(Exception):
    """Đang có lần chạy QUEUED / RUNNING khác → không nhận thêm."""

    def __init__(self, active: PipelineRun):
        """Ghi lại lần chạy đang chiếm hàng đợi."""
        super().__init__(f"Đang có lần chạy {active.id} ({active.status}) — đợi xong hoặc huỷ trước")
        self.active_id, self.active_status = active.id, active.status


@dataclass
class RunParams:
    """Tham số 1 lần chạy, lưu ở pipeline_runs.params (JSON) — đủ để worker dựng lại PipelineOptions."""
    kind: str                                 # "stages" | "promo"
    stages: list[str]
    airlines: list[str]
    categories: list[str] | None = None       # None = mặc định từng bước (xem options.py)
    url_ids: list[int] | None = None
    force: bool = False
    include_review: bool = False


# ── tạo run ───────────────────────────────────────────────────────────────────────────────────────────────────

def enqueue_run(session: Session, params: RunParams, user_id: uuid.UUID | None) -> PipelineRun:
    """Tạo run QUEUED cho worker. Bị khoá → RunBlockedError; đang có run QUEUED / RUNNING (còn sống) → RunBusyError."""
    if not run_allowed(session, _params_json(params)):
        raise RunBlockedError(BLOCKED_MESSAGE)
    lock_queue(session)
    busy = active_run(session)
    if busy is not None:
        session.rollback()                     # nhả advisory lock
        raise RunBusyError(busy)
    now = utc_now()
    run = PipelineRun(pipeline_type=_pipeline_type(params), status=RunStatus.QUEUED, params=_params_json(params),
                      requested_by=user_id, queued_at=now, started_at=now)
    session.add(run)
    session.commit()                           # commit cũng nhả advisory lock (khoá theo giao dịch)
    session.refresh(run)
    return run


def run_allowed(session: Session, params: dict) -> bool:
    """Luật khoá: luồng khuyến mãi luôn được; run theo bước chỉ được khi có url_ids và MỌI URL là khuyến mãi (chạy lại
    1 bài, chunk lại sau khi admin sửa khuyến mãi). Mở khoá (.env) → mọi run đều được."""
    if kb_rerun_enabled() or params.get("kind") == "promo":
        return True
    url_ids = set(params.get("url_ids") or [])
    if not url_ids:
        return False
    categories = session.exec(select(CrawlerUrl.category).where(CrawlerUrl.id.in_(url_ids))).all()
    return len(categories) == len(url_ids) and all(category == PROMOTION_CATEGORY for category in categories)


def active_run(session: Session) -> PipelineRun | None:
    """Run đang chiếm hàng đợi: QUEUED, hoặc RUNNING còn heartbeat trong 2 phút.

    RUNNING mất nhịp (worker bị tắt ngang, hoặc dòng cũ trước khi có heartbeat) KHÔNG tính —
    không thì 1 dòng "running" bỏ dở chặn hàng đợi mãi mãi."""
    alive_since = utc_now() - timedelta(seconds=STALE_AFTER_SECONDS)
    query = (select(PipelineRun)
             .where(or_(PipelineRun.status == RunStatus.QUEUED,
                        (PipelineRun.status == RunStatus.RUNNING) & (PipelineRun.heartbeat_at >= alive_since)))
             .order_by(PipelineRun.started_at))
    return session.exec(query).first()


def lock_queue(session: Session) -> None:
    """Khoá theo giao dịch: 2 request admin cùng tạo run một lúc thì lần lượt từng cái."""
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": QUEUE_LOCK_KEY})


# ── worker ────────────────────────────────────────────────────────────────────────────────────────────────────

def claim_next_run(session: Session) -> PipelineRun | None:
    """Lấy run QUEUED cũ nhất → RUNNING. SKIP LOCKED: 2 worker cùng hỏi không lấy trùng 1 run."""
    query = (select(PipelineRun)
             .where(PipelineRun.status == RunStatus.QUEUED)
             .order_by(PipelineRun.queued_at)
             .limit(1)
             .with_for_update(skip_locked=True))
    run = session.exec(query).first()
    if run is None:
        session.rollback()
        return None
    now = utc_now()
    run.status, run.started_at, run.heartbeat_at = RunStatus.RUNNING, now, now
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def fail_stale_runs(session: Session) -> list[str]:
    """RUNNING không có heartbeat trong 2 phút → FAILED. Trả id các run đã đánh dấu."""
    cutoff = utc_now() - timedelta(seconds=STALE_AFTER_SECONDS)
    query = (select(PipelineRun)
             .where(PipelineRun.status == RunStatus.RUNNING)
             .where(or_(PipelineRun.heartbeat_at.is_(None), PipelineRun.heartbeat_at < cutoff)))
    stale = list(session.exec(query).all())
    for run in stale:
        run.status, run.error_message, run.finished_at = RunStatus.FAILED, STALE_RUN_MESSAGE, utc_now()
        session.add(run)
    session.commit()
    return [run.id for run in stale]


def mark_blocked(session: Session, run_id: str) -> None:
    """Run xếp hàng TRƯỚC khi khoá (hoặc ghi thẳng vào DB) → worker không chạy, đóng run là CANCELLED kèm lý do."""
    run = session.get(PipelineRun, run_id)
    if run is None:
        return
    run.status, run.error_message, run.finished_at = RunStatus.CANCELLED, BLOCKED_MESSAGE, utc_now()
    session.add(run)
    session.commit()


def mark_failed(session: Session, run_id: str, message: str) -> None:
    """Lỗi xảy ra TRƯỚC khi pipeline._execute nhận run (vd params hỏng) → vẫn phải đóng run lại."""
    session.rollback()
    run = session.get(PipelineRun, run_id)
    if run is None:
        return
    run.status, run.error_message, run.finished_at = RunStatus.FAILED, message, utc_now()
    session.add(run)
    session.commit()


# ── huỷ ───────────────────────────────────────────────────────────────────────────────────────────────────────

def request_cancel(session: Session, run_id: str) -> PipelineRun | None:
    """QUEUED → CANCELLED ngay (worker chưa lấy); RUNNING → cancel_requested = true, bước đang chạy tự dừng
    ở lô kế tiếp. Run đã kết thúc → trả nguyên (người gọi tự báo lỗi). Không có run → None."""
    run = session.exec(select(PipelineRun).where(PipelineRun.id == run_id).with_for_update()).first()
    if run is None:
        session.rollback()
        return None
    if run.status == RunStatus.QUEUED:
        run.status, run.error_message, run.finished_at = RunStatus.CANCELLED, CANCELLED_MESSAGE, utc_now()
    elif run.status == RunStatus.RUNNING:
        run.cancel_requested = True
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


# ── params → PipelineOptions ─────────────────────────────────────────────────────────────────────────────────

def options_from_params(params: dict) -> PipelineOptions:
    """Worker dựng PipelineOptions từ pipeline_runs.params."""
    categories = params.get("categories")
    url_ids = params.get("url_ids")
    return PipelineOptions(airlines=params.get("airlines") or list(DEFAULT_AIRLINES),
                           categories=set(categories) if categories else None,
                           url_ids=set(url_ids) if url_ids else None,
                           force=bool(params.get("force")),
                           include_review=bool(params.get("include_review")))


def _params_json(params: RunParams) -> dict:
    """Tham số lần chạy dạng dict để lưu DB."""
    return asdict(params)


def _pipeline_type(params: RunParams) -> str:
    """Loại pipeline: promo hoặc kb_build."""
    return "promo" if params.kind == "promo" else "kb_build"


# ── worker sống / chết ───────────────────────────────────────────────────────────────────────────────────────

def latest_worker(session: Session) -> PipelineWorker | None:
    """Worker có heartbeat gần nhất."""
    return session.exec(select(PipelineWorker).order_by(PipelineWorker.heartbeat_at.desc()).limit(1)).first()


# worker ghi nhịp 10 s/lần (HEARTBEAT_SECONDS) → 30 s không thấy = coi như đã tắt
WORKER_ALIVE_SECONDS = 30


def worker_alive(worker: PipelineWorker | None) -> bool:
    """Worker chưa dừng và còn heartbeat gần đây (trang admin + worker_launcher dùng chung)."""
    if worker is None or worker.stopped_at is not None or worker.heartbeat_at is None:
        return False
    heartbeat = worker.heartbeat_at if worker.heartbeat_at.tzinfo else worker.heartbeat_at.replace(tzinfo=timezone.utc)
    return heartbeat >= utc_now() - timedelta(seconds=WORKER_ALIVE_SECONDS)

# ════ Worker chạy nền ═════════════════════════════════════════════════════════════════════════════════════════════════

logger = logging.getLogger("kb.worker")

POLL_SECONDS = 5                 # hàng đợi trống → ngủ bấy nhiêu giây rồi hỏi lại


class Worker:
    """Tiến trình nền lấy lần chạy khỏi hàng đợi pipeline_runs và chạy lần lượt."""
    def __init__(self, poll_seconds: float = POLL_SECONDS):
        """Khởi tạo worker với id "<máy>:<pid>" và heartbeat."""
        self.poll_seconds = poll_seconds
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}"
        self.current_run_id: str | None = None
        self._heartbeat = Heartbeat(self._beat)

    def run_forever(self, once: bool = False, until_empty: bool = False) -> int:
        """Vòng lặp chính. once=True: lấy tối đa 1 run (không có thì thoát ngay); until_empty=True: chạy hết các run
        đang chờ rồi thoát (worker do backend tự bật khi admin xếp run — worker_launcher). Trả mã thoát."""
        ensure_pipeline_schema(engine)
        self._fail_stale_runs()
        self._register()
        self._heartbeat.start()
        logger.info("Worker %s sẵn sàng — chờ run trong hàng đợi (Ctrl+C để dừng)", self.worker_id)
        try:
            while True:
                status = self._run_next()
                if status == RunStatus.INTERRUPTED:          # Ctrl+C giữa lúc chạy: pipeline đã ghi trạng thái
                    break
                if once or (until_empty and status is None):
                    break
                if status is None:
                    self._fail_stale_runs()
                    time.sleep(self.poll_seconds)            # time.sleep: Ctrl+C trên Windows ngắt được ngay
        except KeyboardInterrupt:
            logger.info("Dừng worker (Ctrl+C)")
        finally:
            self._heartbeat.stop()
            self._unregister()
        return 0

    def _run_next(self) -> str | None:
        """Lấy và chạy 1 run. Hàng đợi trống → None; ngược lại trạng thái cuối của run."""
        with Session(engine) as session:
            run = claim_next_run(session)
            if run is None:
                return None
            run_id, params = run.id, run.params or {}
            if not run_allowed(session, params):          # lớp chặn thứ 2: run đã nằm sẵn trong hàng đợi
                logger.warning("Bỏ run %s: %s", run_id, BLOCKED_MESSAGE)
                mark_blocked(session, run_id)
                return RunStatus.CANCELLED
            self.current_run_id = run_id
            logger.info("Bắt đầu run %s: %s", run_id, params)
            try:
                return self._execute(session, run_id, params)
            except Exception as e:  # noqa: BLE001 — lỗi trước khi pipeline nhận run (vd params hỏng)
                logger.exception("Run %s lỗi trước khi chạy", run_id)
                mark_failed(session, run_id, short_traceback(e))
                return RunStatus.FAILED
            finally:
                self.current_run_id = None

    @staticmethod
    def _execute(session: Session, run_id: str, params: dict) -> str:
        """Chạy một lần chạy: luồng khuyến mãi hoặc danh sách bước."""
        # import trong hàm: pipeline (và mọi bước) import runs → import pipeline ở đầu file sẽ vòng
        from app.services.data_pipeline import pipeline
        opts = options_from_params(params)
        if params.get("kind") == "promo":
            result = pipeline.run_promo(session, opts, run_id=run_id)
        else:
            result = pipeline.run_stage_list(session, params.get("stages") or [], opts, run_id=run_id)
        logger.info("Xong run %s: %s", run_id, result.status)
        return result.status

    def _fail_stale_runs(self) -> None:
        """Đánh dấu failed các lần chạy mất heartbeat."""
        with Session(engine) as session:
            stale = fail_stale_runs(session)
        if stale:
            logger.warning("Đánh dấu FAILED %d run mất heartbeat (worker bị dừng): %s", len(stale), ", ".join(stale))

    # ── nhịp sống worker (pipeline_workers) ──────────────────────────────────────────────────────────────────

    def _register(self) -> None:
        """Ghi worker vào bảng pipeline_workers."""
        with Session(engine) as session:
            session.merge(PipelineWorker(id=self.worker_id))
            session.commit()

    def _beat(self) -> None:
        """Ghi heartbeat của worker và của lần chạy đang làm."""
        with engine.begin() as conn:
            conn.execute(update(PipelineWorker).where(PipelineWorker.id == self.worker_id)
                         .values(heartbeat_at=utc_now(), current_run_id=self.current_run_id))
            # run do worker chạy cũng được heartbeat bởi monitor_run; ghi thêm ở đây cho khoảng
            # trống giữa lúc lấy run khỏi hàng đợi và lúc pipeline bắt đầu monitor
            if self.current_run_id:
                conn.execute(update(PipelineRun).where(PipelineRun.id == self.current_run_id)
                             .values(heartbeat_at=utc_now()))

    def _unregister(self) -> None:
        """Ghi thời điểm worker dừng."""
        try:
            with engine.begin() as conn:
                conn.execute(update(PipelineWorker).where(PipelineWorker.id == self.worker_id)
                             .values(stopped_at=utc_now(), current_run_id=None))
        except Exception as e:  # noqa: BLE001 — đang thoát, mất kết nối DB thì thôi
            logger.warning("Không ghi được trạng thái dừng của worker: %s", e)
