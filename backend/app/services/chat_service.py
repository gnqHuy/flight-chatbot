"""
app/services/chat_service.py
"""
import logging
import uuid

from langgraph.errors import GraphRecursionError

from app.core.enums import ChatIntent, ChatRole
from app.repositories.conversation_repo import ConversationRepository
from app.repositories.message_repo import MessageRepository
from app.schemas.chat_response import ClientAction
from app.schemas.chat_state import Task
from app.utils.helpers import CLEAR

logger = logging.getLogger(__name__)
FALLBACK_REPLY = "Xin lỗi, hệ thống đang gặp trục trặc khi xử lý yêu cầu. Bạn thử lại giúp mình sau ít phút nhé."
RECURSION_LIMIT = 15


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
            "action": None,
            "error_msg": None,
            "tasks": [],
            "action_targets": {},
            "response_text": "",
        }
        if ui_context and ui_context.get("active_search_id"):
            inputs["current_search_id"] = ui_context["active_search_id"]
        return await self._run(conversation_id, inputs)

    async def resume_message(self, conversation_id: uuid.UUID, user_id: uuid.UUID,
                             selected_flight_ids: list[str]) -> dict:
        self._ensure_conversation(conversation_id, user_id, create=False)
        text = "Tôi đã chọn các chuyến bay trên màn hình, hãy so sánh giúp tôi."
        inputs = {
            "user_message": text,
            "action_targets": {"compare_flights": selected_flight_ids},
            "tasks": [Task(intent=ChatIntent.ANALYZE_FLIGHTS, query_context=text)],
            "action": None,
            "node_results": [CLEAR],
            "response_text": "",
        }
        return await self._run(conversation_id, inputs)

    # ── private ──────────────────────────────────────────────────────────────
    async def _run(self, conversation_id: uuid.UUID, inputs: dict) -> dict:
        config = {"configurable": {"thread_id": str(conversation_id)}, "recursion_limit": RECURSION_LIMIT}
        try:
            final_state = await self.graph.ainvoke(inputs, config=config)
        except GraphRecursionError:
            logger.exception("Graph lặp quá giới hạn — có node không consume task (thread=%s)", conversation_id)
            final_state = {"error_msg": "loop"}
        except Exception:  # noqa: BLE001 — không để lỗi LLM/DB biến thành 500 trần trụi
            logger.exception("Graph lỗi (thread=%s)", conversation_id)
            final_state = {"error_msg": "internal"}
        return self._format_and_save_response(conversation_id, final_state)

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
        action = final_state.get("action")
        if final_state.get("error_msg") and not action:
            action = {"type": "error", "payload": {"msg": "Hệ thống đang bận, vui lòng thử lại."}}

        saved = self.message_repo.create(conversation_id=conversation_id, role=ChatRole.ASSISTANT,
                                         content=content, action=action)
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
            "action": ClientAction(type=action.get("type", "unknown"), payload=action.get("payload", {}))
            if action else None,
        }
