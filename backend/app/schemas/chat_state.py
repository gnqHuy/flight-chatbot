"""
Schema structured output của extract_intent (LLM điền) — description là phần mô tả trường model đọc được.
Ngày: model trả "+N" hoặc dd/mm[/yyyy], code (helpers.normalize_date) quy ra YYYY-MM-DD.
"""
from pydantic import BaseModel, Field
from typing import Optional, List
from app.core.enums import AnalysisCriteria, ChatIntent, SortPreference, TravelClass

class ExtractedEntities(BaseModel):
    origin: Optional[str] = Field(None, description="Mã IATA điểm ĐI.")
    destination: Optional[str] = Field(None, description="Mã IATA điểm ĐẾN.")
    departure_date: Optional[str] = Field(None, description="Ngày đi: '+N' (số ngày từ hôm nay) hoặc 'dd/mm[/yyyy]'.")
    return_date: Optional[str] = Field(None, description="Ngày về: '+N' (số ngày từ hôm nay) hoặc 'dd/mm[/yyyy]'.")
    round_trip: Optional[bool] = Field(None, description="True nếu là vé khứ hồi.")
    
    travel_class: Optional[TravelClass] = Field(None, description="Hạng ghế.")
    adults: Optional[int] = Field(None, ge=1)
    children: Optional[int] = Field(None)
    infants: Optional[int] = Field(None)
    need_age_confirmation: Optional[bool] = Field(None, description="True NẾU có trẻ em mà KHÔNG rõ tuổi.")
    
    preferred_airlines: Optional[List[str]] = Field(None, description="Mã hãng bay khách CHỈ ĐỊNH MUỐN.")
    excluded_airlines: Optional[List[str]] = Field(None, description="Mã hãng bay khách MUỐN BỎ/KHÔNG ĐI.") 
    max_price: Optional[int] = Field(None, description="Mức giá tối đa.")
    non_stop: Optional[bool] = Field(None, description="True nếu bay thẳng.")
    start_hour: Optional[int] = Field(None, description="Giờ bay sớm nhất.")
    end_hour: Optional[int] = Field(None, description="Giờ bay muộn nhất.")
    sort_preference: Optional[SortPreference] = Field(None)
    
    compare_flights: Optional[List[str]] = Field(None, description="MÃ CHUYẾN BAY (VD: VN123) cần so sánh.")
    compare_airlines: Optional[List[str]] = Field(None, description="Mã hãng bay cần so sánh chung.")
    analysis_criteria: Optional[List[AnalysisCriteria]] = Field(None)
    
    reset_params: Optional[List[str]] = Field(None, description="Tên biến khách muốn huỷ, VD ['max_price', 'return_date'].")

    topic_keyword: Optional[str] = Field(None, description="Chủ đề cần tra cứu, VD 'hành lý xách tay', 'vé 0 đồng'.")

class Task(BaseModel):
    intent: ChatIntent = Field(..., description="Phân loại ý định.")
    query_context: str = Field(..., description="Trích nguyên văn phần câu của khách ứng với ý định này.")
    entities: ExtractedEntities = Field(default_factory=ExtractedEntities)

class ExtractionOutput(BaseModel):
    tasks: List[Task] = Field(..., description="Danh sách tác vụ bóc tách.")