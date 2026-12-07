"""Truy vấn bảng users."""
from sqlmodel import Session, select
from app.database.models.user import User
from uuid import UUID

class UserRepository:
    """Thao tác DB với tài khoản người dùng."""
    def __init__(self, session: Session):
        """Giữ session DB dùng cho các truy vấn."""
        self.session = session

    def get_by_email(self, email: str) -> User | None:
        """Tìm người dùng theo email."""
        statement = select(User).where(User.email == email)
        return self.session.exec(statement).first()

    def get_by_id(self, user_id: UUID) -> User | None:
        """Tìm người dùng theo id."""
        return self.session.get(User, user_id)

    def create(self, user: User) -> User:
        """Lưu tài khoản mới."""
        self.session.add(user)
        self.session.commit()
        self.session.refresh(user)
        return user