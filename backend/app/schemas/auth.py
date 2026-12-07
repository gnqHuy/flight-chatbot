"""Schema request / response của API đăng ký, đăng nhập."""
from pydantic import BaseModel, EmailStr
from uuid import UUID

class UserCreate(BaseModel):
    """Dữ liệu đăng ký tài khoản."""
    email: EmailStr
    password: str
    full_name: str | None = None

class UserRead(BaseModel):
    """Thông tin người dùng trả về cho client."""
    id: UUID
    email: EmailStr
    full_name: str | None
    is_active: bool
    role: str = "user"

class Token(BaseModel):
    """JWT trả về sau khi đăng nhập."""
    access_token: str
    token_type: str = "bearer"