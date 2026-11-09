"""
app/api/permissions.py — phân quyền theo vai trò.

Hai vai trò: user, admin. Dùng:
    router = APIRouter(prefix="/admin", dependencies=[Depends(require_role(UserRole.ADMIN))])
    def handler(user: AdminUser): ...

Cần cột `role` trên model User (xem hướng dẫn). Thiếu cột → coi như "user".
"""
from typing import Annotated

from fastapi import Depends, HTTPException, status

from app.api.deps import get_current_user
from app.core.admin_enums import UserRole
from app.database.models.user import User


def _role_of(user: User) -> UserRole:
    try:
        return UserRole(getattr(user, "role", None) or UserRole.USER)
    except ValueError:
        return UserRole.USER


def require_role(minimum: UserRole):
    def checker(user: Annotated[User, Depends(get_current_user)]) -> User:
        if _role_of(user).level < minimum.level:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Không đủ quyền truy cập")
        return user
    return checker


AdminUser = Annotated[User, Depends(require_role(UserRole.ADMIN))]
