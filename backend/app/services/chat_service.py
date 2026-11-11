"""
app/services/chat_service.py — BẢN SỬA

Lỗi bản cũ:
  - run_in_threadpool(flight_graph.invoke, ...) với node async → TypeError (xem checkpointer.py).
    Kể cả khi chạy được, mỗi request chiếm 1 thread (mặc định 40) suốt thời gian chờ LLM → nghẽn ở ~40 user.
  - resume_message tạo Task(intent=..., parameters=None) — Task không có field `parameters` và THIẾU
    `query_context` (bắt buộc) → ValidationError, endpoint /resume luôn 500 (đã chạy thử để xác nhận).
  - Conversation tạo không gắn user_id; không kiểm tra quyền sở hữu (xem routes/conversations.py).
  - Graph lỗi giữa chừng → tin nhắn user đã lưu nhưng không có tin trả lời; `tasks` dở dang nằm lại
    trong checkpoint. Bản sửa luôn reset tasks ở input và trả lời fallback khi lỗi.
"""
import logging
import uuid

from app.core.enums import ChatIntent, ChatRole
from app.repositories.conversation_repo import ConversationRepository
from app.repositories.message_repo import MessageRepository
from app.schemas.chat_response import ClientAction
from app.schemas.chat_state import Task
from app.services.tracing.trace_collector import run_with_trace
from app.services.tracing.turn_logger import log_turn
from app.utils.helpers import CLEAR

logger = logging.getLogger(__name__)
FALLBACK_REPLY = "Xin lỗi, hệ thống đang gặp trục trặc khi xử lý yêu cầu. Bạn thử lại giúp mình sau ít phút nhé."
RECURSION_LIMIT = 15  # đủ cho ~5 task/lượt; chặn vòng lặp sớm thay vì mặc định 25


class ChatService:
    def __init__(self, graph, conversation_repo: ConversationRepository, message_repo: MessageRepository):
        self.graph = graph
        self.conversation_repo = conversation_repo
        self.message_repo = message_repo

    async def process_message(self, conversation_id: uuid.UUID, user_id: uuid.UUID,
                              user_message: str, ui_context: dict | None = None) -> dict:
        self._ensure_conversation(conversation_id, user_id)
        self.message_repo.create(conversation_id=conversation_id, role=ChatRole.USER, content=user_message)

        inputs = {
            "user_message": user_message,
            "node_results": [CLEAR],
            "ui_actions": [CLEAR],
            "error_msg": None,
            "tasks": [],              # luôn reset: không xử lý task dở dang của lượt trước
            "action_targets": {},
            "response_text": "",
        }
        if ui_context and ui_context.get("active_search_id"):
            inputs["current_search_id"] = ui_context["active_search_id"]
        return await self._run(conversation_id, inputs, user_id)

    async def resume_message(self, conversation_id: uuid.UUID, user_id: uuid.UUID,
                             selected_flight_ids: list[str]) -> dict:
        self._ensure_conversation(conversation_id, user_id, create=False)
        text = "Tôi đã chọn các chuyến bay trên màn hình, hãy so sánh giúp tôi."
        inputs = {
            "user_message": text,
            "action_targets": {"compare_flights": selected_flight_ids},
            "tasks": [Task(intent=ChatIntent.ANALYZE_FLIGHTS, query_context=text)],
            "ui_actions": [CLEAR],
            "node_results": [CLEAR],
            "response_text": "",
        }
        return await self._run(conversation_id, inputs, user_id)

    # ── private ──────────────────────────────────────────────────────────────
    async def _run(self, conversation_id: uuid.UUID, inputs: dict, user_id: uuid.UUID | None) -> dict:
        config = {"configurable": {"thread_id": str(conversation_id)}, "recursion_limit": RECURSION_LIMIT}
        final_state, trace = await run_with_trace(self.graph, inputs, config)
        response = self._format_and_save_response(conversation_id, final_state)
        log_turn(conversation_id=conversation_id, user_id=user_id,
                 message_id=uuid.UUID(response["message_id"]), user_message=inputs.get("user_message", ""),
                 final_state=final_state, trace=trace)
        return response

    def _ensure_conversation(self, conversation_id: uuid.UUID, user_id: uuid.UUID, create: bool = True) -> None:
        convo = self.conversation_repo.get_by_id(conversation_id)
        if convo is None:
            if not create:
                raise PermissionError("Conversation không tồn tại")
            self.conversation_repo.create(id=conversation_id, user_id=user_id, title="New Chat")
        elif convo.user_id != user_id:
            raise PermissionError("Không có quyền truy cập conversation này")

    def _format_and_save_response(self, conversation_id: uuid.UUID, final_state: dict) -> dict:
        content = final_state.get("response_text") or FALLBACK_REPLY
        filters = final_state.get("search_filters") or {}
        ui_actions = list(final_state.get("ui_actions") or [])
        if final_state.get("error_msg") and not ui_actions:
            ui_actions = [{"type": "error", "payload": {"msg": "Hệ thống đang bận, vui lòng thử lại."}}]
        action = ui_actions[-1] if ui_actions else None      # giữ `action` = phần tử cuối (client cũ)

        saved = self.message_repo.create(conversation_id=conversation_id, role=ChatRole.ASSISTANT,
                                         content=content, action=action, ui_actions=ui_actions or None)
        self.conversation_repo.update_timestamp(conversation_id)
        return {
            "conversation_id": str(conversation_id),
            "message_id": str(saved.id),
            "role": saved.role,
            "content": content,
            "slots": {
                "origin": filters.get("origin"),
                "destination": filters.get("destination"),
                "departure_date": filters.get("departure_date"),
                "current_search_id": final_state.get("current_search_id"),
            },
            "action": _client_action(action) if action else None,
            "ui_actions": [_client_action(a) for a in ui_actions],
        }


def _client_action(action: dict) -> ClientAction:
    return ClientAction(type=action.get("type", "unknown"), payload=action.get("payload", {}))
