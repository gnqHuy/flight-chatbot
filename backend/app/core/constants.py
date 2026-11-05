from datetime import datetime, timezone
import logging

SUPPORTED_AIRLINES = ["VN", "VJ", "QH"]
SUPPORTED_AIRLINES_SET = set(SUPPORTED_AIRLINES)

AIRLINE_BASE_URLS = {
    "VN": "https://www.vietnamairlines.com",
    "VJ": "https://www.vietjetair.com",
    "QH": "https://www.bambooairways.com"
}

AIRLINE_PROMO_LIST_URLS = {
    "VN": "https://www.vietnamairlines.com/vn/vi/monthly-offers",
    "VJ": "https://www.vietjetair.com/vi/news/khuyen-mai-1697696806643/",
    "QH": "https://www.bambooairways.com/vn/vi/explore/offers"
}

class ContextTag:
    """Quy chuẩn Thẻ (Tags) nhúng vào Context cho LLM đọc trong Final Node"""
    FLIGHT_FOUND = "[DỮ LIỆU CHUYẾN BAY TÌM ĐƯỢC]"
    FILTER_APPLIED = "[BỘ LỌC ĐƯỢC ÁP DỤNG]"
    FLIGHT_ANALYSIS = "[DỮ LIỆU SO SÁNH CHUYẾN BAY/HÃNG BAY]"
    PROMO_INFO = "[THÔNG TIN KHUYẾN MÃI TỪ HỆ THỐNG]"
    POLICY_INFO = "[KIẾN THỨC NGHIỆP VỤ CHÍNH SÁCH]"
    OUT_OF_SCOPE = "[CÂU HỎI NGOÀI PHẠM VI HỖ TRỢ]"
    
    USER_UPDATE = "[CẬP NHẬT TỪ KHÁCH HÀNG]"
    VALIDATION = "[THÔNG TIN ĐẶT VÉ CẦN KHÁCH KIỂM TRA LẠI]"
    SYS_NOT_FOUND = "[KHÔNG TÌM THẤY CHUYẾN BAY]"
    SYS_ERROR = "[TRỤC TRẶC HỆ THỐNG]"
    MISC_INFO = "[THÔNG TIN BỔ SUNG]"

class ValidationTag:
    """Quy chuẩn phân loại lỗi khi Validate (Dùng chung với LLMTag.VALIDATION)"""
    MISSING_INFO = "[THIẾU THÔNG TIN]"
    INVALID_AIRLINE = "[HÃNG KHÔNG HỖ TRỢ]"
    NEED_AGE = "[CẦN XÁC NHẬN TUỔI]"
    LIMIT_EXCEEDED = "[VƯỢT QUÁ SỐ KHÁCH]"
    INVALID_PAX = "[SỐ KHÁCH KHÔNG HỢP LỆ]"
    INVALID_DATE = "[NGÀY BAY KHÔNG HỢP LỆ]"

# CURRENT_TIME = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
CURRENT_TIME = datetime(2026, 5, 15, 0, 0)
CURRENT_TIME_STR = CURRENT_TIME.strftime("%Y-%m-%d %H:%M")
MAX_HISTORY_TURNS = 6
MAX_FLIGHTS_RETURNED = 200


import os
import logging
from datetime import datetime, timezone

from dotenv import load_dotenv

load_dotenv(override=True)

SUPPORTED_AIRLINES = ["VN", "VJ", "QH"]

OPENAI_API_KEY        = os.getenv("OPENAI_API_KEY", "")
KNOWLEDGE_DATABASE_URL = os.getenv("KNOWLEDGE_DATABASE_URL", "")

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8002"))

COST_PER_TOKEN = 0.0000003

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

logger = logging.getLogger("mcp-knowledge")

class ContextTag:
    PROMO_INFO    = "[THÔNG TIN KHUYẾN MÃI TỪ HỆ THỐNG]"
    POLICY_INFO   = "[KIẾN THỨC NGHIỆP VỤ CHÍNH SÁCH]"
    SYS_NOT_FOUND = "[KHÔNG TÌM THẤY DỮ LIỆU]"
    SYS_ERROR     = "[TRỤC TRẶC HỆ THỐNG]"

def get_current_time() -> datetime:
    raw = os.getenv("TEST_DATE", "").strip()

    if raw:
        try:
            return datetime.strptime(raw, "%Y-%m-%d")
        except ValueError:
            pass

    return datetime.now(timezone.utc)


def get_current_time_str() -> str:
    return get_current_time().strftime("%Y-%m-%d %H:%M")
