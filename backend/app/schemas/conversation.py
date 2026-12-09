"""Schema hội thoại trả về cho client và body đổi tiêu đề."""
from pydantic import BaseModel, Field
from sqlmodel import SQLModel
from uuid import UUID
from datetime import datetime
from typing import Optional, Dict, Any

class ConversationRead(SQLModel):
    """Thông tin hội thoại trả về cho client."""
    id: UUID
    user_id: Optional[UUID]
    title: str
    state_json: Dict[str, Any]
    status: str
    created_at: datetime
    updated_at: datetime
    is_active: bool

class GuestConversationLookup(BaseModel):
    """Body tra hội thoại khách: id trình duyệt khách đã lưu (localStorage)."""
    ids: list[UUID] = Field(default_factory=list, max_length=100)

class GuestConversationClaim(BaseModel):
    """Kết quả chuyển hội thoại khách vào tài khoản: id đã chuyển."""
    claimed: list[UUID]

class ConversationTitleUpdate(BaseModel):
    """Body đổi tiêu đề hội thoại."""
    title: str