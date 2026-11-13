"""
Tab Thử truy vấn — chạy lõi truy xuất của chatbot với câu hỏi bất kỳ, xem MỌI ứng viên + context gửi LLM,
tuỳ chọn xem câu trả lời; lưu thành eval case. Prefix /api/v1/admin/playground.

Tìm kiếm nạp model embed + rerank trên server (lần đầu chậm); with_answer gọi OpenAI (tốn token).
Quyền admin gắn ở router gốc; thao tác ghi (lưu eval case) và gọi LLM ghi audit().
Đọc: Qdrant, flight_promotions. Ghi: eval_cases, audit_logs.
"""
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field, field_validator
from sqlmodel import Session

from app.api.permissions import AdminUser
from app.database.database import get_session
from app.services.admin import playground
from app.services.admin.audit import audit
from app.services.data_pipeline.config import CATEGORY_LABEL
from app.services.data_pipeline.options import DEFAULT_AIRLINES

router = APIRouter(prefix="/playground")
DB = Annotated[Session, Depends(get_session)]

TOP_K_MAX = 50                 # = RAG_CANDIDATES mặc định (số ứng viên hybrid) — chọn nhiều hơn cũng không có thêm
QUERY_MAX_CHARS = 1000


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=QUERY_MAX_CHARS)
    airlines: list[str] = Field(default_factory=list, description="rỗng = mọi hãng")
    categories: list[str] = Field(default_factory=list,
                                  description='rỗng = như node chính sách; ["promotion"] = luồng khuyến mãi')
    scope: Literal["auto", "none", "domestic", "international"] = "auto"
    top_k: Optional[int] = Field(default=None, ge=1, le=TOP_K_MAX, description="rỗng = như node (RAG_TOP_K / 5)")
    with_answer: bool = False

    @field_validator("airlines")
    @classmethod
    def _known_airlines(cls, airlines: list[str]) -> list[str]:
        upper = sorted({code.upper() for code in airlines})
        unknown = set(upper) - set(DEFAULT_AIRLINES)
        if unknown:
            raise ValueError(f"hãng không hợp lệ: {sorted(unknown)}")
        return upper

    @field_validator("categories")
    @classmethod
    def _known_categories(cls, categories: list[str]) -> list[str]:
        unknown = set(categories) - set(CATEGORY_LABEL)
        if unknown:
            raise ValueError(f"category không hợp lệ: {sorted(unknown)}")
        if "promotion" in categories and len(categories) > 1:
            raise ValueError("khuyến mãi là luồng riêng: chọn riêng [\"promotion\"], không trộn category khác")
        return categories


class EvalCaseRequest(BaseModel):
    question: str = Field(min_length=1, max_length=QUERY_MAX_CHARS)
    airline: Optional[str] = None
    category: Optional[str] = None
    expected_urls: list[str] = Field(min_length=1, description="URL / chunk_id chứa đáp án đúng")
    reference_answer: Optional[str] = None


@router.post("/search")
async def search(body: SearchRequest, db: DB, user: AdminUser):
    result = await playground.search(body.query, body.airlines, body.categories, body.scope, body.top_k,
                                     body.with_answer)
    if body.with_answer and result["answer"]:          # gọi LLM tốn tiền → ghi lại ai gọi, bao nhiêu token
        answer = result["answer"]
        audit(db, user.id, "playground.answer", target=body.query[:200], tokens_in=answer["tokens_in"],
              tokens_out=answer["tokens_out"], cost_usd=answer["cost_usd"])
    return result


@router.post("/eval-cases", status_code=status.HTTP_201_CREATED)
def create_eval_case(body: EvalCaseRequest, db: DB, user: AdminUser):
    case = playground.save_eval_case(db, body.question, body.airline, body.category, body.expected_urls,
                                     body.reference_answer)
    audit(db, user.id, "eval_case.create", target=str(case.id), source=case.source, expected_urls=case.expected_urls)
    return {"id": str(case.id), "source": case.source}
