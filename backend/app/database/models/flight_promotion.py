"""
flight_promotions — dữ liệu CÓ CẤU TRÚC của khuyến mãi (trích cùng lúc LLM format trang category=promotion).

Tìm kiếm ngữ nghĩa đi qua Qdrant (chung collection, category=promotion). Bảng này dùng cho lọc CHÍNH XÁC:
promo_injector (gợi ý khuyến mãi khớp hãng + chặng + ngày bay của kết quả tìm vé) và danh sách trên admin.
"""
import uuid
from datetime import date, datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import TIMESTAMP, Column, Date, ForeignKey, Integer, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Relationship, SQLModel

if TYPE_CHECKING:
    from .airline import Airline


def utc_now() -> datetime:
    """Thời điểm hiện tại theo UTC."""
    return datetime.now(timezone.utc)


class FlightPromotion(SQLModel, table=True):
    """Một chương trình khuyến mãi của hãng, gắn với trang nguồn."""
    __tablename__ = "flight_promotions"

    id: Optional[int] = Field(default=None, primary_key=True)
    airline_id: int = Field(foreign_key="airlines.id", index=True)
    url_id: int = Field(sa_column=Column(Integer, ForeignKey("crawler_urls.id", ondelete="CASCADE"),
                                         unique=True, nullable=False))
    url: str = Field(sa_column=Column(Text, nullable=False))

    promo_name: str = Field(sa_column=Column(Text, nullable=False))
    promo_code: Optional[str] = Field(default=None, max_length=50, index=True)
    booking_start_date: Optional[date] = Field(default=None, sa_column=Column(Date))
    booking_end_date: Optional[date] = Field(default=None, sa_column=Column(Date, index=True))
    travel_start_date: Optional[date] = Field(default=None, sa_column=Column(Date))
    travel_end_date: Optional[date] = Field(default=None, sa_column=Column(Date, index=True))

    scope: str = Field(default="unknown", max_length=20)                 # domestic|international|both|unknown
    routes: list = Field(default_factory=list, sa_column=Column(JSONB, nullable=False))  # [{"from":"HAN","to":"DAD"}]
    markets: list = Field(default_factory=list, sa_column=Column(JSONB, nullable=False)) # ["Hàn Quốc", ...]
    fare_classes: list = Field(default_factory=list, sa_column=Column(JSONB, nullable=False))
    discount_text: Optional[str] = Field(default=None, sa_column=Column(Text))
    description: str = Field(default="", sa_column=Column(Text, nullable=False))
    conditions: str = Field(default="", sa_column=Column(Text, nullable=False))

    # ── admin sửa tay ── manual_overrides: {trường: giá trị admin nhập}; chạy chunk / promo KHÔNG ghi đè các trường
    # này (xem data_pipeline/promo/sync.py). hidden: chatbot bỏ qua (node khuyến mãi, promo_injector, Qdrant).
    manual_overrides: dict = Field(default_factory=dict,
                                   sa_column=Column(JSONB, nullable=False, server_default="{}"))
    hidden: bool = Field(default=False, sa_column_kwargs={"server_default": "false"})
    edited_by: Optional[uuid.UUID] = Field(default=None)          # users.id
    edited_at: Optional[datetime] = Field(default=None, sa_column=Column(TIMESTAMP(timezone=True)))

    created_at: datetime = Field(default_factory=utc_now, sa_column=Column(TIMESTAMP(timezone=True), nullable=False))
    updated_at: datetime = Field(default_factory=utc_now, sa_column=Column(TIMESTAMP(timezone=True), nullable=False))

    airline: Optional["Airline"] = Relationship(back_populates="promotions")