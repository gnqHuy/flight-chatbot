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
    
    def get_guest_by_ids(self, ids: list[UUID]) -> list[Conversation]:
        """Hội thoại KHÁCH (user_id rỗng) còn hoạt động trong danh sách id, mới nhất trước. Hội thoại đã thuộc tài khoản
        không bao giờ trả ở đây (khách chỉ biết id vẫn không đọc được hội thoại của người đã đăng nhập)."""
        if not ids:
            return []
        stmt = (
            select(Conversation)
            .where(Conversation.id.in_(ids))
            .where(Conversation.user_id.is_(None))
            .where(Conversation.is_active == True)
            .order_by(Conversation.updated_at.desc())
        )
        return self.session.exec(stmt).all()

    def claim_guest(self, ids: list[UUID], user_id: UUID) -> list[UUID]:
        """Chuyển hội thoại KHÁCH (user_id rỗng, còn hoạt động) trong danh sách id sang tài khoản user_id. Hội thoại đã
        thuộc tài khoản khác không bị đụng. Trả id đã chuyển."""
        claimed = []
        for convo in self.get_guest_by_ids(ids):
            convo.user_id = user_id
            self.session.add(convo)
            claimed.append(convo.id)
        if claimed:
            self.session.commit()
        return claimed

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