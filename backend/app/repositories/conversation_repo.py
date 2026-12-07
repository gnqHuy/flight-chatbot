"""Truy vấn bảng conversations: tạo, đọc, đổi tên, xoá mềm hội thoại."""
from sqlmodel import Session, select
from datetime import datetime, timezone, timezone
from uuid import UUID
from app.database.models.conversation import Conversation

class ConversationRepository:
    """Thao tác DB với hội thoại."""
    def __init__(self, session: Session):
        """Giữ session DB dùng cho các truy vấn."""
        self.session = session

    def create(self, id: UUID, user_id: UUID | None = None, title: str = "New Chat") -> Conversation:
        """Tạo hội thoại mới."""
        convo = Conversation(
            id=id,
            user_id=user_id,
            title=title,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc)
        )
        self.session.add(convo)
        self.session.commit()
        self.session.refresh(convo)
        return convo

    def get_by_id(self, conversation_id: UUID) -> Conversation | None:
        """Lấy hội thoại theo id."""
        stmt = select(Conversation).where(Conversation.id == conversation_id)
        return self.session.exec(stmt).first()

    def update_timestamp(self, conversation_id: UUID) -> Conversation | None:
        """Cập nhật thời điểm hoạt động gần nhất để hội thoại lên đầu danh sách."""
        convo = self.get_by_id(conversation_id)
        if convo:
            convo.updated_at = datetime.now(timezone.utc)
            self.session.add(convo)
            self.session.commit()
            self.session.refresh(convo)
        return convo
    
    def get_by_user(self, user_id: UUID, limit: int = 20, offset: int = 0) -> list[Conversation]:
        """Danh sách hội thoại còn hoạt động của người dùng, mới nhất trước."""
        stmt = (
            select(Conversation)
            .where(Conversation.user_id == user_id)
            .where(Conversation.is_active == True)
            .order_by(Conversation.updated_at.desc())
            .offset(offset)
            .limit(limit)
        )
        return self.session.exec(stmt).all()
    
    def delete(self, conversation_id: UUID) -> None:
        """Xoá mềm hội thoại."""
        convo = self.get_by_id(conversation_id)
        if convo:
            convo.is_active = False
            self.session.add(convo)
            self.session.commit()

    def update_title(self, conversation_id: UUID, new_title: str) -> Conversation | None:
        """Đổi tiêu đề hội thoại."""
        convo = self.get_by_id(conversation_id)
        if convo:
            convo.title = new_title
            convo.updated_at = datetime.now(timezone.utc)
            self.session.add(convo)
            self.session.commit()
            self.session.refresh(convo)
        return convo