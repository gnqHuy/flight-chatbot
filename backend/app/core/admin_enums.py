"""app/core/admin_enums.py — enum cho phần admin (tách riêng để không đụng enums.py hiện có)."""
from enum import Enum


class UserRole(str, Enum):
    USER = "user"        # chỉ dùng chatbot
    ADMIN = "admin"      # vào trang admin: xem thống kê, trace, quản lý người dùng, hãng bay

    @property
    def level(self) -> int:
        return {"user": 0, "admin": 1}[self.value]


class TurnOutcome(str, Enum):
    OK = "ok"
    NOT_FOUND = "not_found"      # retrieval không có kết quả / không tìm thấy vé
    ERROR = "error"
