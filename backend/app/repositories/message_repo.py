"""Truy vấn bảng messages: lưu và đọc tin nhắn của hội thoại."""
import uuid
from sqlmodel import Session, select
from typing import List
from uuid import UUID
from datetime import datetime, timezone
from app.database.models.message import Message

class MessageRepository:
    """Thao tác DB với tin nhắn."""
    def __init__(self, session: Session):
        """Giữ session DB dùng cho các truy vấn."""
        self.session = session

    def create(self, conversation_id: UUID, role: str, content: str, id: UUID | None = None, action: dict = None,
               ui_actions: list | None = None) -> Message:
        """Lưu một tin nhắn kèm action và ui_actions."""
        if id is None:
            id = uuid.uuid4()
            
        msg = Message(
            id=id,
            conversation_id=conversation_id,
            role=role,
            content=content,
            created_at=datetime.now(timezone.utc),
            action=action,
            ui_actions=ui_actions,
        )
        self.session.add(msg)
        self.session.commit()
        self.session.refresh(msg)
        return msg

    def get_by_conversation_id(self, conversation_id: UUID, limit: int = 100, offset: int = 0) -> List[Message]:
        """Tin nhắn của hội thoại theo thứ tự thời gian."""
        stmt = (
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.asc())
            .offset(offset)
            .limit(limit)
        )
        return self.session.exec(stmt).all()

    # ── action giao diện (Generative UI: form khách gửi qua /ui-submit) ──

    def find_ui_action(self, conversation_id: UUID, action_id: str) -> tuple[Message, dict] | None:
        """Tin nhắn (của hội thoại này) chứa action có id = action_id, và chính action đó."""
        stmt = (select(Message)
                .where(Message.conversation_id == conversation_id)
                .where(Message.ui_actions.is_not(None))
                .order_by(Message.created_at.desc()))
        for message in self.session.exec(stmt).all():
            for action in message.ui_actions or []:
                if isinstance(action, dict) and action.get("id") == action_id:
                    return message, action
        return None

    def mark_ui_action_submitted(self, message_id: UUID, action_id: str, values: dict) -> bool:
        """Đánh dấu submitted (+ lưu giá trị khách chọn) — khoá dòng tin nhắn: 2 request gửi cùng lúc thì chỉ
        1 request thành công. Trả False nếu action đã submitted / không còn."""
        message = self.session.exec(select(Message).where(Message.id == message_id).with_for_update()).first()
        if message is None:
            return False
        updated, found = [], False
        for action in message.ui_actions or []:
            if isinstance(action, dict) and action.get("id") == action_id:
                if action.get("submitted"):
                    self.session.rollback()
                    return False
                action = {**action, "submitted": True, "values": values}
                found = True
            updated.append(action)
        if not found:
            self.session.rollback()
            return False
        message.ui_actions = updated                     # gán list mới: SQLAlchemy mới thấy JSONB đổi
        if message.action and message.action.get("id") == action_id:
            message.action = next(action for action in updated if action.get("id") == action_id)
        self.session.add(message)
        self.session.commit()
        return True
