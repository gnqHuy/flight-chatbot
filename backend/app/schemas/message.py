"""Schema tin nhắn, body gửi tin nhắn kèm ngữ cảnh giao diện, và body đánh giá."""
from typing import Optional
from pydantic import BaseModel, Field
from sqlmodel import SQLModel
from uuid import UUID
from datetime import datetime

from app.core.enums import ChatRole, SortPreference

class MessageCreate(SQLModel):
    """Dữ liệu tạo tin nhắn."""
    conversation_id: UUID
    role: ChatRole
    content: str

class MessageRead(SQLModel):
    """Tin nhắn trả về cho client, kèm action giao diện."""
    id: UUID
    conversation_id: UUID
    role: ChatRole
    content: str
    created_at: datetime
    action: dict | None = None
    ui_actions: list | None = None
    my_feedback: int | None = None


class FeedbackBody(BaseModel):
    """Đánh giá 👍 / 👎 cho một tin nhắn."""
    rating: int = Field(..., description="1 = 👍, -1 = 👎")
    comment: Optional[str] = Field(default=None, max_length=1000)

class ActiveFilters(BaseModel):
    """Bộ lọc / sắp xếp đang áp trên panel danh sách vé (chip lọc nhanh, bộ lọc chatbot đã áp). Key vắng = không lọc."""
    max_price: Optional[int] = Field(default=None, ge=0)
    start_hour: Optional[int] = Field(default=None, ge=0, le=23)
    end_hour: Optional[int] = Field(default=None, ge=0, le=23)
    non_stop: Optional[bool] = None
    preferred_airlines: Optional[list[str]] = None
    excluded_airlines: Optional[list[str]] = None
    sort_preference: Optional[SortPreference] = None


class UIContext(BaseModel):
    """Trạng thái giao diện client gửi kèm tin nhắn (panel vé, bộ lọc đang hiển thị)."""
    active_search_id: Optional[str] = None
    # có (kể cả rỗng) = panel vé đang mở → ghi đè bộ lọc hiển thị trong state; None = không có panel → giữ nguyên
    active_filters: Optional[ActiveFilters] = None

class MessageCreateBody(BaseModel):
    """Body gửi tin nhắn mới."""
    message: str
    ui_context: Optional[UIContext] = None