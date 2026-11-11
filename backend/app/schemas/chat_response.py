from uuid import UUID
from pydantic import BaseModel, Field
from typing import Optional, Dict, Any, List
from app.core.enums import ChatIntent, ChatRole, ComponentType

class ClientAction(BaseModel):
    type: ComponentType = ComponentType.NONE
    payload: Dict[str, Any] = Field(default_factory=dict) 

class ChatResponse(BaseModel):
    conversation_id: UUID
    message_id: Optional[UUID] = Field(default=None)
    role: ChatRole
    content: str
    slots: Dict[str, Any] = Field(default_factory=dict)
    action: Optional[ClientAction] = None            # = phần tử cuối của ui_actions (tương thích ngược)
    ui_actions: List[ClientAction] = Field(default_factory=list)   # mọi action giao diện của lượt, theo thứ tự

class ResumeRequest(BaseModel):
    selected_flight_ids: List[str]