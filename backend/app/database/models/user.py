"""Bảng users: tài khoản người dùng."""
from sqlmodel import SQLModel, Field, Relationship
from uuid import UUID, uuid4
from datetime import datetime, timezone
from typing import List, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from app.database.models.conversation import Conversation

class User(SQLModel, table=True):
    """Một tài khoản người dùng kèm vai trò."""
    __tablename__ = "users"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    email: str = Field(unique=True, index=True, max_length=255)
    full_name: str | None = Field(default=None, max_length=255)
    hashed_password: str
    is_active: bool = Field(default=True)
    role: str = Field(default="user", index=True, max_length=20)   # "user" | "admin" (app.core.admin_enums.UserRole)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    conversations: List["Conversation"] = Relationship(back_populates="user")