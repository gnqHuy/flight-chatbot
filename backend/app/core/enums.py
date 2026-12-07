"""Các enum dùng chung giữa graph, schema và API: vai trò tin nhắn, loại giao diện, intent, hạng vé, kiểu sắp xếp,
lý do bỏ trang."""
from enum import Enum

# Vai trò người gửi tin nhắn.
class ChatRole(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"

# Loại thành phần giao diện mà frontend hiển thị kèm tin nhắn.
class ComponentType(str, Enum):
    NONE = "none"
    ERROR = "error"
    FLIGHT_LIST = "flight_list"
    REQUIRE_FLIGHT_SELECTION = "require_flight_selection"
    APPLY_FILTERS = "apply_filters"
    # Generative UI (đợt A-1) — luật trong node sinh ra, không do LLM quyết định
    REQUIRE_LOCATION = "require_location"
    REQUIRE_AGE_CONFIRMATION = "require_age_confirmation"
    REQUIRE_DATE = "require_date"
    SHOW_PROMO_CARD = "show_promo_card"
    SHOW_SOURCES = "show_sources"

# Loại tác vụ mà extract_intent tách ra từ câu hỏi.
class ChatIntent(str, Enum):
    SEARCH_FLIGHT = "search_flight"
    ANALYZE_FLIGHTS = "analyze_flights"
    FILTER_SORT_FLIGHTS = "filter_sort_flights"
    POLICY_QUESTION = "policy_question"
    PROMO_SEARCH = "promo_search"
    OUT_OF_SCOPE = "out_of_scope"

# Hạng ghế khi tìm vé.
class TravelClass(str, Enum):
    ECONOMY = "ECONOMY"
    BUSINESS = "BUSINESS"
    FIRST = "FIRST"
    PREMIUM_ECONOMY = "PREMIUM_ECONOMY"

# Kiểu sắp xếp danh sách chuyến bay.
class SortPreference(str, Enum):
    PRICE_ASC = "price_asc"
    PRICE_DESC = "price_desc"
    DEPARTURE_TIME = "departure_time"
    ARRIVAL_TIME = "arrival_time"
    DURATION_ASC = "duration_asc"      # bay nhanh nhất / ít giờ nhất

# Tiêu chí khách muốn so sánh khi phân tích chuyến bay.
class AnalysisCriteria(str, Enum):
    PRICE = "PRICE"              
    DURATION = "DURATION"        
    SERVICE = "SERVICE"          
    AIRCRAFT = "AIRCRAFT"
    BAGGAGE = "BAGGAGE"
    TIME = "TIME"                
    FLEXIBILITY = "FLEXIBILITY"  
    AIRLINE_REPUTATION = "AIRLINE" 

class UrlCategory(str, Enum):
    """Loại nội dung của 1 URL (xem data_pipeline/steps/importer.py — phần phân loại). Lưu dạng VARCHAR, không dùng ENUM Postgres."""
    POLICY = "policy"                # chính sách, quy định
    SERVICE = "service"              # dịch vụ, FAQ, hướng dẫn
    TRAVEL_TIP = "travel_tip"        # cẩm nang dạng thủ tục bay
    NOTICE = "notice"                # thông báo khai thác (có hạn)
    LOYALTY = "loyalty"              # hội viên
    PROMOTION = "promotion"          # khuyến mãi (có hạn)
    AIRPORT_GUIDE = "airport_guide"  # hướng dẫn sân bay
    ROUTE = "route"                  # trang chặng bay (để trích dữ kiện sau)
    DESTINATION = "destination"      # cẩm nang điểm đến
    EXCLUDE = "exclude"              # không nạp


class StageStatus(str, Enum):
    """Trạng thái 1 URL trong pipeline xây kho tri thức (crawler_staging.status)."""
    FETCHED = "FETCHED"
    EXTRACTED = "EXTRACTED"
    SKIPPED = "SKIPPED"              # cố ý bỏ: xem skip_reason
    FORMATTED = "FORMATTED"
    NEEDS_REVIEW = "NEEDS_REVIEW"    # LLM format có dấu hiệu sai (số liệu không có trong nguồn...)
    CHUNKED = "CHUNKED"
    INDEXED = "INDEXED"
    ERROR = "ERROR"                  # xem error_stage


# Lý do pipeline bỏ qua một trang khi xây dựng kho tri thức.
class SkipReason(str, Enum):
    HUB = "HUB"                      # trang chỉ có link điều hướng
    EMPTY = "EMPTY"                  # gần như không có chữ
    IMAGE_ONLY = "IMAGE_ONLY"        # nội dung nằm trong ảnh
    DUPLICATE = "DUPLICATE"          # trùng nội dung với URL khác (duplicate_of_url_id)
    LLM_EMPTY = "LLM_EMPTY"          # LLM đánh giá không có thông tin thực chất
    NOT_VIETNAMESE = "NOT_VIETNAMESE"
    EXPIRED = "EXPIRED"              # khuyến mãi/thông báo đã hết hạn → không nạp Qdrant (vẫn giữ dữ liệu)
