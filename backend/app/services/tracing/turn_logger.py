"""
app/services/tracing/turn_logger.py — ghi 1 dòng chat_turn_logs mỗi lượt, chạy NỀN.

Người dùng đã nhận câu trả lời trước khi log được ghi; lỗi khi ghi log chỉ được báo trong log server,
không bao giờ làm hỏng lượt chat.
"""
import asyncio
import logging
import uuid

from sqlmodel import Session

from app.database.database import engine
from app.database.models.admin_models import ChatTurnLog
from app.services.tracing.trace_collector import TurnTrace, outcome_of

logger = logging.getLogger(__name__)
_pending: set[asyncio.Task] = set()   # giữ tham chiếu để task nền không bị thu hồi giữa chừng
MAX_CONTEXT_CHARS = 20000


def _airlines(final_state: dict, trace: TurnTrace) -> list[str]:
    """Các hãng liên quan đến lượt (bộ lọc, so sánh, chunk truy xuất)."""
    found = set((final_state.get("search_filters") or {}).get("preferred_airlines") or [])
    found |= set((final_state.get("action_targets") or {}).get("compare_airlines") or [])
    found |= {r.get("airline") for r in trace.retrieved if r.get("airline")}
    return sorted(a for a in found if a)


def _write(row: ChatTurnLog) -> None:
    """Ghi dòng log lượt chat; lỗi chỉ log, không làm hỏng lượt."""
    try:
        with Session(engine) as s:
            s.add(row)
            s.commit()
    except Exception:  # noqa: BLE001
        logger.exception("Không ghi được chat_turn_logs")


def log_turn(*, conversation_id: uuid.UUID, user_id: uuid.UUID | None, message_id: uuid.UUID | None,
             user_message: str, final_state: dict, trace: TurnTrace) -> None:
    """Ghi nhật ký một lượt chat vào chat_turn_logs."""
    row = ChatTurnLog(
        conversation_id=conversation_id,
        user_id=user_id,
        message_id=message_id,
        user_message=user_message,
        response_text=final_state.get("response_text") or "",
        intents=trace.intents,
        airlines=_airlines(final_state, trace),
        filters_before=trace.filters_before,
        filters_after=dict(final_state.get("search_filters") or {}),
        node_spans=trace.node_spans,
        retrieved=trace.retrieved,
        final_context="\n\n".join(final_state.get("node_results") or [])[:MAX_CONTEXT_CHARS],
        tokens_in=trace.tokens_in,
        tokens_out=trace.tokens_out,
        cost_usd=round(trace.cost_usd, 6),
        latency_ms=trace.latency_ms,
        outcome=outcome_of(final_state, trace),
        error=trace.error or final_state.get("error_msg"),
    )
    task = asyncio.get_running_loop().create_task(asyncio.to_thread(_write, row))
    _pending.add(task)
    task.add_done_callback(_pending.discard)
