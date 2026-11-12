"""
Tab Feedback — đánh giá 👍 / 👎 của người dùng kèm lượt chat, chuyển thành test case (rag / intent).
Prefix /api/v1/admin/feedback. Quyền admin gắn ở router gốc; thao tác ghi gọi audit().
Đọc: message_feedback, chat_turn_logs, users. Ghi: eval_cases / app/scripts/datasets/golden_feedback.json, audit_logs.
"""
import uuid
from datetime import date
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, model_validator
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
    type: Literal["rag", "intent"]
    expected_urls: list[str] = Field(default_factory=list)
    reference_answer: Optional[str] = None
    expected_extraction: Optional[dict] = Field(default=None, description='intent: {"tasks": [{"intent": ...}]}')

    @model_validator(mode="after")
    def _enough_for_type(self):
        if self.type == "rag" and not (self.expected_urls or (self.reference_answer or "").strip()):
            raise ValueError("rag: cần ít nhất 1 URL đúng hoặc câu trả lời mẫu")
        if self.type == "intent" and not self.expected_extraction:
            raise ValueError("intent: cần expected_extraction")
        return self


@router.get("")
def list_feedback(db: DB,
                  # int có ge/le (không dùng Literal[-1, 0, 1]: query string "-1" không được đổi sang số → 422)
                  rating: Annotated[int, Query(ge=-1, le=1, description="-1 = 👎, 1 = 👍, 0 = cả hai")] = -1,
                  airline: Optional[str] = None, date_from: Optional[date] = None, date_to: Optional[date] = None,
                  page: Annotated[int, Query(ge=1)] = 1, size: Annotated[int, Query(ge=1, le=MAX_SIZE)] = DEFAULT_SIZE):
    filters = feedback_service.FeedbackFilters(rating=rating or None, airline=airline, date_from=date_from,
                                               date_to=date_to)
    items, total = feedback_service.list_feedback(db, filters, page, size)
    return {"items": items, "total": total, "page": page, "size": size}


@router.post("/{feedback_id}/to-eval", status_code=status.HTTP_201_CREATED)
def to_eval(feedback_id: uuid.UUID, body: ToEvalRequest, db: DB, user: AdminUser):
    try:
        if body.type == "rag":
            case = feedback_service.to_rag_case(db, feedback_id, body.expected_urls, body.reference_answer)
            result = {"type": "rag", "eval_case_id": str(case.id)}
        else:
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
