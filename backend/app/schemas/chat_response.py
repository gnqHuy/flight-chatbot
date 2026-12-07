"""Schema phản hồi của API chat và body của /resume."""
from typing import Any, Dict, List, Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.core.enums import ChatRole
from app.schemas.ui_actions import UIAction


class ChatResponse(BaseModel):
    """Câu trả lời của bot trong một lượt, kèm các action giao diện."""
    conversation_id: UUID
    message_id: Optional[UUID] = Field(default=None)
    role: ChatRole
    content: str
    slots: Dict[str, Any] = Field(default_factory=dict)
    action: Optional[UIAction] = None            # = phần tử cuối của ui_actions (tương thích ngược)
    ui_actions: List[UIAction] = Field(default_factory=list)   # mọi action giao diện của lượt, theo thứ tự


class ResumeRequest(BaseModel):
    """Các chuyến bay khách chọn để graph chạy tiếp sau interrupt."""
    selected_flight_ids: List[str]


class UISubmitRequest(BaseModel):
    """Khách gửi form giao diện (Generative UI) — xem schemas/ui_actions.py.
    REQUIRE_LOCATION: values = {"iata": "HAN"}; REQUIRE_AGE_CONFIRMATION: values = {"ages": [1, 7]};
    REQUIRE_DATE: values = {"field": "departure_date", "date": "2026-12-20"}."""
    action_id: str
    type: str
    values: Dict[str, Any] = Field(default_factory=dict)
