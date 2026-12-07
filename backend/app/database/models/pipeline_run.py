"""
Bảng lần chạy pipeline kho tri thức + hàng đợi chạy nền từ admin.

- pipeline_runs: 1 dòng / lần chạy admin xếp hàng. Cũng là HÀNG ĐỢI: worker
  (`python -m app.services.data_pipeline worker`) lấy dòng `queued` cũ nhất.
- pipeline_events: log INFO+ của lần chạy (thay cho file log — xem trên trang admin).
- pipeline_workers: nhịp sống của worker (trang admin hỏi worker còn chạy không).

Không có Alembic: cột mới của pipeline_runs thêm bằng `schema_patches.ensure_pipeline_schema` (ADD COLUMN IF NOT EXISTS).
"""
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Column, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP
from sqlmodel import Field, SQLModel


def utc_now() -> datetime:
    """Thời điểm hiện tại theo UTC."""
    return datetime.now(timezone.utc)


class RunStatus:
    """Trạng thái lần chạy. Giữ chuỗi chữ thường đã có trong DB ("running", "completed"…) → dòng cũ vẫn đúng nghĩa."""
    QUEUED = "queued"                # admin đã xếp hàng, chờ worker
    RUNNING = "running"
    DONE = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"          # admin bấm huỷ
    INTERRUPTED = "interrupted"      # Ctrl+C ở terminal của worker

    ACTIVE = (QUEUED, RUNNING)
    FINISHED = (DONE, FAILED, CANCELLED, INTERRUPTED)


class PipelineRun(SQLModel, table=True):
    """Một lần chạy pipeline, đồng thời là một mục trong hàng đợi của worker."""
    __tablename__ = "pipeline_runs"
    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    pipeline_type: str
    status: str
    started_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(TIMESTAMP(timezone=True), nullable=False)
    )
    finished_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(TIMESTAMP(timezone=True), nullable=True)
    )
    urls_discovered: int = Field(default=0)
    urls_crawled: int = Field(default=0)
    urls_ingested: int = Field(default=0)
    llm_tokens_used: int = Field(default=0)
    llm_cost_usd: float = Field(default=0.0)
    stage_stats: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False, server_default="{}"))
    error_message: Optional[str] = Field(default=None, sa_column=Column(Text))
    # ── hàng đợi chạy nền (admin) ──
    requested_by: Optional[uuid.UUID] = Field(default=None)      # users.id; None = dòng cũ chạy từ CLI (đã bỏ)
    # stages, airlines, categories, url_ids, force, include_review… — đủ để dựng lại PipelineOptions
    params: Optional[dict] = Field(default=None, sa_column=Column(JSONB, nullable=True))
    cancel_requested: bool = Field(default=False, sa_column_kwargs={"server_default": "false"})
    progress: Optional[dict] = Field(default=None, sa_column=Column(JSONB, nullable=True))   # {stage, done, total}
    queued_at: Optional[datetime] = Field(default=None, sa_column=Column(TIMESTAMP(timezone=True), nullable=True))
    heartbeat_at: Optional[datetime] = Field(default=None, sa_column=Column(TIMESTAMP(timezone=True), nullable=True))


class PipelineEvent(SQLModel, table=True):
    """Một dòng log của lần chạy pipeline, hiển thị trên trang admin."""
    __tablename__ = "pipeline_events"
    __table_args__ = (Index("ix_pipeline_events_run_id_id", "run_id", "id"),)   # đọc tiếp "sau id X" của 1 run
    id: Optional[int] = Field(default=None, primary_key=True)
    run_id: str = Field(sa_column=Column(String, ForeignKey("pipeline_runs.id", ondelete="CASCADE"), nullable=False))
    ts: datetime = Field(default_factory=utc_now, sa_column=Column(TIMESTAMP(timezone=True), nullable=False))
    level: str
    stage: Optional[str] = None
    message: str = Field(sa_column=Column(Text, nullable=False))
    data: Optional[dict] = Field(default=None, sa_column=Column(JSONB, nullable=True))


class PipelineWorker(SQLModel, table=True):
    """Tiến trình worker đang hoặc đã chạy, kèm nhịp heartbeat."""
    __tablename__ = "pipeline_workers"
    id: str = Field(primary_key=True)                            # "<máy>:<pid>"
    started_at: datetime = Field(default_factory=utc_now, sa_column=Column(TIMESTAMP(timezone=True), nullable=False))
    heartbeat_at: datetime = Field(default_factory=utc_now, sa_column=Column(TIMESTAMP(timezone=True), nullable=False))
    current_run_id: Optional[str] = Field(default=None, foreign_key="pipeline_runs.id", ondelete="SET NULL")
    stopped_at: Optional[datetime] = Field(default=None, sa_column=Column(TIMESTAMP(timezone=True), nullable=True))
