"""
Tab Feedback của admin: đánh giá của người dùng (👍 / 👎) kèm lượt chat, và chuyển 1 feedback thành test case
intent → data/eval/golden_feedback.json (xem intent_dataset.py).
Câu hỏi / câu trả lời hiển thị đã che thông tin cá nhân (mask_pii) như tab Hội thoại.
Đọc: message_feedback, chat_turn_logs, users. Ghi: golden_feedback.json.
"""
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import String, cast, func
from sqlmodel import Session, select

from app.core.enums import ChatIntent
from app.database.models.admin_models import ChatTurnLog, MessageFeedback
from app.database.models.user import User
from app.services.admin import intent_dataset
from app.utils.pii import mask_pii

ANSWER_PREVIEW_CHARS = 600            # danh sách chỉ cần đoạn đầu câu trả lời; đủ nội dung xem ở trace
LOCAL_TZ = ZoneInfo("Asia/Ho_Chi_Minh")   # "từ ngày / đến ngày" admin chọn là ngày theo giờ Việt Nam


@dataclass
class FeedbackFilters:
    """Điều kiện lọc danh sách đánh giá."""
    rating: int | None = -1           # None = cả 👍 và 👎
    airline: str | None = None
    date_from: date | None = None
    date_to: date | None = None       # tính cả ngày này


class FeedbackNotFound(LookupError):
    """Không có đánh giá với id đã cho."""
    pass


class MissingTurn(ValueError):
    """Feedback của tin nhắn không có chat_turn_logs (lượt cũ trước khi có trace) → không có câu hỏi để tạo case."""


def list_feedback(session: Session, filters: FeedbackFilters, page: int, size: int) -> tuple[list[dict], int]:
    """Một trang đánh giá kèm câu hỏi / câu trả lời đã che dữ liệu cá nhân, và tổng số dòng."""
    query = _filtered(_feedback_query(), filters)
    total = session.exec(select(func.count()).select_from(query.subquery())).one()
    rows = session.exec(query.order_by(MessageFeedback.created_at.desc()).offset((page - 1) * size).limit(size)).all()
    intent_done = intent_dataset.converted_feedback_ids()
    return [_feedback_json(*row, intent_done) for row in rows], total


def to_intent_case(session: Session, feedback_id: uuid.UUID, expected_extraction: dict) -> dict:
    """Thêm câu hỏi của lượt bị đánh giá vào bộ case intent với nhãn admin nhập."""
    feedback, turn = _feedback_and_turn(session, feedback_id)
    return intent_dataset.append_case(mask_pii(turn.user_message), expected_extraction, str(feedback.id))


def intent_template(turn: ChatTurnLog) -> dict:
    """Gợi ý ban đầu cho ô "kết quả tách đúng": intent bot đã nhận ra (admin sửa lại cho đúng)."""
    intents = [str(intent) for intent in turn.intents or []] or [ChatIntent.POLICY_QUESTION.value]
    return {"tasks": [{"intent": intent, "query_context": mask_pii(turn.user_message), "entities": {}}
                      for intent in intents]}


# ── phụ ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _feedback_query():
    """Câu truy vấn đánh giá kèm lượt chat và email người đánh giá."""
    return (select(MessageFeedback, ChatTurnLog, User.email)
            .join(ChatTurnLog, ChatTurnLog.message_id == MessageFeedback.message_id, isouter=True)
            .join(User, User.id == MessageFeedback.user_id, isouter=True))


def _filtered(query, filters: FeedbackFilters):
    """Thêm điều kiện lọc theo loại đánh giá, hãng, khoảng ngày."""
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
    """Đánh giá và lượt chat tương ứng; thiếu một trong hai thì báo lỗi."""
    feedback = session.get(MessageFeedback, feedback_id)
    if feedback is None:
        raise FeedbackNotFound("Không có feedback này")
    turn = session.exec(select(ChatTurnLog).where(ChatTurnLog.message_id == feedback.message_id)).first()
    if turn is None:
        raise MissingTurn("Lượt chat của feedback này không có trace (chat_turn_logs) — không lấy được câu hỏi")
    return feedback, turn


def _feedback_json(feedback: MessageFeedback, turn: ChatTurnLog | None, email: str | None,
                   intent_done: set[str]) -> dict:
    """Một đánh giá dạng JSON cho trang admin."""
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
        "converted": {"intent": str(feedback.id) in intent_done},
    }
