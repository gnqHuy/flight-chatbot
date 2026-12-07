"""
app/services/chat_stream.py — streaming câu trả lời chatbot cho POST /conversations/{id}/messages/stream (SSE).

Luồng: endpoint gọi start_stream → lượt chat chạy trong TASK NỀN (ChatService.process_message, đúng luồng của endpoint
thường: run_with_trace, lưu messages, checkpoint, chat_turn_logs), mỗi sự kiện astream_events đi qua TurnEventRouter →
StreamEvent vào asyncio.Queue; generator SSE chỉ đọc queue và gửi. Khách đóng tab giữa chừng → generator bị huỷ nhưng
task nền vẫn chạy xong và vẫn lưu đủ như cũ (vì vậy task mở Session DB RIÊNG, không dùng session của request).

Sự kiện gửi (định dạng SSE chuẩn "event: <tên>\\ndata: <json>\\n\\n", heartbeat ": ping" mỗi HEARTBEAT_SECONDS):
  - status     {"text"}: node bắt đầu ("Đang tìm vé…", "Đang tra cứu chính sách VN, VJ…"), sinh theo hãng
                "Đang viết phần Vietjet…";
  - ui_actions {"ui_actions"}: action giao diện node vừa tạo (chưa có id — id gắn lúc lưu, có trong done);
  - delta      {"text"}: đoạn chữ câu trả lời (graph/stream_format — chỉ từ node final_response);
  - done       ChatResponse (content = bản chuẩn đã hậu xử lý, message_id, ui_actions có id, slots);
  - error      {"message"}: lỗi ngoài graph (DB…), câu thân thiện, không lộ chi tiết. Graph lỗi giữa chừng thì như
                endpoint thường: done mang câu trả lời dự phòng.
Đọc: graph (app.state.flight_graph). Ghi: như ChatService.process_message (messages, conversations, chat_turn_logs).
"""
import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from app.ai_orchestrator.graph.nodes import policy_retrieval_node, pomo_retrieval_node
from app.ai_orchestrator.graph.nodes.final_response_node import AIRLINE_RUN_TAG, PLAN_EVENT
from app.ai_orchestrator.graph.stream_format import KIND_DELTA, StreamFormatter, StreamOutput
from app.database.database import engine
from app.repositories.conversation_repo import ConversationRepository
from app.repositories.message_repo import MessageRepository
from app.schemas.chat_response import ChatResponse
from app.schemas.ui_actions import UI_ACTION, to_client
from app.services.chat_service import ChatService

logger = logging.getLogger(__name__)

# proxy (nginx…) gom body thì khách chỉ thấy chữ khi xong lượt → tắt gom, không cache
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"}
SSE_MEDIA_TYPE = "text/event-stream"
# kết nối im lặng lâu (tìm vé Duffel, rerank) dễ bị proxy / trình duyệt cắt → gửi dòng chú thích giữ kết nối
HEARTBEAT_SECONDS = 15
HEARTBEAT = ": ping\n\n"
FINAL_NODE = "final_response"
NODE_STATUS = {
    "extract_intent": "Đang phân tích câu hỏi…",
    "search_flights": "Đang tìm vé…",
    "filter_sort_flights": "Đang lọc danh sách vé…",
    "analyze_flights": "Đang so sánh các chuyến bay…",
    "policy_retrieval": "Đang tra cứu chính sách {airlines}…",
    "promo_retrieval": "Đang tìm khuyến mãi {airlines}…",
    FINAL_NODE: "Đang soạn câu trả lời…",
}
# node chọn hãng theo task (cùng hàm node dùng để tìm) → dòng trạng thái nêu đúng hãng
AIRLINE_NODES = {"policy_retrieval": policy_retrieval_node, "promo_retrieval": pomo_retrieval_node}
ERROR_MESSAGE = "Xin lỗi, hệ thống đang gặp trục trặc. Bạn thử gửi lại giúp mình nhé."
NOT_FOUND_MESSAGE = "Không tìm thấy hội thoại này."

ServiceFactory = Callable[[], AbstractContextManager[ChatService]]
_END = object()                                 # task nền đã xong → generator dừng
# giữ tham chiếu task nền đang chạy: asyncio chỉ giữ tham chiếu yếu, task không ai giữ có thể bị dọn giữa chừng
_running_turns: set[asyncio.Task] = set()


@dataclass
class StreamEvent:
    """Một sự kiện SSE gửi cho client."""
    name: str                   # status | ui_actions | delta | done | error
    data: dict[str, Any]


def start_stream(service_factory: ServiceFactory, conversation_id: uuid.UUID, user_id: uuid.UUID | None,
                 message: str, ui_context: dict | None) -> AsyncIterator[str]:
    """Khởi động lượt chat ở task nền NGAY (không đợi khách đọc) → generator các khối SSE."""
    queue: asyncio.Queue = asyncio.Queue()
    task = asyncio.create_task(run_turn(service_factory, conversation_id, user_id, message, ui_context, queue))
    _running_turns.add(task)
    task.add_done_callback(_running_turns.discard)
    return sse_stream(queue)


def session_service_factory(graph) -> ServiceFactory:
    """ChatService dùng Session DB riêng của task nền (session của request đóng khi khách ngắt kết nối)."""
    @contextmanager
    def factory():
        """ChatService mở session DB riêng cho task nền."""
        with Session(engine) as session:
            yield ChatService(graph, ConversationRepository(session), MessageRepository(session))
    return factory


async def run_turn(service_factory: ServiceFactory, conversation_id: uuid.UUID, user_id: uuid.UUID | None,
                   message: str, ui_context: dict | None, queue: asyncio.Queue) -> None:
    """Chạy trọn 1 lượt (kể cả khi không còn ai đọc queue), đẩy sự kiện vào queue, cuối cùng đẩy _END."""
    try:
        with service_factory() as service:
            router = TurnEventRouter(str(conversation_id), queue.put_nowait)
            result = await service.process_message(conversation_id, user_id, message, ui_context, on_event=router)
        queue.put_nowait(StreamEvent("done", ChatResponse(**result).model_dump(mode="json")))
    except PermissionError:
        queue.put_nowait(StreamEvent("error", {"message": NOT_FOUND_MESSAGE}))
    except Exception:  # noqa: BLE001 — lỗi ngoài graph (DB…): báo câu thân thiện, chi tiết chỉ ở log
        logger.exception("Lượt chat stream lỗi (conversation %s)", conversation_id)
        queue.put_nowait(StreamEvent("error", {"message": ERROR_MESSAGE}))
    finally:
        queue.put_nowait(_END)


async def sse_stream(queue: asyncio.Queue) -> AsyncIterator[str]:
    """Đọc sự kiện từ hàng đợi và phát SSE, gửi heartbeat khi rảnh."""
    while True:
        try:
            item = await asyncio.wait_for(queue.get(), HEARTBEAT_SECONDS)
        except TimeoutError:
            yield HEARTBEAT
            continue
        if item is _END:
            return
        yield encode_sse(item)


def encode_sse(event: StreamEvent) -> str:
    """Một sự kiện dạng chuỗi SSE."""
    # json.dumps không xuống dòng → 1 dòng "data:" (dữ liệu nhiều dòng phải tách nhiều dòng data theo chuẩn SSE)
    return f"event: {event.name}\ndata: {json.dumps(event.data, ensure_ascii=False)}\n\n"


class TurnEventRouter:
    """Sự kiện astream_events v2 của 1 lượt → StreamEvent (status / ui_actions / delta). Gọi đồng bộ trong vòng
    run_with_trace — không await, không ném lỗi ra ngoài (run_with_trace bắt và ghi log)."""

    def __init__(self, conversation_id: str, emit: Callable[[StreamEvent], None]) -> None:
        """Giữ hàm phát sự kiện và bộ định dạng chữ stream."""
        self.emit = emit
        self.formatter = StreamFormatter(conversation_id)
        self.last_status = ""

    def __call__(self, event: dict) -> None:
        """Nhận sự kiện LangGraph: báo trạng thái khi node bắt đầu, xử lý kết quả khi node xong."""
        kind, name = event["event"], event.get("name")
        node = (event.get("metadata") or {}).get("langgraph_node")
        data = event.get("data") or {}
        if node and name == node and kind == "on_chain_start":
            self._status(status_text(node, data.get("input")))
        elif node and name == node and kind == "on_chain_end":
            self._node_end(node, data.get("output"))
        elif node != FINAL_NODE:
            return
        elif kind == "on_custom_event" and name == PLAN_EVENT:
            self._send(self.formatter.on_plan(data))
        elif kind == "on_chat_model_stream":
            self._send(self.formatter.on_token(chunk_text(data.get("chunk")), airline_of(event)))
        elif kind == "on_chat_model_end":
            self._send(self.formatter.on_llm_end(airline_of(event)))

    def _node_end(self, node: str, output: Any) -> None:
        """Node xong: gửi chữ câu trả lời (final_response) hoặc action giao diện."""
        if not isinstance(output, dict):
            return
        if node == FINAL_NODE:
            self._send(self.formatter.on_final(output.get("response_text") or ""))
            return
        actions = [action for action in output.get("ui_actions") or [] if isinstance(action, dict)]
        if actions:
            self.emit(StreamEvent("ui_actions", {"ui_actions": [client_action(action) for action in actions]}))

    def _send(self, outputs: list[StreamOutput]) -> None:
        """Phát các phần chữ / trạng thái của câu trả lời."""
        for output in outputs:
            if output.kind == KIND_DELTA:
                self.emit(StreamEvent("delta", {"text": output.text}))
            else:
                self._status(output.text)

    def _status(self, text: str | None) -> None:
        """Phát dòng trạng thái nếu khác dòng vừa gửi."""
        if text and text != self.last_status:
            self.last_status = text
            self.emit(StreamEvent("status", {"text": text}))


def status_text(node: str, state: Any) -> str | None:
    """Dòng trạng thái của node, điền tên hãng với node chính sách / khuyến mãi."""
    template = NODE_STATUS.get(node)
    if template is None or node not in AIRLINE_NODES:
        return template
    state = state if isinstance(state, dict) else {}
    node_module = AIRLINE_NODES[node]
    airlines = node_module.target_airlines(node_module.current_task(state), state)
    return template.format(airlines=", ".join(airlines))


def airline_of(event: dict) -> str | None:
    """Mã hãng của lần gọi LLM khi sinh theo hãng (tag final_response_node.AIRLINE_RUN_TAG); 1 lần gọi → None."""
    for tag in event.get("tags") or []:
        if tag.startswith(AIRLINE_RUN_TAG):
            return tag[len(AIRLINE_RUN_TAG):]
    return None


def chunk_text(chunk: Any) -> str:
    """Chữ của 1 token: content là chuỗi, hoặc danh sách khối (vài model trả [{"type": "text", "text": …}])."""
    content = getattr(chunk, "content", "")
    if isinstance(content, str):
        return content
    pieces = [block.get("text", "") if isinstance(block, dict) else str(block) for block in content or []]
    return "".join(pieces)


def client_action(action: dict) -> dict:
    """Action giao diện dạng JSON gửi cho client."""
    return UI_ACTION.dump_python(to_client(action), mode="json")
