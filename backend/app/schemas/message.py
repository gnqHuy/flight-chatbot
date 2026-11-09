from typing import Optional
from pydantic import BaseModel, Field
from sqlmodel import SQLModel
from uuid import UUID
from datetime import datetime

from app.core.enums import ChatRole

class MessageCreate(SQLModel):
    conversation_id: UUID
    role: ChatRole = Field(index=True)
    content: str

class MessageRead(SQLModel):
    id: UUID
    conversation_id: UUID
    role: ChatRole = Field(index=True)
    content: str
    created_at: datetime
    action: dict | None = None
    my_feedback: int | None = None      # +1 / -1 / None — chỉ có ở tin nhắn của bot


class FeedbackBody(BaseModel):
    rating: int = Field(..., description="1 = 👍, -1 = 👎")
    comment: Optional[str] = Field(default=None, max_length=1000)

class UIContext(BaseModel):
    active_search_id: Optional[str] = None

class MessageCreateBody(BaseModel):
    message: str
    ui_context: Optional[UIContext] = None