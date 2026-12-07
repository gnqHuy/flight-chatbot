"""app/services/admin/audit.py — ghi nhật ký thao tác của admin (tab Người dùng)."""
import logging
import uuid

from sqlmodel import Session

from app.database.models.admin_models import AuditLog

logger = logging.getLogger(__name__)


def audit(db: Session, user_id: uuid.UUID, action: str, target: str | None = None, **detail) -> None:
    """Ghi một dòng nhật ký thao tác admin; lỗi ghi không làm hỏng thao tác chính."""
    try:
        db.add(AuditLog(user_id=user_id, action=action, target=target, detail=detail))
        db.commit()
    except Exception:  # noqa: BLE001 — không để lỗi ghi nhật ký làm hỏng thao tác chính
        db.rollback()
        logger.exception("Không ghi được audit log %s", action)
