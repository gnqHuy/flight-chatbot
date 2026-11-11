"""
Hàng đợi chạy pipeline trên chính bảng pipeline_runs (không dùng RQ / thư viện hàng đợi).

    admin API  → enqueue_run()          tạo dòng QUEUED (đang có run QUEUED/RUNNING → RunBusyError → HTTP 409)
    worker     → claim_next_run()       lấy dòng QUEUED cũ nhất (FOR UPDATE SKIP LOCKED) → RUNNING
    CLI `run`  → start_direct_run()     tạo thẳng dòng RUNNING (cũng từ chối khi đang có run khác)
    admin API  → request_cancel()       QUEUED → CANCELLED ngay; RUNNING → bật cancel_requested (bước tự dừng)
    worker     → fail_stale_runs()      RUNNING mất nhịp > 2 phút → FAILED ("worker bị dừng")

Mỗi lúc CHỈ 1 lần chạy: các bước ghi chung crawler_staging / Qdrant, chạy song song sẽ giẫm lên nhau.
Kiểm tra "đang có run" + tạo dòng mới nằm trong 1 giao dịch giữ advisory lock → 2 request cùng lúc không lọt cả hai.
Đọc / ghi: pipeline_runs (+ tạo cột / bảng mới bằng ensure_schema).
"""
import uuid
from dataclasses import asdict, dataclass
from datetime import timedelta

from sqlalchemy import or_, text
from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, select

from app.database.models.pipeline_run import PipelineRun, PipelineWorker, RunStatus, utc_now
from app.services.data_pipeline.options import DEFAULT_AIRLINES, PipelineOptions
from app.services.data_pipeline.run_control import STALE_AFTER_SECONDS

# Số bất kỳ, cố định: khoá advisory của Postgres dùng chung giữa API / worker / CLI cho thao tác "tạo run"
QUEUE_LOCK_KEY = 7_315_001
STALE_RUN_MESSAGE = "worker bị dừng (mất heartbeat > 2 phút)"
CANCELLED_MESSAGE = "Đã huỷ theo yêu cầu"

# Cột thêm cho pipeline_runs đã có dữ liệu — CHỈ thêm, không đổi / xoá cột cũ (create_all không sửa bảng đã có)
RUN_QUEUE_COLUMNS = {
    "requested_by": "UUID",
    "params": "JSONB",
    "cancel_requested": "BOOLEAN NOT NULL DEFAULT false",
    "progress": "JSONB",
    "queued_at": "TIMESTAMPTZ",
    "heartbeat_at": "TIMESTAMPTZ",
}


class RunBusyError(Exception):
    """Đang có lần chạy QUEUED / RUNNING khác → không nhận thêm."""

    def __init__(self, active: PipelineRun):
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
    source: str = "admin"                     # "admin" | "cli"


# ── schema ────────────────────────────────────────────────────────────────────────────────────────────────────

def ensure_schema(engine: Engine) -> None:
    """Tạo bảng mới (pipeline_events, pipeline_workers) + thêm cột hàng đợi cho pipeline_runs nếu thiếu.

    Chỉ ALTER khi cột THẬT SỰ thiếu: ALTER TABLE luôn xin khoá độc quyền bảng, kể cả khi có IF NOT EXISTS —
    worker / CLI gọi hàm này mỗi lần khởi động, không muốn chờ khoá khi pipeline khác đang ghi pipeline_runs."""
    tables = [SQLModel.metadata.tables[name] for name in ("pipeline_runs", "pipeline_events", "pipeline_workers")]
    SQLModel.metadata.create_all(engine, tables=tables)
    with engine.begin() as conn:
        have = set(conn.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'pipeline_runs'")).scalars())
        for column, definition in RUN_QUEUE_COLUMNS.items():
            if column not in have:
                conn.execute(text(f"ALTER TABLE pipeline_runs ADD COLUMN IF NOT EXISTS {column} {definition}"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_pipeline_runs_status ON pipeline_runs (status)"))


# ── tạo run ───────────────────────────────────────────────────────────────────────────────────────────────────

def enqueue_run(session: Session, params: RunParams, user_id: uuid.UUID | None) -> PipelineRun:
    """Tạo run QUEUED cho worker. Đang có run QUEUED / RUNNING (còn sống) → RunBusyError."""
    return _create_run(session, params, RunStatus.QUEUED, user_id)


def start_direct_run(session: Session, params: RunParams) -> PipelineRun:
    """CLI `run …` chạy ngay trong terminal: tạo run RUNNING. Đang có run khác → RunBusyError."""
    return _create_run(session, params, RunStatus.RUNNING, user_id=None)


def active_run(session: Session) -> PipelineRun | None:
    """Run đang chiếm hàng đợi: QUEUED, hoặc RUNNING còn heartbeat trong 2 phút.

    RUNNING mất nhịp (worker / terminal bị tắt ngang, hoặc dòng cũ trước khi có heartbeat) KHÔNG tính —
    không thì 1 dòng "running" bỏ dở chặn hàng đợi mãi mãi."""
    alive_since = utc_now() - timedelta(seconds=STALE_AFTER_SECONDS)
    query = (select(PipelineRun)
             .where(or_(PipelineRun.status == RunStatus.QUEUED,
                        (PipelineRun.status == RunStatus.RUNNING) & (PipelineRun.heartbeat_at >= alive_since)))
             .order_by(PipelineRun.started_at))
    return session.exec(query).first()


def _create_run(session: Session, params: RunParams, status: str, user_id: uuid.UUID | None) -> PipelineRun:
    lock_queue(session)
    busy = active_run(session)
    if busy is not None:
        session.rollback()                     # nhả advisory lock
        raise RunBusyError(busy)
    now = utc_now()
    run = PipelineRun(pipeline_type=_pipeline_type(params), status=status, params=_params_json(params),
                      requested_by=user_id, queued_at=now, started_at=now,
                      heartbeat_at=now if status == RunStatus.RUNNING else None)
    session.add(run)
    session.commit()                           # commit cũng nhả advisory lock (khoá theo giao dịch)
    session.refresh(run)
    return run


def lock_queue(session: Session) -> None:
    """Khoá theo giao dịch: API / worker / CLI cùng tạo run một lúc thì lần lượt từng cái."""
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


# ── params ↔ PipelineOptions ─────────────────────────────────────────────────────────────────────────────────

def params_from_options(stages: list[str], opts: PipelineOptions, promo: bool, source: str) -> RunParams:
    """Lần chạy từ CLI cũng ghi params → trang admin xem được ai chạy gì."""
    return RunParams(kind="promo" if promo else "stages", stages=list(stages), airlines=list(opts.airlines),
                     categories=sorted(opts.categories) if opts.categories else None,
                     url_ids=sorted(opts.url_ids) if opts.url_ids else None,
                     force=opts.force, include_review=opts.include_review, source=source)


def options_from_params(params: dict) -> PipelineOptions:
    """Worker dựng PipelineOptions từ pipeline_runs.params (các cờ CLI khác giữ mặc định)."""
    categories = params.get("categories")
    url_ids = params.get("url_ids")
    return PipelineOptions(airlines=params.get("airlines") or list(DEFAULT_AIRLINES),
                           categories=set(categories) if categories else None,
                           url_ids=set(url_ids) if url_ids else None,
                           force=bool(params.get("force")),
                           include_review=bool(params.get("include_review")))


def _params_json(params: RunParams) -> dict:
    return asdict(params)


def _pipeline_type(params: RunParams) -> str:
    return "promo" if params.kind == "promo" else "kb_build"


# ── worker sống / chết ───────────────────────────────────────────────────────────────────────────────────────

def latest_worker(session: Session) -> PipelineWorker | None:
    return session.exec(select(PipelineWorker).order_by(PipelineWorker.heartbeat_at.desc()).limit(1)).first()

