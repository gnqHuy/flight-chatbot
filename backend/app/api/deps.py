"""Dependency xác thực: lấy người dùng từ JWT (bắt buộc hoặc tuỳ chọn)."""
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import jwt, JWTError
from sqlmodel import Session
from uuid import UUID

from app.core.security import SECRET_KEY, ALGORITHM
from app.database.database import get_session
from app.repositories.user_repo import UserRepository
from app.database.models.user import User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")
oauth2_scheme_optional = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)

def get_current_user(
    token: str = Depends(oauth2_scheme),
    session: Session = Depends(get_session)
) -> User:
    """Người dùng của JWT; token sai hoặc thiếu → 401."""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id: str = payload.get("sub")
        if user_id is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    user_repo = UserRepository(session)
    user = user_repo.get_by_id(UUID(user_id))
    
    if user is None:
        raise credentials_exception
        
    return user


def get_optional_user(
    token: str | None = Depends(oauth2_scheme_optional),
    session: Session = Depends(get_session)
) -> User | None:
    """Người dùng của JWT nếu có token hợp lệ, ngược lại None (khách chưa đăng nhập)."""
    if not token:
        return None
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id: str | None = payload.get("sub")
        if user_id is None:
            return None
        return UserRepository(session).get_by_id(UUID(user_id))
    except (JWTError, ValueError):
        return None