from pydantic import BaseModel, Field
from typing import Optional, List
from app.core.enums import AnalysisCriteria, ChatIntent, SortPreference, TravelClass

class ExtractedEntities(BaseModel):
    origin: Optional[str] = Field(None, description="Mã IATA điểm ĐI.")
    destination: Optional[str] = Field(None, description="Mã IATA điểm ĐẾN.")
    departure_date: Optional[str] = Field(None, description="Ngày khởi hành. BẮT BUỘC quy đổi và xuất theo định dạng YYYY-MM-DD. Hãy dùng <current_time> để tính năm nếu khách không nói.")
    return_date: Optional[str] = Field(None, description="Ngày về. BẮT BUỘC quy đổi và xuất theo định dạng YYYY-MM-DD. Hãy dùng <current_time> để tính năm nếu khách không nói.")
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
    
    reset_params: Optional[List[str]] = Field(None, description="Mảng chứa TÊN CÁC BIẾN khách muốn HỦY/XÓA (VD: ['max_price', 'return_date'] nếu khách không muốn khứ hồi hoặc hủy lọc giá).")

    topic_keyword: Optional[str] = Field(None, description="Từ khóa hoặc Chủ đề cốt lõi cần tra cứu (VD: 'hành lý xách tay', 'phụ nữ mang thai', 'vé 0 đồng', 'mã giảm giá').")

class Task(BaseModel):
    intent: ChatIntent = Field(..., description="Phân loại ý định.")
    query_context: str = Field(..., description="Trích NGUYÊN VĂN phần câu nói của khách hàng tương ứng với ý định này (Dùng làm ngữ cảnh).")
    entities: ExtractedEntities = Field(default_factory=ExtractedEntities)

class ExtractionOutput(BaseModel):
    tasks: List[Task] = Field(..., description="Danh sách tác vụ bóc tách.")