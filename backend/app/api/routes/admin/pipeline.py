"""
Tab Pipeline — xếp hàng chạy pipeline kho tri thức, xem tiến độ / log / huỷ. Prefix /api/v1/admin/pipeline.

API KHÔNG tự chạy pipeline: chỉ ghi dòng QUEUED vào pipeline_runs; worker (tiến trình riêng,
`python -m app.services.data_pipeline worker`) lấy ra chạy. Mỗi lúc chỉ 1 run → đang có run khác: 409.
Quyền admin gắn ở router gốc (routes/admin/__init__.py); thao tác ghi gọi audit().
Đọc / ghi: pipeline_runs, pipeline_events, pipeline_workers, audit_logs; report đọc crawler_urls / staging / kb_chunks.
"""
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlmodel import Session, select

from app.api.permissions import AdminUser
from app.database.database import get_session
from app.database.models.pipeline_run import PipelineEvent, PipelineRun, PipelineWorker, RunStatus, utc_now
from app.database.models.user import User
from app.services.admin.audit import audit
from app.services.data_pipeline import runs
from app.services.data_pipeline.config import CATEGORY_LABEL
from app.services.data_pipeline.options import DEFAULT_AIRLINES
from app.services.data_pipeline.pipeline import PROMO_STAGES, STAGES
from app.services.data_pipeline.report import build_report

router = APIRouter(prefix="/pipeline")
DB = Annotated[Session, Depends(get_session)]

RUNS_DEFAULT_LIMIT, RUNS_MAX_LIMIT = 20, 200
EVENTS_DEFAULT_LIMIT, EVENTS_MAX_LIMIT = 200, 1000
# worker ghi nhịp 10 s/lần (runs.HEARTBEAT_SECONDS) → 30 s không thấy = coi như đã tắt
WORKER_ALIVE_SECONDS = 30


# ── body ──────────────────────────────────────────────────────────────────────────────────────────────────────

class RunRequest(BaseModel):
    """Body xếp hàng một lần chạy các bước pipeline."""
    stages: list[str] = Field(min_length=1, description=f"các bước trong {STAGES}")
    airlines: list[str] = Field(default_factory=list, description="rỗng = mọi hãng có adapter (VN, VJ)")
    categories: list[str] = Field(default_factory=list, description="rỗng = mặc định của từng bước")
    url_ids: Optional[list[int]] = Field(default=None, description="chỉ xử lý các crawler_urls.id này")
    force: bool = False
    include_review: bool = False

    @field_validator("stages")
    @classmethod
    def _known_stages(cls, stages: list[str]) -> list[str]:
        """Kiểm tra tên bước và sắp theo thứ tự chạy."""
        unknown = sorted(set(stages) - set(STAGES))
        if unknown:
            raise ValueError(f"bước không hợp lệ: {unknown} (có: {STAGES})")
        return [stage for stage in STAGES if stage in stages]       # theo thứ tự chạy

    @field_validator("airlines")
    @classmethod
    def _known_airlines(cls, airlines: list[str]) -> list[str]:
        """Kiểm tra mã hãng."""
        return _validate_airlines(airlines)

    @field_validator("categories")
    @classmethod
    def _known_categories(cls, categories: list[str]) -> list[str]:
        """Kiểm tra loại trang."""
        unknown = sorted(set(categories) - set(CATEGORY_LABEL))
        if unknown:
            raise ValueError(f"category không hợp lệ: {unknown} (có: {sorted(CATEGORY_LABEL)})")
        return categories


class PromoRequest(BaseModel):
    """Body xếp hàng một lần đồng bộ khuyến mãi."""
    airlines: list[str] = Field(default_factory=list, description="rỗng = mọi hãng có adapter (VN, VJ)")

    @field_validator("airlines")
    @classmethod
    def _known_airlines(cls, airlines: list[str]) -> list[str]:
        """Kiểm tra mã hãng."""
        return _validate_airlines(airlines)


def _validate_airlines(airlines: list[str]) -> list[str]:
    """Viết hoa mã hãng, báo lỗi nếu hãng không có adapter."""
    upper = [code.upper() for code in airlines]
    unknown = sorted(set(upper) - set(DEFAULT_AIRLINES))
    if unknown:
        raise ValueError(f"hãng không hợp lệ: {unknown} (có: {list(DEFAULT_AIRLINES)})")
    return upper


# ── xếp hàng / huỷ ────────────────────────────────────────────────────────────────────────────────────────────

@router.post("/runs", status_code=status.HTTP_201_CREATED)
def enqueue_stages(body: RunRequest, db: DB, user: AdminUser):
    """Xếp hàng một lần chạy các bước pipeline cho worker."""
    params = runs.RunParams(kind="stages", stages=body.stages,
                                 airlines=body.airlines or list(DEFAULT_AIRLINES),
                                 categories=body.categories or None, url_ids=body.url_ids or None,
                                 force=body.force, include_review=body.include_review)
    return enqueue_or_409(db, user, params)


@router.post("/runs/promo", status_code=status.HTTP_201_CREATED)
def enqueue_promo(body: PromoRequest, db: DB, user: AdminUser):
    """Xếp hàng một lần đồng bộ khuyến mãi cho worker."""
    params = runs.RunParams(kind="promo", stages=list(PROMO_STAGES),
                                 airlines=body.airlines or list(DEFAULT_AIRLINES))
    return enqueue_or_409(db, user, params)


@router.post("/runs/{run_id}/cancel")
def cancel_run(run_id: str, db: DB, user: AdminUser):
    """Yêu cầu huỷ lần chạy đang xếp hàng hoặc đang chạy."""
    run = runs.request_cancel(db, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không có lần chạy này")
    if run.status not in (RunStatus.CANCELLED, RunStatus.RUNNING):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Lần chạy đã kết thúc ({run.status}), không huỷ được")
    audit(db, user.id, "pipeline.cancel", target=run_id, status=run.status)
    return _run_summary(run)


def enqueue_or_409(db: Session, user: User, params: runs.RunParams, action: str = "pipeline.run",
                   target: str | None = None) -> dict:
    """Xếp hàng 1 run + ghi audit; đang có run khác → HTTP 409. Dùng chung với routes/admin/kb.py."""
    try:
        run = runs.enqueue_run(db, params, user.id)
    except runs.RunBusyError as busy:
        raise HTTPException(status.HTTP_409_CONFLICT, {
            "message": "Đang có lần chạy khác — đợi xong hoặc huỷ trước",
            "run_id": busy.active_id, "status": busy.active_status}) from busy
    audit(db, user.id, action, target=target or run.id, run_id=run.id, **run.params)
    return _run_summary(run)


# ── xem ───────────────────────────────────────────────────────────────────────────────────────────────────────

@router.get("/runs")
def list_runs(db: DB, status_filter: Annotated[Optional[str], Query(alias="status")] = None,
              limit: Annotated[int, Query(ge=1, le=RUNS_MAX_LIMIT)] = RUNS_DEFAULT_LIMIT):
    """Các lần chạy gần nhất kèm email người yêu cầu."""
    query = select(PipelineRun).order_by(PipelineRun.started_at.desc()).limit(limit)
    if status_filter:
        query = query.where(PipelineRun.status == status_filter)
    runs = db.exec(query).all()
    emails = _requester_emails(db, runs)
    return {"items": [{**_run_summary(run), "llm_tokens_used": run.llm_tokens_used,
                       "requester_email": emails.get(run.requested_by)} for run in runs]}


@router.get("/runs/{run_id}")
def get_run(run_id: str, db: DB):
    """Chi tiết một lần chạy: số liệu từng bước, token, chi phí."""
    run = _get_run_or_404(db, run_id)
    requester = db.get(User, run.requested_by) if run.requested_by else None
    return {**_run_summary(run),
            "stage_stats": run.stage_stats,
            "llm_tokens_used": run.llm_tokens_used,
            "llm_cost_usd": run.llm_cost_usd,
            "urls_crawled": run.urls_crawled,
            "urls_ingested": run.urls_ingested,
            "error_message": run.error_message,
            "requester": {"id": str(requester.id), "email": requester.email} if requester else None}


@router.get("/runs/{run_id}/events")
def list_events(run_id: str, db: DB, after_id: Annotated[int, Query(ge=0)] = 0,
                limit: Annotated[int, Query(ge=1, le=EVENTS_MAX_LIMIT)] = EVENTS_DEFAULT_LIMIT):
    """Log của lần chạy, cũ → mới. Trang admin hỏi lặp lại với after_id = id event cuối đã nhận."""
    _get_run_or_404(db, run_id)
    query = (select(PipelineEvent).where(PipelineEvent.run_id == run_id).where(PipelineEvent.id > after_id)
             .order_by(PipelineEvent.id).limit(limit))
    items = [_event_json(event) for event in db.exec(query).all()]
    return {"items": items, "last_id": items[-1]["id"] if items else after_id}


@router.get("/report")
def get_report(db: DB):
    """Số liệu trạng thái kho tri thức (report.build_report)."""
    report = build_report(db)
    return {
        "rows": [{"category": category, "status": run_status, "skip_reason": reason, "count": count}
                 for category, run_status, reason, count in report.rows],
        "n_chunks": report.n_chunks,
        "n_indexed": report.n_indexed,
        "tokens": report.tokens,
        "needs_review": [{"url": url, "validation": validation} for url, validation in report.needs_review],
        "errors": [{"url": url, "stage": stage, "message": message} for url, stage, message in report.errors],
    }


@router.get("/worker/status")
def worker_status(db: DB):
    """Worker còn sống không và đang chạy lần nào."""
    worker = runs.latest_worker(db)
    if worker is None:
        return {"alive": False, "last_heartbeat": None, "worker_id": None, "current_run": None}
    current = db.get(PipelineRun, worker.current_run_id) if worker.current_run_id else None
    return {"alive": _worker_alive(worker),
            "last_heartbeat": worker.heartbeat_at,
            "worker_id": worker.id,
            "current_run": _run_summary(current) if current else None}


# ── phụ ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _get_run_or_404(db: Session, run_id: str) -> PipelineRun:
    """Lấy lần chạy theo id hoặc trả 404."""
    run = db.get(PipelineRun, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không có lần chạy này")
    return run


def _run_summary(run: PipelineRun) -> dict:
    """Các trường tóm tắt của một lần chạy."""
    return {"id": run.id, "pipeline_type": run.pipeline_type, "status": run.status, "params": run.params,
            "progress": run.progress, "cancel_requested": run.cancel_requested,
            "queued_at": run.queued_at, "started_at": run.started_at, "finished_at": run.finished_at,
            "heartbeat_at": run.heartbeat_at,
            "requested_by": str(run.requested_by) if isinstance(run.requested_by, uuid.UUID) else None}


def _requester_emails(db: Session, runs: list[PipelineRun]) -> dict:
    """users.id → email cho bảng lịch sử (1 truy vấn cho cả trang, không 1 truy vấn / dòng)."""
    user_ids = {run.requested_by for run in runs if run.requested_by}
    if not user_ids:
        return {}
    return {user.id: user.email for user in db.exec(select(User).where(User.id.in_(user_ids))).all()}


def _event_json(event: PipelineEvent) -> dict:
    """Một dòng log của lần chạy dạng JSON."""
    return {"id": event.id, "ts": event.ts, "level": event.level, "stage": event.stage,
            "message": event.message, "data": event.data}


def _worker_alive(worker: PipelineWorker) -> bool:
    """Worker chưa dừng và còn heartbeat gần đây."""
    if worker.stopped_at is not None:
        return False
    return _as_utc(worker.heartbeat_at) >= utc_now() - timedelta(seconds=WORKER_ALIVE_SECONDS)


def _as_utc(moment: datetime) -> datetime:
    """Cột TIMESTAMPTZ trả giờ có múi; phòng driver trả giờ không múi (coi là UTC) để so sánh không lỗi."""
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
