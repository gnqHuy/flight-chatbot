"""
Schema structured output của extract_intent (LLM điền). KHÔNG đặt description / docstring lớp ở đây: quy tắc điền
chỉ nằm trong graph/prompts/extract_prompt.py (một nguồn duy nhất, giống hệt lúc train / test).
extra="forbid" → JSON schema có additionalProperties: false (dùng cho format của Ollama, giai đoạn 5).
Ngày: model trả "+N" hoặc dd/mm[/yyyy], code (helpers.normalize_date) quy ra YYYY-MM-DD.
"""
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.core.enums import AnalysisCriteria, ChatIntent, SortPreference, TravelClass


# Tham số trích từ câu hỏi.
class ExtractedEntities(BaseModel):
    model_config = ConfigDict(extra="forbid")

    origin: Optional[str] = None
    destination: Optional[str] = None
    departure_date: Optional[str] = None
    return_date: Optional[str] = None
    round_trip: Optional[bool] = None

    travel_class: Optional[TravelClass] = None
    adults: Optional[int] = Field(None, ge=1)
    children: Optional[int] = None
    infants: Optional[int] = None
    need_age_confirmation: Optional[bool] = None

    preferred_airlines: Optional[List[str]] = None
    excluded_airlines: Optional[List[str]] = None
    max_price: Optional[int] = None
    non_stop: Optional[bool] = None
    start_hour: Optional[int] = None
    end_hour: Optional[int] = None
    sort_preference: Optional[SortPreference] = None

    compare_flights: Optional[List[str]] = None
    compare_airlines: Optional[List[str]] = None
    analysis_criteria: Optional[List[AnalysisCriteria]] = None

    reset_params: Optional[List[str]] = None

    topic_keyword: Optional[str] = None


# Một tác vụ tách từ câu hỏi: intent, câu truy vấn, tham số.
class Task(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: ChatIntent
    query_context: str
    entities: ExtractedEntities = Field(default_factory=ExtractedEntities)


# Đầu ra của node extract_intent: danh sách tác vụ.
class ExtractionOutput(BaseModel):
    tasks: List[Task]
