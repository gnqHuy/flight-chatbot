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
    """Thời điểm hiện tại theo UTC."""
    return datetime.now(timezone.utc)


def _ts(index: bool = False) -> Any:
    """Cột thời điểm có múi giờ, mặc định là lúc tạo dòng."""
    return Field(default_factory=_now, sa_column=Column(DateTime(timezone=True), nullable=False, index=index))


def _json(default=list) -> Any:
    """Cột JSONB không null với giá trị mặc định."""
    return Field(default_factory=default, sa_column=Column(JSONB, nullable=False))


# ── Tab 1, 2, 3: log mỗi lượt chat ────────────────────────────────────────────

class ChatTurnLog(SQLModel, table=True):
    """Nhật ký từng lượt chat: intent, hãng, độ trễ, chi phí, trace các node."""
    __tablename__ = "chat_turn_logs"
    __table_args__ = (
        Index("ix_turn_logs_created_outcome", "created_at", "outcome"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    # khoá ngoại (thêm 04/12/2026 — trước đó chỉ có index, ERD không thấy liên kết). Xoá cuộc chat hiện là xoá MỀM
    # (is_active = False) → CASCADE / SET NULL chỉ tác dụng khi xoá cứng / dọn dữ liệu
    message_id: Optional[uuid.UUID] = Field(default=None, index=True, foreign_key="messages.id",
                                            ondelete="SET NULL")                   # tin nhắn trả lời của bot
    conversation_id: uuid.UUID = Field(index=True, foreign_key="conversations.id", ondelete="CASCADE")
    user_id: Optional[uuid.UUID] = Field(default=None, index=True, foreign_key="users.id", ondelete="SET NULL")
    created_at: datetime = _ts(index=True)

    user_message: str = Field(sa_column=Column(Text, nullable=False))
    response_text: str = Field(default="", sa_column=Column(Text, nullable=False))
    intents: list = _json()                 # ["policy_question", "promo_search"]
    airlines: list = _json()                # ["VJ"]
    filters_before: dict = _json(dict)
    filters_after: dict = _json(dict)
    # [{"node","start_ms","end_ms","error"; extract_intent: "prompt_version", "extract_provider_used", "latency_ms",
    #   "extract_output" (task JSON model trả), "dropped_compare_flights" (nếu có)}]
    node_spans: list = _json()
    retrieved: list = _json()               # [{"node","chunk_id","airline","section","dense","rerank","used","url"}]
    final_context: str = Field(default="", sa_column=Column(Text, nullable=False))

    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    outcome: str = Field(default="ok", index=True)     # TurnOutcome
    error: Optional[str] = Field(default=None, sa_column=Column(Text))


class MessageFeedback(SQLModel, table=True):
    """Đánh giá 👍 / 👎 của người dùng cho một tin nhắn bot."""
    __tablename__ = "message_feedback"
    __table_args__ = (UniqueConstraint("message_id", "user_id", name="uq_feedback_message_user"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    message_id: uuid.UUID = Field(index=True, foreign_key="messages.id", ondelete="CASCADE")
    user_id: uuid.UUID = Field(index=True, foreign_key="users.id", ondelete="CASCADE")
    rating: int                                   # +1 / -1
    comment: Optional[str] = Field(default=None, sa_column=Column(Text))
    created_at: datetime = _ts(index=True)


# ── Tab 8: nhật ký thao tác ───────────────────────────────────────────────────

class AuditLog(SQLModel, table=True):
    """Nhật ký thao tác của admin."""
    __tablename__ = "audit_logs"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    # không CASCADE: nhật ký thao tác phải còn khi user bị xoá → chặn xoá cứng user còn nhật ký
    user_id: uuid.UUID = Field(index=True, foreign_key="users.id")
    action: str = Field(index=True)          # "staging.approve", "pipeline.run", "promotion.update", "pii.reveal"
    target: Optional[str] = None             # id / url bị tác động
    detail: dict = _json(dict)
    created_at: datetime = _ts(index=True)
