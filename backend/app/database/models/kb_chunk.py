"""
kb_chunks — bản sao trong Postgres của mọi chunk đã nạp vào Qdrant (id = point id).

Dùng để: tra nội dung chunk từ trace RAG (chat_turn_logs.retrieved.chunk_id), soát chunk bằng SQL,
embed lại (đổi model / thêm sparse) mà không phải chạy lại LLM.
"""
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import TIMESTAMP, Column, ForeignKey, Integer, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel


def utc_now() -> datetime:
    """Thời điểm hiện tại theo UTC."""
    return datetime.now(timezone.utc)


class KbChunk(SQLModel, table=True):
    """Một chunk của kho tri thức, trùng id với point trong Qdrant."""
    __tablename__ = "kb_chunks"
    __table_args__ = (UniqueConstraint("url_id", "chunk_index", name="uq_kb_chunks_url_idx"),)

    id: uuid.UUID = Field(primary_key=True)                       # = Qdrant point id (uuid5)
    url_id: int = Field(sa_column=Column(Integer, ForeignKey("crawler_urls.id", ondelete="CASCADE"),
                                         nullable=False, index=True))
    airline: str = Field(max_length=10, index=True)
    category: str = Field(max_length=30, index=True)
    chunk_index: int
    section_path: Optional[str] = Field(default=None, sa_column=Column(Text))
    text: str = Field(sa_column=Column(Text, nullable=False))            # trả cho LLM
    parent_text: Optional[str] = Field(default=None, sa_column=Column(Text))  # cả section (khi chunk là 1 phần)
    embed_text: str = Field(sa_column=Column(Text, nullable=False))      # text + tiền tố ngữ cảnh → embed
    meta: dict = Field(default_factory=dict, sa_column=Column("metadata", JSONB, nullable=False))
    token_count: int = 0
    valid_until: Optional[str] = Field(default=None, max_length=10, index=True)  # YYYY-MM-DD, None = không hạn
    embed_model: Optional[str] = Field(default=None, max_length=100)
    indexed_at: Optional[datetime] = Field(default=None, sa_column=Column(TIMESTAMP(timezone=True)))
    created_at: datetime = Field(default_factory=utc_now, sa_column=Column(TIMESTAMP(timezone=True), nullable=False))