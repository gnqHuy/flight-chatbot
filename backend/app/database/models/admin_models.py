"""
app/database/models/admin_models.py — các bảng mới cho trang admin.
"""
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import Column, DateTime, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ts(index: bool = False) -> Any:
    return Field(default_factory=_now, sa_column=Column(DateTime(timezone=True), nullable=False, index=index))


def _json(default=list) -> Any:
    return Field(default_factory=default, sa_column=Column(JSONB, nullable=False))


# ── Tab 1, 2, 3: log mỗi lượt chat ────────────────────────────────────────────

class ChatTurnLog(SQLModel, table=True):
    __tablename__ = "chat_turn_logs"
    __table_args__ = (
        Index("ix_turn_logs_created_outcome", "created_at", "outcome"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    message_id: Optional[uuid.UUID] = Field(default=None, index=True)       # tin nhắn trả lời của bot
    conversation_id: uuid.UUID = Field(index=True)
    user_id: Optional[uuid.UUID] = Field(default=None, index=True)
    created_at: datetime = _ts(index=True)

    user_message: str = Field(sa_column=Column(Text, nullable=False))
    response_text: str = Field(default="", sa_column=Column(Text, nullable=False))
    intents: list = _json()                 # ["policy_question", "promo_search"]
    airlines: list = _json()                # ["VJ"]
    filters_before: dict = _json(dict)
    filters_after: dict = _json(dict)
    node_spans: list = _json()              # [{"node","start_ms","end_ms","error"}]
    retrieved: list = _json()               # [{"node","chunk_id","airline","section","dense","rerank","used","url"}]
    final_context: str = Field(default="", sa_column=Column(Text, nullable=False))

    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    outcome: str = Field(default="ok", index=True)     # TurnOutcome
    error: Optional[str] = Field(default=None, sa_column=Column(Text))


class MessageFeedback(SQLModel, table=True):
    __tablename__ = "message_feedback"
    __table_args__ = (UniqueConstraint("message_id", "user_id", name="uq_feedback_message_user"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    message_id: uuid.UUID = Field(index=True)
    user_id: uuid.UUID = Field(index=True)
    rating: int                                   # +1 / -1
    comment: Optional[str] = Field(default=None, sa_column=Column(Text))
    created_at: datetime = _ts(index=True)


# ── Tab 3: lỗ hổng tri thức ───────────────────────────────────────────────────

class KnowledgeGap(SQLModel, table=True):
    __tablename__ = "knowledge_gaps"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    label: str                                    # tên cụm do LLM đặt
    airline: Optional[str] = Field(default=None, index=True)
    category: Optional[str] = Field(default=None, index=True)
    size: int = 0
    status: str = Field(default="new", index=True)   # GapStatus
    example_turn_ids: list = _json()
    note: Optional[str] = Field(default=None, sa_column=Column(Text))
    created_at: datetime = _ts()
    updated_at: datetime = _ts(index=True)


# ── Tab 4, 5: phiên bản nội dung + kiểm duyệt ─────────────────────────────────

class ContentVersion(SQLModel, table=True):
    __tablename__ = "content_versions"
    __table_args__ = (UniqueConstraint("source_url", "version", name="uq_content_url_version"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    source_url: str = Field(index=True)
    airline: str = Field(index=True)
    category: Optional[str] = Field(default=None, index=True)
    version: int = 1
    content_hash: str = Field(index=True)
    markdown: str = Field(sa_column=Column(Text, nullable=False))
    diff_summary: Optional[str] = Field(default=None, sa_column=Column(Text))   # "Hành lý Eco: 7kg → 10kg"
    lines_added: int = 0
    lines_removed: int = 0
    review_status: str = Field(default="pending", index=True)                   # ReviewStatus
    reviewed_by: Optional[uuid.UUID] = None
    reviewed_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    is_live: bool = Field(default=False, index=True)       # bản đang nằm trong vector DB
    crawled_at: datetime = _ts(index=True)


# ── Tab 6: đánh giá ───────────────────────────────────────────────────────────

class EvalCase(SQLModel, table=True):
    __tablename__ = "eval_cases"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    question: str = Field(sa_column=Column(Text, nullable=False))
    airline: Optional[str] = Field(default=None, index=True)
    category: Optional[str] = Field(default=None, index=True)
    expected_urls: list = _json()           # URL / chunk_id chứa đáp án đúng
    reference_answer: Optional[str] = Field(default=None, sa_column=Column(Text))
    source: str = "manual"                  # manual | trace | gap | csv | feedback | playground
    # nguồn cụ thể: id message_feedback (source=feedback) → biết feedback nào đã chuyển thành case, chặn tạo trùng
    source_ref: Optional[str] = Field(default=None, index=True)
    is_active: bool = True
    created_at: datetime = _ts()


class EvalRun(SQLModel, table=True):
    __tablename__ = "eval_runs"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    name: str
    config: dict = _json(dict)              # {"embed":"Vietnamese_Embedding","rerank":true,"top_k":6,"commit":"abc123"}
    status: str = "running"                 # running | done | failed
    metrics: dict = _json(dict)             # {"recall@5":..,"mrr@10":..,"judge":..,"latency_ms":..,"cost_usd":..}
    started_at: datetime = _ts(index=True)
    finished_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))


class EvalResult(SQLModel, table=True):
    __tablename__ = "eval_results"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    run_id: uuid.UUID = Field(foreign_key="eval_runs.id", index=True)
    case_id: uuid.UUID = Field(foreign_key="eval_cases.id", index=True)
    answer: str = Field(default="", sa_column=Column(Text, nullable=False))
    retrieved: list = _json()
    hit_rank: Optional[int] = None          # thứ hạng của chunk đúng đầu tiên (None = không có)
    judge: dict = _json(dict)               # {"correct":4,"grounded":5,"complete":3,"reason":"..."}
    latency_ms: int = 0


# ── Tab 8: nhật ký thao tác ───────────────────────────────────────────────────

class AuditLog(SQLModel, table=True):
    __tablename__ = "audit_logs"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(index=True)
    action: str = Field(index=True)          # "staging.approve", "pipeline.run", "promotion.update", "pii.reveal"
    target: Optional[str] = None             # id / url bị tác động
    detail: dict = _json(dict)
    created_at: datetime = _ts(index=True)
