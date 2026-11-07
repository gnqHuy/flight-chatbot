"""
app/api/routes/conversations.py
"""
from typing import Annotated, List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlmodel import Session

from app.api.deps import get_current_user
from app.database.database import get_session
from app.database.models.conversation import Conversation
from app.database.models.user import User
from app.repositories.conversation_repo import ConversationRepository
from app.repositories.message_repo import MessageRepository
from app.schemas.chat_response import ChatResponse, ResumeRequest
from app.schemas.conversation import ConversationRead, ConversationTitleUpdate
from app.schemas.message import MessageCreateBody, MessageRead
from app.services.chat_service import ChatService

router = APIRouter(prefix="/conversations", tags=["Conversations"])

CurrentUser = Annotated[User, Depends(get_current_user)]
DB = Annotated[Session, Depends(get_session)]


def owned_conversation(conversation_id: UUID, user: CurrentUser, db: DB) -> Conversation:
    convo = ConversationRepository(db).get_by_id(conversation_id)
    if convo is None or convo.user_id != user.id or not convo.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return convo


def chat_service(request: Request, db: DB) -> ChatService:
    return ChatService(request.app.state.flight_graph, ConversationRepository(db), MessageRepository(db))


@router.get("/", response_model=List[ConversationRead])
def list_conversations(user: CurrentUser, db: DB, limit: int = 20, offset: int = 0):
    return ConversationRepository(db).get_by_user(user.id, limit, offset)


@router.post("/", response_model=ConversationRead, status_code=status.HTTP_201_CREATED)
def create_conversation(user: CurrentUser, db: DB, title: str = "New Chat"):
    from uuid import uuid4
    return ConversationRepository(db).create(id=uuid4(), user_id=user.id, title=title)


@router.get("/{conversation_id}/messages", response_model=List[MessageRead])
def get_messages(convo: Annotated[Conversation, Depends(owned_conversation)], db: DB):
    return MessageRepository(db).get_by_conversation_id(convo.id)


@router.post("/{conversation_id}/messages", response_model=ChatResponse)
async def send_message(conversation_id: UUID, body: MessageCreateBody, user: CurrentUser,
                       service: Annotated[ChatService, Depends(chat_service)]):
    try:
        result = await service.process_message(
            conversation_id=conversation_id, user_id=user.id, user_message=body.message,
            ui_context=body.ui_context.model_dump() if body.ui_context else None)
    except PermissionError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return ChatResponse(**result)


@router.post("/{conversation_id}/resume", response_model=ChatResponse)
async def resume(conversation_id: UUID, body: ResumeRequest, user: CurrentUser,
                 service: Annotated[ChatService, Depends(chat_service)]):
    try:
        result = await service.resume_message(conversation_id, user.id, body.selected_flight_ids)
    except PermissionError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return ChatResponse(**result)


@router.patch("/{conversation_id}/title", response_model=ConversationRead)
def update_title(body: ConversationTitleUpdate, convo: Annotated[Conversation, Depends(owned_conversation)], db: DB):
    return ConversationRepository(db).update_title(convo.id, body.title)


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(convo: Annotated[Conversation, Depends(owned_conversation)], db: DB):
    ConversationRepository(db).delete(convo.id)
