"""
scripts/maintenance/run_duffel_search_e2e.py (trước là app/scripts/test_flight_pipeline.py — đổi tên để pytest không gom nhầm)
Kịch bản kiểm thử End-to-End (E2E) toàn diện cho luồng Flight Service mới.
GỌI DUFFEL + REDIS THẬT — chạy tay: python -m scripts.maintenance.run_duffel_search_e2e (trong thư mục backend).
Mô phỏng hành vi: Nhập sai -> Tìm vé (API) + lưu Redis -> Dựng context so sánh hãng.
Bước Cache Recovery / Core Params cũ đã bỏ (07/12/2026): app gỡ app/utils/cache_manager.py và redis_service.save_raw.
"""
import asyncio
import logging
from datetime import datetime, timedelta

# Import toàn bộ các module Backend mới của bạn
from app.services.flight_service import flight_service
from app.services.redis_service import redis_service
from app.utils.validators import validate_flight_params
from app.utils.flight_analysis import build_analysis_context

# Cấu hình Logger đẹp mắt
logging.basicConfig(
    level=logging.INFO,
    format="\n%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S"
)
logger = logging.getLogger("TestRunner")

# ----------------- BIẾN MÔ PHỎNG -----------------
# Tính ngày đi là 5 ngày sau, ngày về là 8 ngày sau kể từ hôm nay
today = datetime.now()
dep_date = (today + timedelta(days=5)).strftime("%Y-%m-%d")
ret_date = (today + timedelta(days=8)).strftime("%Y-%m-%d")

async def run_tests():
    logger.info("🚀 BẮT ĐẦU KIỂM THỬ TOÀN DIỆN LUỒNG ĐẶT VÉ (MODULAR MONOLITH)")

    # =========================================================================
    # BƯỚC 1: KIỂM TRA VALIDATION (BẮT LỖI NGƯỜI DÙNG)
    # =========================================================================
    logger.info("================== BƯỚC 1: VALIDATION ==================")
    
    # Kịch bản 1: User nhập thiếu điểm đến và ngày đi trong quá khứ
    bad_params = {
        "origin": "HAN", 
        # Cố tình thiếu destination
        "departure_date": "2020-01-01", # Quá khứ
        "adults": 1,
        "infants": 2 # Lỗi: Sơ sinh > Người lớn
    }
    logger.info(f"[Test 1.1] Chạy Validator với Data Lỗi: {bad_params}")
    
    is_valid, errors, updates = validate_flight_params(bad_params)
    logger.info(f" -> Hợp lệ: {is_valid}")
    logger.info(f" -> Danh sách lỗi bắt được:\n" + "\n".join(errors))
    logger.info(f" -> Biến cần xóa (để kích hoạt UI): {updates}")
    
    assert not is_valid, "❌ Lỗi: Validator để lọt dữ liệu sai!"
    logger.info("✅ PASS: Validator đã bắt chính xác các lỗi cơ bản.")

    # =========================================================================
    # BƯỚC 2: TÌM VÉ BẰNG DUFFEL API (ASYNC) + LƯU REDIS
    # =========================================================================
    logger.info("================== BƯỚC 2: API & REDIS ==================")
    
    good_params = {
        "origin": "HAN",
        "destination": "SGN",
        "departure_date": dep_date,
        "return_date": ret_date,
        "round_trip": True,
        "adults": 1
    }
    
    logger.info(f"[Test 2.1] Gọi Duffel API (Khứ hồi HAN->SGN ngày {dep_date} về {ret_date})")
    
    try:
        flights = await flight_service.search_flights(**good_params, max_offers=20)
        logger.info(f" -> Duffel API trả về: {len(flights)} vé hợp lệ.")
        
        assert len(flights) > 0, "❌ Lỗi: Không tìm thấy vé nào từ API."
        
        # In thử cấu trúc 1 vé xem hàm flight_parser.py có parse chuẩn không
        first_flight = flights[0]
        logger.info(f" -> Check Parse Data Vé 1: Giá={first_flight.get('price')} {first_flight.get('currency')}, Hãng={first_flight.get('airlines')}")
        
    except Exception as e:
        logger.error(f"❌ Lỗi khi gọi Duffel API: {e}")
        return

    logger.info("[Test 2.2] Lưu dữ liệu vào Redis Cache")
    search_id = redis_service.save_flight_offers(flights)
    
    logger.info(f" -> Đã lưu thành công vào Redis với ID: {search_id}")
    logger.info("✅ PASS: API Async và Redis hoạt động ổn định.")

    # =========================================================================
    # BƯỚC 3: PHÂN TÍCH CHUYẾN BAY (BUILD CONTEXT)
    # =========================================================================
    logger.info("================== BƯỚC 3: CONTEXT BUILDER ==================")
    
    logger.info("[Test 3.1] Trích xuất Context (Ví dụ: So sánh Vietnam Airlines và Vietjet)")
    context_str = build_analysis_context(
        flights=flights, 
        target_airlines=["VN", "VJ"]
    )
    logger.info(" -> Kết quả Context trả về cho LLM:")
    print("-" * 50)
    print(context_str)
    print("-" * 50)
    
    assert "[VÉ ĐẠI DIỆN RẺ NHẤT CỦA CÁC HÃNG]" in context_str, "❌ Lỗi: Không build được Context so sánh hãng."
    logger.info("✅ PASS: Hàm Build Context hoạt động tốt.")

    logger.info("🎉 TẤT CẢ CÁC BÀI TEST END-TO-END ĐÃ VƯỢT QUA! LUỒNG MỚI ĐÃ SẴN SÀNG SỬ DỤNG.")

# Chạy test (Vì chạy Async)
if __name__ == "__main__":
    asyncio.run(run_tests())