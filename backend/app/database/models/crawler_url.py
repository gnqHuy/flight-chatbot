from sqlmodel import SQLModel, Field, Relationship
from sqlalchemy import TIMESTAMP, Column, String, Enum as SaEnum
from typing import Optional
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import TIMESTAMP, Column, String, Text, UniqueConstraint
from sqlmodel import Field, Relationship, SQLModel

if TYPE_CHECKING:
    from .airline import Airline
    from .crawler_staging import CrawlerStaging


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class CrawlerUrl(SQLModel, table=True):
    __tablename__ = "crawler_urls"
    __table_args__ = (UniqueConstraint("url", name="uq_crawler_urls_url"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    airline_id: int = Field(foreign_key="airlines.id", index=True)
    url: str = Field(sa_column=Column(String(1000), nullable=False))
    kind: str = Field(default="page", max_length=20)                 # page | document
    tier: str = Field(default="policy", max_length=30, index=True)   # UrlTier
    tier_rule: Optional[str] = Field(default=None, max_length=100)   # luật đã xếp tầng (để soát)
    category: Optional[str] = Field(default=None, max_length=50)     # nhãn LLM lúc crawl
    title: Optional[str] = Field(default=None, sa_column=Column(Text))
    is_active: bool = Field(default=True, index=True)

    last_crawled_at: Optional[datetime] = Field(default=None, sa_column=Column(TIMESTAMP(timezone=True)))
    created_at: datetime = Field(default_factory=utc_now, sa_column=Column(TIMESTAMP(timezone=True), nullable=False))
    updated_at: datetime = Field(default_factory=utc_now, sa_column=Column(TIMESTAMP(timezone=True), nullable=False))

    airline: Optional["Airline"] = Relationship(back_populates="crawler_urls")
    staging: Optional["CrawlerStaging"] = Relationship(
        back_populates="url_obj", sa_relationship_kwargs={"uselist": False, "foreign_keys": "[CrawlerStaging.url_id]"})
