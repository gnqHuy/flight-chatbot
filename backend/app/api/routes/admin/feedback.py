"""
Tab Feedback — đánh giá 👍 / 👎 của người dùng kèm lượt chat, chuyển thành test case intent.
Prefix /api/v1/admin/feedback. Quyền admin gắn ở router gốc; thao tác ghi gọi audit().
Đọc: message_feedback, chat_turn_logs, users. Ghi: data/eval/golden_feedback.json, audit_logs.
"""
import uuid
from datetime import date
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlmodel import Session

from app.api.permissions import AdminUser
from app.database.database import get_session
from app.services.admin import feedback as feedback_service
from app.services.admin import intent_dataset
from app.services.admin.audit import audit

router = APIRouter(prefix="/feedback")
DB = Annotated[Session, Depends(get_session)]

DEFAULT_SIZE, MAX_SIZE = 30, 100


class ToEvalRequest(BaseModel):
    """Body chuyển một đánh giá 👎 thành case kiểm thử intent."""
    type: Literal["intent"]
    expected_extraction: dict = Field(description='{"tasks": [{"intent": ...}]}')


@router.get("")
def list_feedback(db: DB,
                  # int có ge/le (không dùng Literal[-1, 0, 1]: query string "-1" không được đổi sang số → 422)
                  rating: Annotated[int, Query(ge=-1, le=1, description="-1 = 👎, 1 = 👍, 0 = cả hai")] = -1,
                  airline: Optional[str] = None, date_from: Optional[date] = None, date_to: Optional[date] = None,
                  page: Annotated[int, Query(ge=1)] = 1, size: Annotated[int, Query(ge=1, le=MAX_SIZE)] = DEFAULT_SIZE):
    """Danh sách đánh giá của người dùng, lọc theo loại, hãng, thời gian."""
    filters = feedback_service.FeedbackFilters(rating=rating or None, airline=airline, date_from=date_from,
                                               date_to=date_to)
    items, total = feedback_service.list_feedback(db, filters, page, size)
    return {"items": items, "total": total, "page": page, "size": size}


@router.post("/{feedback_id}/to-eval", status_code=status.HTTP_201_CREATED)
def to_eval(feedback_id: uuid.UUID, body: ToEvalRequest, db: DB, user: AdminUser):
    """Chuyển đánh giá 👎 thành case kiểm thử intent trong golden_feedback.json."""
    try:
        case = feedback_service.to_intent_case(db, feedback_id, body.expected_extraction)
        result = {"type": "intent", "case_id": case["id"], "file": str(intent_dataset.DATASET_PATH.name)}
    except feedback_service.FeedbackNotFound as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except intent_dataset.AlreadyConverted as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    except (feedback_service.MissingTurn, intent_dataset.InvalidExtraction) as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    audit(db, user.id, f"feedback.to_eval.{body.type}", target=str(feedback_id), **result)
    return result
