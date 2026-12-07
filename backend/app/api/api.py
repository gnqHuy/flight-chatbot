"""Gộp mọi router của API; nhóm admin yêu cầu quyền admin."""
from fastapi import APIRouter, Depends

from app.api.permissions import require_role
from app.api.routes import admin, admin_crawler, auth, conversations, flights
from app.core.admin_enums import UserRole

api_router = APIRouter()

api_router.include_router(auth.router)
api_router.include_router(conversations.router)
api_router.include_router(flights.router)

api_router.include_router(admin.router)

api_router.include_router(admin_crawler.router, dependencies=[Depends(require_role(UserRole.ADMIN))])
