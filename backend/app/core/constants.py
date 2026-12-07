"""
app/core/constants.py
"""
import os
from datetime import datetime
from zoneinfo import ZoneInfo

SUPPORTED_AIRLINES = ("VN", "VJ")          # đã gỡ Bamboo (QH) khỏi chatbot (kho tri thức không đổi)
SUPPORTED_AIRLINES_SET = frozenset(SUPPORTED_AIRLINES)
AIRLINE_NAMES = {"VN": "Vietnam Airlines", "VJ": "Vietjet"}    # tên hiện cho khách (câu mẫu, bảng so sánh)

AIRLINE_BASE_URLS = {
    "VN": "https://www.vietnamairlines.com",
    "VJ": "https://www.vietjetair.com",
}
AIRLINE_PROMO_LIST_URLS = {
    "VN": "https://www.vietnamairlines.com/vn/vi/monthly-offers",
    "VJ": "https://www.vietjetair.com/vi/news/khuyen-mai-1697696806643/",
}

MAX_HISTORY_TURNS = 6
MAX_STORED_HISTORY = 20          # số lượt lưu trong checkpoint (chặn state phình vô hạn)
MAX_FLIGHTS_RETURNED = 200
COST_PER_TOKEN = 0.0000003

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


class ContextTag:
    """Thẻ nhúng vào context cho LLM ở Final Node (một định nghĩa duy nhất)."""
    FLIGHT_FOUND = "[DỮ LIỆU CHUYẾN BAY TÌM ĐƯỢC]"
    FILTER_APPLIED = "[BỘ LỌC ĐƯỢC ÁP DỤNG]"
    FLIGHT_ANALYSIS = "[DỮ LIỆU SO SÁNH CHUYẾN BAY/HÃNG BAY]"
    PROMO_INFO = "[THÔNG TIN KHUYẾN MÃI TỪ HỆ THỐNG]"
    POLICY_INFO = "[KIẾN THỨC NGHIỆP VỤ CHÍNH SÁCH]"
    OUT_OF_SCOPE = "[CÂU HỎI NGOÀI PHẠM VI HỖ TRỢ]"
    USER_UPDATE = "[CẬP NHẬT TỪ KHÁCH HÀNG]"
    VALIDATION = "[THÔNG TIN ĐẶT VÉ CẦN KHÁCH KIỂM TRA LẠI]"
    SYS_NOT_FOUND = "[KHÔNG TÌM THẤY CHUYẾN BAY]"
    # analyze_flights không biết so chuyến nào → đã hiện form chọn chuyến. Tách khỏi SYS_NOT_FOUND: LLM thấy thẻ
    # "không tìm thấy" thì xin lỗi "không có thông tin" thay vì mời khách tick chọn
    NEED_FLIGHT_SELECTION = "[CẦN KHÁCH CHỌN CHUYẾN]"
    SYS_ERROR = "[TRỤC TRẶC HỆ THỐNG]"
    MISC_INFO = "[THÔNG TIN BỔ SUNG]"
    UI_SHOWN = "[GIAO DIỆN ĐÃ HIỂN THỊ]"
    # policy_retrieval: câu hỏi chính sách về 1 chuyến cụ thể → hạng vé / hành lý của ĐÚNG vé Duffel (code dựng)
    ASKED_FLIGHT = "[THÔNG TIN CHUYẾN KHÁCH HỎI]"      # final node báo LLM các thẻ / form đã có → không lặp lại bằng chữ


class ValidationTag:
    """Thẻ đánh dấu lỗi kiểm tra tham số mà node ghi vào kết quả để final_response nhận ra."""
    MISSING_INFO = "[THIẾU THÔNG TIN]"
    INVALID_AIRLINE = "[HÃNG KHÔNG HỖ TRỢ]"
    NEED_AGE = "[CẦN XÁC NHẬN TUỔI]"
    LIMIT_EXCEEDED = "[VƯỢT QUÁ SỐ KHÁCH]"
    INVALID_PAX = "[SỐ KHÁCH KHÔNG HỢP LỆ]"
    INVALID_DATE = "[NGÀY BAY KHÔNG HỢP LỆ]"


def now() -> datetime:
    """Giờ hiện tại theo giờ VN. Đặt TEST_DATE=YYYY-MM-DD để cố định ngày khi chạy bộ test/đánh giá."""
    raw = os.getenv("TEST_DATE", "").strip()
    if raw:
        try:
            return datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=VN_TZ)
        except ValueError:
            pass
    return datetime.now(VN_TZ)


def now_str() -> str:
    """Thời điểm hiện tại (giờ Việt Nam) dạng chuỗi kèm thứ trong tuần, dùng trong prompt."""
    return now().strftime("%Y-%m-%d %H:%M (%A)")
