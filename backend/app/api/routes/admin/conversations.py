"""Tab 2 — Hội thoại: danh sách (cột 1) và nội dung một hội thoại kèm trace từng lượt (cột 2)."""
from datetime import date
from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text
from sqlmodel import Session

from app.api.permissions import AdminUser
from app.database.database import get_session
from app.services.admin.audit import audit
from app.services.admin.stats_service import resolve_period, to_utc_range
from app.utils.pii import mask_pii

router = APIRouter(prefix="/conversations")
DB = Annotated[Session, Depends(get_session)]

_LIST_SQL = """
WITH t AS (
    SELECT conversation_id, count(*) AS turns, bool_or(outcome = 'error') AS has_error,
           bool_or(outcome = 'not_found') AS has_not_found, max(latency_ms) AS max_latency_ms,
           sum(cost_usd) AS cost_usd
    FROM chat_turn_logs GROUP BY conversation_id),
main_intent AS (
    SELECT conversation_id, mode() WITHIN GROUP (ORDER BY i) AS intent
    FROM chat_turn_logs, jsonb_array_elements_text(intents) i GROUP BY conversation_id),
air AS (
    SELECT conversation_id, array_agg(DISTINCT a ORDER BY a) AS airlines
    FROM chat_turn_logs, jsonb_array_elements_text(airlines) a GROUP BY conversation_id),
down AS (
    SELECT l.conversation_id, count(*) AS downs
    FROM message_feedback f JOIN chat_turn_logs l ON l.message_id = f.message_id
    WHERE f.rating < 0 GROUP BY l.conversation_id)
SELECT c.id, c.title, c.created_at, c.updated_at, u.email AS user_email,
       (SELECT count(*) FROM messages m WHERE m.conversation_id = c.id) AS messages,
       coalesce(t.turns, 0) AS turns, coalesce(t.has_error, false) AS has_error,
       coalesce(t.has_not_found, false) AS has_not_found, coalesce(down.downs, 0) AS downs,
       t.max_latency_ms, coalesce(t.cost_usd, 0) AS cost_usd, mi.intent AS main_intent,
       coalesce(air.airlines, ARRAY[]::text[]) AS airlines, count(*) OVER () AS total
FROM conversations c
LEFT JOIN users u ON u.id = c.user_id
LEFT JOIN t ON t.conversation_id = c.id
LEFT JOIN main_intent mi ON mi.conversation_id = c.id
LEFT JOIN air ON air.conversation_id = c.id
LEFT JOIN down ON down.conversation_id = c.id
WHERE c.updated_at >= :start AND c.updated_at < :end
  AND (CAST(:q AS text) IS NULL OR c.title ILIKE :q_like OR u.email ILIKE :q_like OR EXISTS (
        SELECT 1 FROM messages m WHERE m.conversation_id = c.id AND m.content ILIKE :q_like))
  AND (CAST(:outcome AS text) IS NULL
       OR (:outcome = 'error' AND t.has_error) OR (:outcome = 'not_found' AND t.has_not_found))
  AND (CAST(:feedback AS text) IS NULL OR (:feedback = 'down' AND down.downs > 0))
  AND (CAST(:intent AS text) IS NULL OR EXISTS (
        SELECT 1 FROM chat_turn_logs l WHERE l.conversation_id = c.id AND jsonb_exists(l.intents, CAST(:intent AS text))))
  AND (CAST(:airline AS text) IS NULL OR CAST(:airline AS text) = ANY(air.airlines))
  AND (CAST(:min_latency_ms AS int) IS NULL OR t.max_latency_ms >= CAST(:min_latency_ms AS int))
ORDER BY c.updated_at DESC
LIMIT :size OFFSET :offset
"""


@router.get("")
def list_conversations(
    db: DB,
    q: Optional[str] = None,
    outcome: Optional[Literal["error", "not_found"]] = None,
    feedback: Optional[Literal["down"]] = None,
    intent: Optional[str] = None,
    airline: Annotated[Optional[str], Query(pattern="^(VN|VJ)$")] = None,
    min_latency_ms: Optional[int] = None,
    date_from: Annotated[Optional[date], Query(alias="from")] = None,
    date_to: Annotated[Optional[date], Query(alias="to")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 30,
):
    """Danh sách lượt chat để admin tra cứu, lọc theo kết quả, đánh giá, intent, hãng, độ trễ, thời gian."""
    start, end = to_utc_range(*resolve_period(date_from, date_to, 30))
    rows = [dict(r._mapping) for r in db.execute(text(_LIST_SQL), {
        "start": start, "end": end, "q": q, "q_like": f"%{q}%" if q else None, "outcome": outcome,
        "feedback": feedback, "intent": intent, "airline": airline, "min_latency_ms": min_latency_ms,
        "size": size, "offset": (page - 1) * size})]
    total = rows[0]["total"] if rows else 0
    for r in rows:
        r.pop("total", None)
        r["cost_usd"] = float(r["cost_usd"] or 0)
    return {"items": rows, "total": total, "page": page, "size": size}


@router.get("/{conversation_id}")
def get_conversation(conversation_id: UUID, user: AdminUser, db: DB, reveal: bool = False):
    """Nội dung hội thoại; mỗi câu trả lời của bot kèm turn_id + tóm tắt trace + phản hồi của người dùng.
    Dữ liệu cá nhân được che; ?reveal=true để xem bản gốc (ghi audit)."""
    convo = db.execute(text("""
        SELECT c.id, c.title, c.created_at, c.updated_at, c.is_active, u.email AS user_email, u.id AS user_id
        FROM conversations c LEFT JOIN users u ON u.id = c.user_id WHERE c.id = :id"""),
        {"id": conversation_id}).mappings().first()
    if convo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    msgs = db.execute(text("""
        SELECT m.id, m.role, m.content, m.action, m.created_at,
               l.id AS turn_id, l.outcome, l.latency_ms, l.cost_usd, l.intents,
               f.rating AS feedback_rating, f.comment AS feedback_comment
        FROM messages m
        LEFT JOIN chat_turn_logs l ON l.message_id = m.id
        LEFT JOIN message_feedback f ON f.message_id = m.id
        WHERE m.conversation_id = :id ORDER BY m.created_at"""), {"id": conversation_id}).mappings().all()
    if reveal:
        audit(db, user.id, "pii.reveal", str(conversation_id))
    clean = (lambda s: s) if reveal else mask_pii
    messages = []
    for m in msgs:
        item = dict(m)
        item["role"] = str(getattr(item["role"], "value", item["role"])).lower()
        item["content"] = clean(item["content"])
        item["cost_usd"] = float(item["cost_usd"]) if item["cost_usd"] is not None else None
        messages.append(item)
    return {**dict(convo), "messages": messages, "revealed": reveal}
