"""
crawler_urls — danh sách URL đã chốt + loại trang (category), nạp từ data/kb/crawl/final_urls_{HÃNG}.jsonl.

1 dòng / URL (UNIQUE url). Trang bị loại vẫn giữ lại với is_active=false (category = exclude / review, hoặc không còn trong danh sách).
"""
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import TIMESTAMP, Column, String, Text, UniqueConstraint
from sqlmodel import Field, Relationship, SQLModel

if TYPE_CHECKING:
    from .airline import Airline
    from .crawler_staging import CrawlerStaging


def utc_now() -> datetime:
    """Thời điểm hiện tại theo UTC."""
    return datetime.now(timezone.utc)


class CrawlerUrl(SQLModel, table=True):
    """Một URL nguồn của kho tri thức cùng loại trang và trạng thái bật / tắt."""
    __tablename__ = "crawler_urls"
    __table_args__ = (UniqueConstraint("url", name="uq_crawler_urls_url"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    airline_id: int = Field(foreign_key="airlines.id", index=True)
    url: str = Field(sa_column=Column(String(1000), nullable=False))
    kind: str = Field(default="page", max_length=20)                 # page | document | inline (khuyến mãi lấy từ JSON)
    category: str = Field(default="policy", max_length=30, index=True)   # UrlCategory
    title: Optional[str] = Field(default=None, sa_column=Column(Text))
    is_active: bool = Field(default=True, index=True)
    tier: Optional[int] = Field(default=None)                        # tầng ưu tiên (config.CATEGORY_PRIORITY); khuyến mãi: None
    orphan: bool = Field(default=False, sa_column_kwargs={"server_default": "false"})   # không trang nào dẫn link tới
    source: Optional[str] = Field(default=None, max_length=20)       # discover | old | manual

    last_crawled_at: Optional[datetime] = Field(default=None, sa_column=Column(TIMESTAMP(timezone=True)))
    created_at: datetime = Field(default_factory=utc_now, sa_column=Column(TIMESTAMP(timezone=True), nullable=False))
    updated_at: datetime = Field(default_factory=utc_now, sa_column=Column(TIMESTAMP(timezone=True), nullable=False))

    airline: Optional["Airline"] = Relationship(back_populates="crawler_urls")
    staging: Optional["CrawlerStaging"] = Relationship(
        back_populates="url_obj", sa_relationship_kwargs={"uselist": False, "foreign_keys": "[CrawlerStaging.url_id]"})