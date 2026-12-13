"""Tab 2, cột 3 — trace của một lượt chat, và "Chạy lại" lượt đó với code hiện tại."""
import logging
import uuid
from datetime import datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import text
from sqlmodel import Session

from app.api.permissions import AdminUser
from app.database.database import get_session
from app.database.models.admin_models import ChatTurnLog
from app.services.admin.audit import audit
from app.services.redis_service import redis_service
from app.services.tracing.trace_collector import outcome_of, run_with_trace
from app.utils.helpers import CLEAR
from app.utils.pii import mask_pii

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/turns")
DB = Annotated[Session, Depends(get_session)]
REPLAY_DAILY_LIMIT = 50


def _turn_or_404(db: Session, turn_id: uuid.UUID) -> ChatTurnLog:
    """Lấy lượt chat theo id hoặc trả 404."""
    turn = db.get(ChatTurnLog, turn_id)
    if turn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Turn not found")
    return turn


@router.get("/{turn_id}")
def get_turn(turn_id: uuid.UUID, user: AdminUser, db: DB, reveal: bool = False):
    """Chi tiết một lượt chat kèm đánh giá và lượt trước / sau trong hội thoại."""
    t = _turn_or_404(db, turn_id)
    fb = db.execute(text("SELECT rating, comment, created_at FROM message_feedback WHERE message_id = :m"),
                    {"m": t.message_id}).mappings().first() if t.message_id else None
    nav = db.execute(text("""
        SELECT (SELECT id FROM chat_turn_logs WHERE conversation_id = :c AND created_at < :t
                ORDER BY created_at DESC LIMIT 1) AS prev_turn_id,
               (SELECT id FROM chat_turn_logs WHERE conversation_id = :c AND created_at > :t
                ORDER BY created_at LIMIT 1) AS next_turn_id"""),
        {"c": t.conversation_id, "t": t.created_at}).mappings().first()
    # chụp TRƯỚC audit: audit() commit → object t hết hạn, model_dump() sau đó trả dict rỗng (thiếu intents, node_spans…
    # → trang trace vỡ khi bấm "Hiện dữ liệu cá nhân", 11/12/2026)
    data = t.model_dump()
    if reveal:
        audit(db, user.id, "pii.reveal", str(turn_id))
    clean = (lambda s: s) if reveal else mask_pii
    data.update(user_message=clean(data["user_message"]), response_text=clean(data["response_text"]),
                final_context=clean(data["final_context"]), feedback=dict(fb) if fb else None,
                revealed=reveal, **dict(nav))
    return data


@router.post("/{turn_id}/replay")
async def replay_turn(turn_id: uuid.UUID, request: Request, user: AdminUser, db: DB):
    """Chạy lại câu hỏi của lượt này trên một thread TẠM, với bộ lọc như lúc đó. Không lưu tin nhắn,
    không ghi chat_turn_logs, không tính vào thống kê. Giới hạn 50 lần/ngày/admin (tốn tiền OpenAI)."""
    t = _turn_or_404(db, turn_id)
    day = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).strftime("%Y%m%d")
    key = f"admin:replay:{user.id}:{day}"
    try:
        used = redis_service.client.incr(key)
        redis_service.client.expire(key, 2 * 86400)
    except Exception:  # noqa: BLE001 — Redis lỗi thì không chặn
        used = 0
    if used > REPLAY_DAILY_LIMIT:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, f"Đã dùng hết {REPLAY_DAILY_LIMIT} lần chạy lại hôm nay")

    graph = request.app.state.flight_graph
    thread_id = f"replay-{uuid.uuid4()}"
    inputs = {"user_message": t.user_message, "node_results": [CLEAR], "tasks": [], "ui_actions": [CLEAR],
              "error_msg": None, "action_targets": {}, "response_text": "",
              "search_filters": dict(t.filters_before or {})}
    final_state, trace = await run_with_trace(graph, inputs, {"configurable": {"thread_id": thread_id},
                                                              "recursion_limit": 15})
    try:  # dọn checkpoint của thread tạm
        await graph.checkpointer.adelete_thread(thread_id)
    except Exception:  # noqa: BLE001
        pass
    audit(db, user.id, "turn.replay", str(turn_id), outcome=outcome_of(final_state, trace))
    return {
        "original": {"response_text": mask_pii(t.response_text), "outcome": t.outcome, "latency_ms": t.latency_ms,
                     "cost_usd": t.cost_usd, "intents": t.intents},
        "replay": {"response_text": mask_pii(final_state.get("response_text") or ""),
                   "outcome": outcome_of(final_state, trace), "latency_ms": trace.latency_ms,
                   "tokens_in": trace.tokens_in, "tokens_out": trace.tokens_out,
                   "cost_usd": round(trace.cost_usd, 6), "intents": trace.intents,
                   "node_spans": trace.node_spans, "retrieved": trace.retrieved, "error": trace.error},
        "replays_left_today": max(REPLAY_DAILY_LIMIT - used, 0) if used else None,
    }
