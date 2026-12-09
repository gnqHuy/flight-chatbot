"""
app/api/routes/conversations.py
"""
from typing import Annotated, List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlmodel import Session, select

from app.api.deps import get_current_user, get_optional_user
from app.database.database import get_session
from app.database.models.conversation import Conversation
from app.database.models.user import User
from app.repositories.conversation_repo import ConversationRepository
from app.repositories.message_repo import MessageRepository
from app.schemas.chat_response import ChatResponse, ResumeRequest, UISubmitRequest
from app.schemas.conversation import (ConversationRead, ConversationTitleUpdate, GuestConversationClaim,
                                      GuestConversationLookup)
from app.database.models.admin_models import MessageFeedback
from app.database.models.message import Message
from app.schemas.message import FeedbackBody, MessageCreateBody, MessageRead
from app.services import chat_stream, ui_submission
from app.services.chat_service import ChatService, UIActionAlreadySubmitted, UIActionNotFound

router = APIRouter(prefix="/conversations", tags=["Conversations"])

CurrentUser = Annotated[User, Depends(get_current_user)]
OptionalUser = Annotated[User | None, Depends(get_optional_user)]
DB = Annotated[Session, Depends(get_session)]


def owned_conversation(conversation_id: UUID, user: OptionalUser, db: DB) -> Conversation:
    """Hội thoại còn hoạt động mà người gọi được quyền truy cập, ngược lại 404."""
    convo = ConversationRepository(db).get_by_id(conversation_id)
    if convo is None or not convo.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    # Nếu hội thoại thuộc về một tài khoản đã đăng ký, bắt buộc đúng chủ sở hữu mới được truy cập
    if convo.user_id is not None and (user is None or convo.user_id != user.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")  # 404 thay vì 403: không lộ sự tồn tại
    return convo


def chat_service(request: Request, db: DB) -> ChatService:
    """Dependency tạo ChatService với graph của server."""
    return ChatService(request.app.state.flight_graph, ConversationRepository(db), MessageRepository(db))


@router.get("/", response_model=List[ConversationRead])
def list_conversations(user: OptionalUser, db: DB, limit: int = 20, offset: int = 0):
    """Danh sách hội thoại của người dùng đã đăng nhập."""
    if user is None:
        return []
    return ConversationRepository(db).get_by_user(user.id, limit, offset)


@router.post("/guest-lookup", response_model=List[ConversationRead])
def guest_lookup(body: GuestConversationLookup, db: DB):
    """Danh sách hội thoại của KHÁCH chưa đăng nhập: trình duyệt gửi các id nó đã tạo (localStorage), trả tiêu đề /
    thời điểm mới nhất của những hội thoại còn hoạt động và chưa thuộc tài khoản nào. Chỉ đọc. Cùng mô hình quyền với
    owned_conversation: hội thoại khách mở được bằng id (UUID4, không đoán được)."""
    return ConversationRepository(db).get_guest_by_ids(body.ids)


@router.post("/claim-guest", response_model=GuestConversationClaim)
def claim_guest(body: GuestConversationLookup, user: CurrentUser, db: DB):
    """Vừa đăng nhập: chuyển hội thoại khách mà trình duyệt này đã tạo (id trong localStorage) vào tài khoản, để
    lịch sử khi chưa đăng nhập không mất. Chỉ hội thoại chưa thuộc tài khoản nào; sau khi chuyển, chỉ chủ tài khoản
    mở được (owned_conversation)."""
    claimed = ConversationRepository(db).claim_guest(body.ids, user.id)
    return GuestConversationClaim(claimed=claimed)


@router.post("/", response_model=ConversationRead, status_code=status.HTTP_201_CREATED)
def create_conversation(user: OptionalUser, db: DB, title: str = "New Chat"):
    """Tạo hội thoại mới."""
    from uuid import uuid4
    return ConversationRepository(db).create(id=uuid4(), user_id=user.id if user else None, title=title)


@router.get("/{conversation_id}/messages", response_model=List[MessageRead])
def get_messages(convo: Annotated[Conversation, Depends(owned_conversation)], user: OptionalUser, db: DB):
    """Tin nhắn của hội thoại kèm đánh giá của chính người gọi."""
    messages = MessageRepository(db).get_by_conversation_id(convo.id)
    ids = [m.id for m in messages]
    ratings = dict(db.exec(select(MessageFeedback.message_id, MessageFeedback.rating).where(
        MessageFeedback.user_id == user.id, MessageFeedback.message_id.in_(ids))).all()) if (ids and user) else {}
    return [MessageRead(**m.model_dump(), my_feedback=ratings.get(m.id)) for m in messages]


def _own_bot_message(convo: Conversation, message_id: UUID, db: Session) -> Message:
    """Tin nhắn bot thuộc hội thoại này, ngược lại 404."""
    msg = db.get(Message, message_id)
    if msg is None or msg.conversation_id != convo.id or str(getattr(msg.role, "value", msg.role)) == "user":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Message not found")
    return msg


@router.put("/{conversation_id}/messages/{message_id}/feedback", status_code=status.HTTP_204_NO_CONTENT)
def put_feedback(message_id: UUID, body: FeedbackBody, convo: Annotated[Conversation, Depends(owned_conversation)],
                 user: CurrentUser, db: DB):
    """👍 / 👎 cho một câu trả lời của bot. Gửi lại = đổi ý (ghi đè)."""
    if body.rating not in (1, -1):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "rating phải là 1 hoặc -1")
    _own_bot_message(convo, message_id, db)
    fb = db.exec(select(MessageFeedback).where(MessageFeedback.message_id == message_id,
                                               MessageFeedback.user_id == user.id)).first()
    if fb is None:
        fb = MessageFeedback(message_id=message_id, user_id=user.id, rating=body.rating)
    fb.rating, fb.comment = body.rating, (body.comment or None)
    db.add(fb)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{conversation_id}/messages/{message_id}/feedback", status_code=status.HTTP_204_NO_CONTENT)
def delete_feedback(message_id: UUID, convo: Annotated[Conversation, Depends(owned_conversation)],
                    user: CurrentUser, db: DB):
    """Xoá đánh giá của người dùng cho một tin nhắn."""
    _own_bot_message(convo, message_id, db)
    fb = db.exec(select(MessageFeedback).where(MessageFeedback.message_id == message_id,
                                               MessageFeedback.user_id == user.id)).first()
    if fb:
        db.delete(fb)
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{conversation_id}/messages", response_model=ChatResponse)
async def send_message(conversation_id: UUID, body: MessageCreateBody, user: OptionalUser,
                       service: Annotated[ChatService, Depends(chat_service)]):
    """Gửi tin nhắn và nhận câu trả lời của bot."""
    try:
        result = await service.process_message(
            conversation_id=conversation_id, user_id=user.id if user else None, user_message=body.message,
            ui_context=body.ui_context.model_dump() if body.ui_context else None)
    except PermissionError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return ChatResponse(**result)


@router.post("/{conversation_id}/messages/stream")
async def send_message_stream(conversation_id: UUID, body: MessageCreateBody, user: OptionalUser, request: Request,
                              service: Annotated[ChatService, Depends(chat_service)]):
    """Như POST /messages nhưng trả text/event-stream (status / ui_actions / delta / done / error — services/chat_stream).
    Quyền kiểm TRƯỚC khi mở stream (404 như endpoint thường). Lượt chạy ở task nền: khách ngắt kết nối vẫn lưu đủ."""
    user_id = user.id if user else None
    try:
        service.check_access(conversation_id, user_id)
    except PermissionError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    ui_context = body.ui_context.model_dump() if body.ui_context else None
    stream = chat_stream.start_stream(chat_stream.session_service_factory(request.app.state.flight_graph),
                                      conversation_id, user_id, body.message, ui_context)
    return StreamingResponse(stream, media_type=chat_stream.SSE_MEDIA_TYPE, headers=chat_stream.SSE_HEADERS)


@router.post("/{conversation_id}/resume", response_model=ChatResponse)
async def resume(conversation_id: UUID, body: ResumeRequest, user: OptionalUser,
                 service: Annotated[ChatService, Depends(chat_service)]):
    """Chạy tiếp graph sau khi khách chọn chuyến bay."""
    try:
        result = await service.resume_message(conversation_id, user.id if user else None, body.selected_flight_ids)
    except PermissionError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return ChatResponse(**result)


@router.post("/{conversation_id}/ui-submit", response_model=ChatResponse)
async def ui_submit(conversation_id: UUID, body: UISubmitRequest, user: OptionalUser,
                    service: Annotated[ChatService, Depends(chat_service)]):
    """Khách gửi form giao diện (chọn sân bay, ngày bay, tuổi trẻ em) → ghi thẳng vào state, tìm vé lại — không qua LLM tách ý.
    Trả ChatResponse như 1 tin nhắn bot mới."""
    try:
        result = await service.submit_ui_action(conversation_id, user.id if user else None, body.action_id, body.type, body.values)
    except (PermissionError, UIActionNotFound):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy form trong hội thoại này")
    except UIActionAlreadySubmitted as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e))
    except ui_submission.InvalidSubmission as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e))
    return ChatResponse(**result)


@router.patch("/{conversation_id}/title", response_model=ConversationRead)
def update_title(body: ConversationTitleUpdate, convo: Annotated[Conversation, Depends(owned_conversation)], db: DB):
    """Đổi tiêu đề hội thoại."""
    return ConversationRepository(db).update_title(convo.id, body.title)


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(convo: Annotated[Conversation, Depends(owned_conversation)], db: DB):
    """Xoá mềm hội thoại."""
    ConversationRepository(db).delete(convo.id)
