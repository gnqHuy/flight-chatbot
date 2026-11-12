"""
Tab Feedback của admin: đánh giá của người dùng (👍 / 👎) kèm lượt chat, và chuyển 1 feedback thành test case:
  - rag    → eval_cases (source="feedback", source_ref = id feedback): câu hỏi + URL đúng / câu trả lời mẫu
  - intent → app/scripts/datasets/golden_feedback.json (xem intent_dataset.py)
Câu hỏi / câu trả lời hiển thị đã che thông tin cá nhân (mask_pii) như tab Hội thoại.
Đọc: message_feedback, chat_turn_logs, users. Ghi: eval_cases, golden_feedback.json.
"""
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import String, cast, func
from sqlmodel import Session, select

from app.database.models.admin_models import ChatTurnLog, EvalCase, MessageFeedback
from app.database.models.user import User
from app.services.admin import intent_dataset
from app.utils.pii import mask_pii

EVAL_SOURCE = "feedback"
ANSWER_PREVIEW_CHARS = 600            # danh sách chỉ cần đoạn đầu câu trả lời; đủ nội dung xem ở trace
LOCAL_TZ = ZoneInfo("Asia/Ho_Chi_Minh")   # "từ ngày / đến ngày" admin chọn là ngày theo giờ Việt Nam


@dataclass
class FeedbackFilters:
    rating: int | None = -1           # None = cả 👍 và 👎
    airline: str | None = None
    date_from: date | None = None
    date_to: date | None = None       # tính cả ngày này


class FeedbackNotFound(LookupError):
    pass


class MissingTurn(ValueError):
    """Feedback của tin nhắn không có chat_turn_logs (lượt cũ trước khi có trace) → không có câu hỏi để tạo case."""


def list_feedback(session: Session, filters: FeedbackFilters, page: int, size: int) -> tuple[list[dict], int]:
    query = _filtered(_feedback_query(), filters)
    total = session.exec(select(func.count()).select_from(query.subquery())).one()
    rows = session.exec(query.order_by(MessageFeedback.created_at.desc()).offset((page - 1) * size).limit(size)).all()
    rag_done = _converted_rag_ids(session, [str(row[0].id) for row in rows])
    intent_done = intent_dataset.converted_feedback_ids()
    return [_feedback_json(*row, rag_done, intent_done) for row in rows], total


def to_rag_case(session: Session, feedback_id: uuid.UUID, expected_urls: list[str],
                reference_answer: str | None) -> EvalCase:
    feedback, turn = _feedback_and_turn(session, feedback_id)
    if _converted_rag_ids(session, [str(feedback.id)]):
        raise intent_dataset.AlreadyConverted("Feedback này đã được chuyển thành eval case (rag)")
    case = EvalCase(question=mask_pii(turn.user_message), airline=_single_airline(turn),
                    category=_used_category(turn), expected_urls=expected_urls, reference_answer=reference_answer,
                    source=EVAL_SOURCE, source_ref=str(feedback.id))
    session.add(case)
    session.commit()
    session.refresh(case)
    return case


def to_intent_case(session: Session, feedback_id: uuid.UUID, expected_extraction: dict) -> dict:
    feedback, turn = _feedback_and_turn(session, feedback_id)
    return intent_dataset.append_case(mask_pii(turn.user_message), expected_extraction, str(feedback.id))


def intent_template(turn: ChatTurnLog) -> dict:
    """Gợi ý ban đầu cho ô "kết quả tách đúng": intent bot đã nhận ra (admin sửa lại cho đúng)."""
    intents = [str(intent).upper() for intent in turn.intents or []] or ["POLICY_QUESTION"]
    return {"tasks": [{"intent": intent, "query_context": mask_pii(turn.user_message), "entities": {}}
                      for intent in intents]}


# ── phụ ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _feedback_query():
    return (select(MessageFeedback, ChatTurnLog, User.email)
            .join(ChatTurnLog, ChatTurnLog.message_id == MessageFeedback.message_id, isouter=True)
            .join(User, User.id == MessageFeedback.user_id, isouter=True))


def _filtered(query, filters: FeedbackFilters):
    if filters.rating is not None:
        query = query.where(MessageFeedback.rating == filters.rating)
    if filters.airline:
        # airlines là mảng JSON ["VJ", "VN"]: so trên dạng chữ (chạy được cả Postgres JSONB lẫn SQLite của test)
        query = query.where(cast(ChatTurnLog.airlines, String).like(f'%"{filters.airline.upper()}"%'))
    if filters.date_from:
        query = query.where(MessageFeedback.created_at >= datetime.combine(filters.date_from, time.min, LOCAL_TZ))
    if filters.date_to:
        next_day = datetime.combine(filters.date_to + timedelta(days=1), time.min, LOCAL_TZ)
        query = query.where(MessageFeedback.created_at < next_day)
    return query


def _feedback_and_turn(session: Session, feedback_id: uuid.UUID) -> tuple[MessageFeedback, ChatTurnLog]:
    feedback = session.get(MessageFeedback, feedback_id)
    if feedback is None:
        raise FeedbackNotFound("Không có feedback này")
    turn = session.exec(select(ChatTurnLog).where(ChatTurnLog.message_id == feedback.message_id)).first()
    if turn is None:
        raise MissingTurn("Lượt chat của feedback này không có trace (chat_turn_logs) — không lấy được câu hỏi")
    return feedback, turn


def _converted_rag_ids(session: Session, feedback_ids: list[str]) -> set[str]:
    if not feedback_ids:
        return set()
    query = select(EvalCase.source_ref).where(EvalCase.source == EVAL_SOURCE).where(EvalCase.source_ref.in_(feedback_ids))
    return set(session.exec(query).all())


def _single_airline(turn: ChatTurnLog) -> str | None:
    airlines = turn.airlines or []
    return airlines[0] if len(airlines) == 1 else None


def _used_category(turn: ChatTurnLog) -> str | None:
    """Category của chunk đầu tiên bot đã dùng (eval_cases.category để lọc / thống kê theo loại)."""
    return next((row.get("category") for row in turn.retrieved or [] if row.get("used") and row.get("category")), None)


def _feedback_json(feedback: MessageFeedback, turn: ChatTurnLog | None, email: str | None,
                   rag_done: set[str], intent_done: set[str]) -> dict:
    answer = mask_pii(turn.response_text) if turn else None
    return {
        "id": str(feedback.id), "rating": feedback.rating, "comment": feedback.comment,
        "created_at": feedback.created_at, "user_email": email, "message_id": str(feedback.message_id),
        "turn_id": str(turn.id) if turn else None,
        "conversation_id": str(turn.conversation_id) if turn else None,
        "question": mask_pii(turn.user_message) if turn else None,
        "answer": answer[:ANSWER_PREVIEW_CHARS] if answer else None,
        "intents": turn.intents if turn else [], "airlines": turn.airlines if turn else [],
        "outcome": turn.outcome if turn else None,
        "retrieved_urls": sorted({row.get("url") for row in (turn.retrieved if turn else []) or [] if row.get("url")}),
        "intent_template": intent_template(turn) if turn else None,
        "converted": {"rag": str(feedback.id) in rag_done, "intent": str(feedback.id) in intent_done},
    }
