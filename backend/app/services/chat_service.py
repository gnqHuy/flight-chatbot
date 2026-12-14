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

Generative UI (đợt A-1):
  - ui_context.active_filters (bộ lọc panel vé) ghi đè các key bộ lọc hiển thị trong search_filters TRƯỚC khi chạy
    graph → extract thấy đúng current_filters (chip khách bấm trên panel không qua chat).
  - submit_ui_action: form khách điền (chọn sân bay, ngày bay, tuổi trẻ em) → ghi thẳng vào search_filters + Task SEARCH_FLIGHT,
    chạy graph KHÔNG qua extract LLM (cùng đường với resume_message: _run_structured).
  - Mọi action lưu kèm id + submitted (form đã gửi được khoá, tải lại lịch sử dựng lại đúng trạng thái).

Streaming (/messages/stream — services/chat_stream.py): process_message(on_event=…) chuyển từng sự kiện astream_events
ra ngoài; lượt chạy, lưu tin nhắn, ghi chat_turn_logs Y HỆT endpoint thường. check_access: kiểm quyền trước khi mở stream.
"""
import logging
import uuid
from collections.abc import Callable

from app.core.enums import ChatIntent, ChatRole
from app.repositories.conversation_repo import ConversationRepository
from app.repositories.message_repo import MessageRepository
from app.schemas.chat_state import Task
from app.schemas.ui_actions import FORM_TYPES, to_client, with_id
from app.services import ui_submission
from app.services.tracing.trace_collector import run_with_trace
from app.services.tracing.turn_logger import log_turn
from app.utils.helpers import CLEAR

logger = logging.getLogger(__name__)
FALLBACK_REPLY = "Xin lỗi, hệ thống đang gặp trục trặc khi xử lý yêu cầu. Bạn thử lại giúp mình sau ít phút nhé."
RECURSION_LIMIT = 15  # đủ cho ~5 task/lượt; chặn vòng lặp sớm thay vì mặc định 25
RESUME_TEXT = "Tôi đã chọn các chuyến bay trên màn hình, hãy so sánh giúp tôi."


class UIActionNotFound(LookupError):
    """action_id không thuộc tin nhắn nào của hội thoại này → 404."""


class UIActionAlreadySubmitted(RuntimeError):
    """Form đã gửi rồi (bấm 2 lần / 2 tab) → 409."""


class ChatService:
    """Xử lý một lượt chat: lưu tin nhắn, chạy graph, ghi log lượt."""
    def __init__(self, graph, conversation_repo: ConversationRepository, message_repo: MessageRepository):
        """Giữ graph và các repository dùng trong lượt."""
        self.graph = graph
        self.conversation_repo = conversation_repo
        self.message_repo = message_repo

    async def process_message(self, conversation_id: uuid.UUID, user_id: uuid.UUID | None,
                              user_message: str, ui_context: dict | None = None,
                              on_event: Callable[[dict], None] | None = None) -> dict:
        """Lượt chat từ tin nhắn người dùng: lưu tin nhắn, chạy graph, trả câu trả lời."""
        title_snippet = (user_message or "").strip()[:60] or "New Chat"
        self._ensure_conversation(conversation_id, user_id, initial_title=title_snippet)
        self.message_repo.create(conversation_id=conversation_id, role=ChatRole.USER, content=user_message)

        inputs = {
            "user_message": user_message,
            "node_results": [CLEAR],
            "ui_actions": [CLEAR],
            "policy_sources": [CLEAR],
            "policy_tasks": [CLEAR],
            "error_msg": None,
            "tasks": [],              # luôn reset: không xử lý task dở dang của lượt trước
            "action_targets": {},
            "response_text": "",
        }
        if ui_context and ui_context.get("active_search_id"):
            inputs["current_search_id"] = ui_context["active_search_id"]
        if ui_context and ui_context.get("active_filters") is not None:
            inputs["search_filters"] = ui_submission.active_filters_update(ui_context["active_filters"])
        return await self._run(conversation_id, inputs, user_id, on_event)

    def check_access(self, conversation_id: uuid.UUID, user_id: uuid.UUID | None) -> None:
        """Cùng điều kiện quyền với process_message (hội thoại của tài khoản khác → PermissionError), không tạo / sửa gì."""
        convo = self.conversation_repo.get_by_id(conversation_id)
        if convo is not None and convo.user_id is not None and convo.user_id != user_id:
            raise PermissionError("Không có quyền truy cập conversation này")

    async def resume_message(self, conversation_id: uuid.UUID, user_id: uuid.UUID | None,
                             selected_flight_ids: list[str]) -> dict:
        """Chạy tiếp lượt sau khi khách chọn chuyến bay để so sánh."""
        self._ensure_conversation(conversation_id, user_id, create=False)
        tasks = [Task(intent=ChatIntent.ANALYZE_FLIGHTS, query_context=RESUME_TEXT)]
        return await self._run_structured(conversation_id, user_id, RESUME_TEXT, tasks,
                                          {"action_targets": {"compare_flights": selected_flight_ids}})

    async def submit_ui_action(self, conversation_id: uuid.UUID, user_id: uuid.UUID | None, action_id: str,
                               action_type: str, values: dict) -> dict:
        """Form giao diện → ghi thẳng search_filters → tìm vé lại. Lỗi: PermissionError (hội thoại không phải của
        user), UIActionNotFound, UIActionAlreadySubmitted, ui_submission.InvalidSubmission (giá trị sai)."""
        self._ensure_conversation(conversation_id, user_id, create=False)
        found = self.message_repo.find_ui_action(conversation_id, action_id)
        if found is None:
            raise UIActionNotFound("Không có form này trong hội thoại")
        message, action = found
        if action.get("type") != action_type or action_type not in {form.value for form in FORM_TYPES}:
            raise ui_submission.InvalidSubmission(f"type '{action_type}' không khớp form ({action.get('type')})")
        if action.get("submitted"):
            raise UIActionAlreadySubmitted("Form này đã được gửi")
        result = ui_submission.form_update(action, values, await self._current_filters(conversation_id))
        if not self.message_repo.mark_ui_action_submitted(message.id, action_id, values):
            raise UIActionAlreadySubmitted("Form này đã được gửi")
        tasks = [Task(intent=ChatIntent.SEARCH_FLIGHT, query_context=result.message)]
        # đổi điểm đi / đến / ngày / số khách = đổi thông số cốt lõi → bỏ danh sách vé cũ, tìm lại
        return await self._run_structured(conversation_id, user_id, result.message, tasks, {
            "search_filters": result.filters_update, "current_search_id": CLEAR,
            "error_msg": None, "action_targets": {}})

    # ── private ──────────────────────────────────────────────────────────────
    async def _run_structured(self, conversation_id: uuid.UUID, user_id: uuid.UUID | None, text: str, tasks: list[Task],
                              extra: dict) -> dict:
        """Chạy graph với task CÓ SẴN — extract_intent thấy tasks khác rỗng thì bỏ qua (không gọi LLM tách ý)."""
        inputs = {
            "user_message": text,
            "tasks": tasks,
            "ui_actions": [CLEAR],
            "policy_sources": [CLEAR],
            "policy_tasks": [CLEAR],
            "node_results": [CLEAR],
            "response_text": "",
            **extra,
        }
        return await self._run(conversation_id, inputs, user_id)

    async def _current_filters(self, conversation_id: uuid.UUID) -> dict:
        """Trạng thái tìm kiếm hiện tại của hội thoại trong checkpoint."""
        config = {"configurable": {"thread_id": str(conversation_id)}}
        snapshot = await self.graph.aget_state(config)
        return dict((snapshot.values or {}).get("search_filters") or {}) if snapshot else {}

    async def _run(self, conversation_id: uuid.UUID, inputs: dict, user_id: uuid.UUID | None,
                   on_event: Callable[[dict], None] | None = None) -> dict:
        """Chạy graph có trace, lưu câu trả lời và ghi log lượt."""
        config = {"configurable": {"thread_id": str(conversation_id)}, "recursion_limit": RECURSION_LIMIT}
        if on_event is None:
            final_state, trace = await run_with_trace(self.graph, inputs, config)
        else:
            final_state, trace = await run_with_trace(self.graph, inputs, config, on_event=on_event)
        response = self._format_and_save_response(conversation_id, final_state)
        log_turn(conversation_id=conversation_id, user_id=user_id,
                 message_id=uuid.UUID(response["message_id"]), user_message=inputs.get("user_message", ""),
                 final_state=final_state, trace=trace)
        return response

    def _ensure_conversation(self, conversation_id: uuid.UUID, user_id: uuid.UUID | None, create: bool = True,
                             initial_title: str = "New Chat") -> None:
        """Tạo hội thoại nếu chưa có; hội thoại của người khác → PermissionError."""
        convo = self.conversation_repo.get_by_id(conversation_id)
        if convo is None:
            if not create:
                raise PermissionError("Conversation không tồn tại")
            self.conversation_repo.create(id=conversation_id, user_id=user_id, title=initial_title or "New Chat")
        elif convo.user_id is not None and convo.user_id != user_id:
            raise PermissionError("Không có quyền truy cập conversation này")
        elif convo.title in ("New Chat", "New Conversation", "") and initial_title and initial_title != "New Chat":
            self.conversation_repo.update_title(conversation_id, initial_title)

    def _format_and_save_response(self, conversation_id: uuid.UUID, final_state: dict) -> dict:
        """Dựng câu trả lời kèm action giao diện từ trạng thái cuối và lưu tin nhắn bot."""
        content = final_state.get("response_text") or FALLBACK_REPLY
        filters = final_state.get("search_filters") or {}
        # action do node tạo bằng dict (flight_list, apply_filters…) chưa có id → thêm id + submitted
        ui_actions = [action if action.get("id") else with_id(action) for action in final_state.get("ui_actions") or []]
        if final_state.get("error_msg") and not ui_actions:
            ui_actions = [with_id({"type": "error", "payload": {"msg": "Hệ thống đang bận, vui lòng thử lại."}})]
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
            "action": to_client(action) if action else None,
            "ui_actions": [to_client(a) for a in ui_actions],
        }
