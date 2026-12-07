"""Bảng crawler_staging: kết quả từng bước pipeline (fetch, extract, format) cho mỗi URL."""
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import TIMESTAMP, Column, Float, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Relationship, SQLModel

if TYPE_CHECKING:
    from .crawler_url import CrawlerUrl


def utc_now() -> datetime:
    """Thời điểm hiện tại theo UTC."""
    return datetime.now(timezone.utc)


def _tz():
    """Cột thời điểm có múi giờ, mặc định null."""
    return Field(default=None, sa_column=Column(TIMESTAMP(timezone=True)))


class CrawlerStaging(SQLModel, table=True):
    """Trạng thái và dữ liệu trung gian của một URL qua các bước pipeline."""
    __tablename__ = "crawler_staging"

    id: Optional[int] = Field(default=None, primary_key=True)
    url_id: int = Field(sa_column=Column(Integer, ForeignKey("crawler_urls.id", ondelete="CASCADE"),
                                         unique=True, nullable=False))
    # lần chạy pipeline ghi dòng này gần nhất (script gọi thẳng bước pipeline truyền run_id None → giữ giá trị cũ)
    pipeline_run_id: Optional[str] = Field(default=None, index=True, max_length=36, foreign_key="pipeline_runs.id",
                                           ondelete="SET NULL")

    status: str = Field(default="FETCHED", max_length=20, index=True)      # StageStatus
    skip_reason: Optional[str] = Field(default=None, max_length=30)        # SkipReason
    error_stage: Optional[str] = Field(default=None, max_length=20)        # fetch|extract|format|chunk|index
    error_message: Optional[str] = Field(default=None, sa_column=Column(Text))

    # ── fetch ──
    http_status: Optional[int] = None
    final_url: Optional[str] = Field(default=None, sa_column=Column(Text))
    fetch_method: Optional[str] = Field(default=None, max_length=10)       # static | browser | pdf
    html_path: Optional[str] = Field(default=None, sa_column=Column(Text))
    fetched_at: Optional[datetime] = _tz()

    # ── extract ──
    extracted_text: Optional[str] = Field(default=None, sa_column=Column(Text))
    # tiêu đề trang của KHO (extract chọn / text tay) — format / chunk đọc cột này; crawler_urls.title chỉ là tiêu đề
    # lúc discover (import ghi đè). Thêm 27/11/2026.
    title: Optional[str] = Field(default=None, sa_column=Column(Text))
    content_hash: Optional[str] = Field(default=None, sa_column=Column(String(64), index=True))
    text_len: Optional[int] = None
    link_density: Optional[float] = Field(default=None, sa_column=Column(Float))
    n_sentences: Optional[int] = None
    n_images: Optional[int] = None
    duplicate_of_url_id: Optional[int] = Field(
        default=None, sa_column=Column(Integer, ForeignKey("crawler_urls.id", ondelete="SET NULL")))
    extracted_at: Optional[datetime] = _tz()

    # ── format (LLM) ──
    formatted: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    format_model: Optional[str] = Field(default=None, max_length=50)
    tokens_used: int = 0
    validation: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    formatted_at: Optional[datetime] = _tz()

    # ── chunk / index ──
    n_chunks: Optional[int] = None
    indexed_at: Optional[datetime] = _tz()

    # ── admin sửa text tay ── locked: fetch / extract KHÔNG ghi đè extracted_text (format → index vẫn chạy)
    locked: bool = Field(default=False, sa_column_kwargs={"server_default": "false"})
    locked_by: Optional[uuid.UUID] = Field(default=None)          # users.id
    locked_at: Optional[datetime] = _tz()

    created_at: datetime = Field(default_factory=utc_now, sa_column=Column(TIMESTAMP(timezone=True), nullable=False))
    updated_at: datetime = Field(default_factory=utc_now, sa_column=Column(TIMESTAMP(timezone=True), nullable=False))

    url_obj: Optional["CrawlerUrl"] = Relationship(
        back_populates="staging", sa_relationship_kwargs={"foreign_keys": "[CrawlerStaging.url_id]"})
