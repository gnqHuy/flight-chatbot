"""Schema người dùng kiểu cũ (có trường name) — không còn được import."""
from sqlmodel import SQLModel
from uuid import UUID
from datetime import datetime

class UserCreate(SQLModel):
    """Dữ liệu tạo người dùng (kiểu cũ)."""
    name: str
    email: str
    password: str

class UserRead(SQLModel):
    """Người dùng trả về (kiểu cũ)."""
    id: UUID
    name: str
    email: str
    created_at: datetime
