"""Tab 8 — Nhật ký thao tác của admin."""
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlmodel import Session

from app.database.database import get_session

router = APIRouter(prefix="/audit-logs")
DB = Annotated[Session, Depends(get_session)]


@router.get("")
def list_audit_logs(db: DB, action: Optional[str] = None,
                    page: Annotated[int, Query(ge=1)] = 1, size: Annotated[int, Query(ge=1, le=100)] = 50):
    """Nhật ký thao tác admin, lọc theo tiền tố action, phân trang."""
    rows = db.execute(text("""
        SELECT a.id, a.action, a.target, a.detail, a.created_at, u.email AS user_email, count(*) OVER () AS total
        FROM audit_logs a LEFT JOIN users u ON u.id = a.user_id
        WHERE (CAST(:action AS text) IS NULL OR a.action LIKE :action_like)
        ORDER BY a.created_at DESC LIMIT :size OFFSET :offset"""),
        {"action": action, "action_like": f"{action}%" if action else None, "size": size,
         "offset": (page - 1) * size}).mappings().all()
    items = [dict(r) for r in rows]
    total = items[0]["total"] if items else 0
    for r in items:
        r.pop("total")
    return {"items": items, "total": total, "page": page, "size": size}
