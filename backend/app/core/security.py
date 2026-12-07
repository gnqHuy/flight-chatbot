"""Băm / kiểm tra mật khẩu và tạo JWT đăng nhập."""
from datetime import UTC, datetime, timedelta
from time import timezone
from typing import Any
from jose import jwt
from passlib.context import CryptContext
from app.core.config import ACCESS_TOKEN_EXPIRE_MINUTES, ALGORITHM, SECRET_KEY

pwd_context = CryptContext(schemes=["argon2"], deprecated="auto")

def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Kiểm tra mật khẩu người dùng nhập với bản băm đã lưu."""
    return pwd_context.verify(plain_password, hashed_password)

def get_password_hash(password: str) -> str:
    """Băm mật khẩu bằng argon2 trước khi lưu."""
    return pwd_context.hash(password)

def create_access_token(subject: str | Any) -> str:
    """Tạo JWT có hạn dùng cho người dùng đã đăng nhập."""
    expire = datetime.now(UTC) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode = {"exp": expire, "sub": str(subject)}
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt