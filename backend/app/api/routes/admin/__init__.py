"""
app/api/routes/admin — mọi API của trang admin, prefix /api/v1/admin.

require_role(ADMIN) được gắn MỘT LẦN ở router gốc này: route nào thêm vào thư mục cũng tự được bảo vệ.
"""
from fastapi import APIRouter, Depends

from app.api.permissions import require_role
from app.core.admin_enums import UserRole

from . import airlines, audit_logs, conversations, feedback, kb, pipeline, playground, promotions, stats, turns, users

router = APIRouter(prefix="/admin", tags=["Admin"], dependencies=[Depends(require_role(UserRole.ADMIN))])
for module in (stats, conversations, turns, users, audit_logs, airlines, pipeline, kb, promotions, playground,
               feedback):
    router.include_router(module.router)
