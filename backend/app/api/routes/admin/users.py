"""Tab 8 — Người dùng & phân quyền."""
from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlmodel import Session

from app.api.permissions import AdminUser
from app.database.database import get_session
from app.database.models.user import User
from app.services.admin.audit import audit

router = APIRouter(prefix="/users")
DB = Annotated[Session, Depends(get_session)]


class UserPatch(BaseModel):
    """Body đổi vai trò hoặc khoá / mở tài khoản."""
    role: Optional[Literal["user", "admin"]] = None
    is_active: Optional[bool] = None


@router.get("")
def list_users(db: DB, q: Optional[str] = None, role: Optional[Literal["user", "admin"]] = None,
               page: Annotated[int, Query(ge=1)] = 1, size: Annotated[int, Query(ge=1, le=100)] = 30):
    """Danh sách người dùng kèm số hội thoại, số lượt, lần hoạt động gần nhất."""
    rows = db.execute(text("""
        SELECT u.id, u.email, u.full_name, u.role, u.is_active, u.created_at,
               (SELECT count(*) FROM conversations c WHERE c.user_id = u.id) AS conversations,
               (SELECT count(*) FROM chat_turn_logs l WHERE l.user_id = u.id) AS turns,
               greatest((SELECT max(created_at) FROM chat_turn_logs l WHERE l.user_id = u.id),
                        (SELECT max(updated_at) FROM conversations c WHERE c.user_id = u.id)) AS last_active_at,
               count(*) OVER () AS total
        FROM users u
        WHERE (CAST(:q AS text) IS NULL OR u.email ILIKE :q_like OR u.full_name ILIKE :q_like)
          AND (CAST(:role AS text) IS NULL OR u.role = :role)
        ORDER BY last_active_at DESC NULLS LAST, u.created_at DESC
        LIMIT :size OFFSET :offset"""),
        {"q": q, "q_like": f"%{q}%" if q else None, "role": role, "size": size,
         "offset": (page - 1) * size}).mappings().all()
    items = [dict(r) for r in rows]
    total = items[0]["total"] if items else 0
    for r in items:
        r.pop("total")
    return {"items": items, "total": total, "page": page, "size": size}


@router.patch("/{user_id}")
def patch_user(user_id: UUID, body: UserPatch, me: AdminUser, db: DB):
    """Đổi vai trò / trạng thái người dùng; không cho tự hạ quyền hay tự khoá."""
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    if target.id == me.id and (body.role == "user" or body.is_active is False):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Không thể tự hạ quyền hoặc tự khoá tài khoản của mình")
    changes = {}
    if body.role is not None and body.role != target.role:
        changes["role"] = [target.role, body.role]
        target.role = body.role
    if body.is_active is not None and body.is_active != target.is_active:
        changes["is_active"] = [target.is_active, body.is_active]
        target.is_active = body.is_active
    if changes:
        db.add(target)
        db.commit()
        audit(db, me.id, "user.update", str(user_id), email=target.email, **changes)
    return {"id": str(target.id), "role": target.role, "is_active": target.is_active}
