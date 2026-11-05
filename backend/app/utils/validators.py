"""
utils/validators.py
Module kiểm tra tính hợp lệ của dữ liệu đầu vào (Validation) trước khi gọi các Service (Duffel API, Qdrant).
Được thiết kế cho kiến trúc Modular Monolith và hỗ trợ Generative UI.
"""
from datetime import datetime, timezone
from typing import Tuple, List, Dict, Optional

from app.core.constants import SUPPORTED_AIRLINES_SET
from app.core.constants import CURRENT_TIME 

def validate_flight_params(search_filters: dict) -> Tuple[bool, List[str], Dict]:
    """
    Kiểm tra tính hợp lệ của tham số tìm kiếm vé (Origin, Dest, Dates, Passengers).
    Trả về: (is_valid, raw_errors, state_updates)
    - state_updates: Chứa các field bị sai cần reset (CLEAR) để UI hiển thị lại Component chọn.
    """
    origin = search_filters.get("origin")
    destination = search_filters.get("destination")
    departure_date = search_filters.get("departure_date")
    return_date = search_filters.get("return_date")
    
    adults = int(search_filters.get("adults", 1) or 1)
    children = int(search_filters.get("children", 0) or 0)
    infants = int(search_filters.get("infants", 0) or 0)
    need_age_confirmation = search_filters.get("need_age_confirmation", False)
    round_trip = search_filters.get("round_trip", False)
    preferred_airlines = search_filters.get("preferred_airlines", [])

    raw_errors = []
    state_updates = {}

    # 1. Kiểm tra trường bắt buộc
    missing_fields = []
    if not origin: missing_fields.append("điểm đi (origin)")
    if not destination: missing_fields.append("điểm đến (destination)")
    if not departure_date: missing_fields.append("ngày đi (departure_date)")

    if missing_fields:
        missing_str = ", ".join(missing_fields)
        raw_errors.append(f"Khách chưa cung cấp đủ {missing_str}.")

    # 2. Logic hành khách
    total_passengers = adults + children + infants
    has_kids = (children > 0 or infants > 0)

    if adults < 1:
        raw_errors.append("Mỗi lượt tìm kiếm bắt buộc phải có ít nhất 1 người lớn.")
        state_updates["adults"] = 1 

    if has_kids and need_age_confirmation:
        raw_errors.append("Cần xác nhận lại độ tuổi chính xác của trẻ em để áp dụng giá vé ưu đãi nhất.")
    
    if total_passengers > 9:
        raw_errors.append("Vượt quá số khách. Hệ thống chỉ hỗ trợ đặt tối đa 9 khách. Vui lòng liên hệ bộ phận đoàn.")
    
    if infants > adults:
        raw_errors.append("Số lượng trẻ sơ sinh (infants) không được vượt quá số lượng người lớn (adults).")
        state_updates["infants"] = 0 

    # 3. Logic khứ hồi
    if round_trip and not return_date:
        raw_errors.append("Khách muốn bay khứ hồi nhưng chưa cung cấp ngày về.")
    
    # 4. Hãng bay
    for airline in preferred_airlines:
        if airline and airline != "CLEAR" and airline.upper() not in SUPPORTED_AIRLINES_SET:
            raw_errors.append(f"Hệ thống không hỗ trợ hãng bay '{airline}'. Chỉ hỗ trợ VN, VJ, QH.")
            state_updates["preferred_airlines"] = "CLEAR"

    # 5. Logic ngày tháng
    if departure_date: 
        try:
            dep_dt = datetime.strptime(departure_date, "%Y-%m-%d")
            today = CURRENT_TIME
            
            if dep_dt.date() < today.date():
                raw_errors.append("Ngày đi (departure_date) nằm trong quá khứ.")
                state_updates["departure_date"] = "CLEAR"
                
            if return_date:
                ret_dt = datetime.strptime(return_date, "%Y-%m-%d")
                if ret_dt.date() < today.date():
                    raw_errors.append("Ngày về (return_date) nằm trong quá khứ.")
                    state_updates["return_date"] = "CLEAR"
                if ret_dt.date() < dep_dt.date():
                    raw_errors.append("Ngày về không được phép diễn ra trước ngày đi.")
                    state_updates["return_date"] = "CLEAR"
                
        except ValueError:
            raw_errors.append("Định dạng ngày tháng không hợp lệ (phải là YYYY-MM-DD).")
            state_updates["departure_date"] = "CLEAR"
            if return_date:
                state_updates["return_date"] = "CLEAR"

    is_valid = len(raw_errors) == 0
    return is_valid, raw_errors, state_updates


def validate_filter_params(params: dict) -> Tuple[bool, List[str]]:
    """
    Kiểm tra các tham số lọc và sắp xếp (Filter & Sort) trước khi xử lý danh sách vé.
    Kế thừa từ bản MCP cũ.
    """
    errors: List[str] = []

    # Kiểm tra Giá
    max_price = params.get("max_price")
    if max_price is not None:
        try:
            if int(max_price) < 0:
                errors.append("Mức giá tối đa (max_price) phải lớn hơn hoặc bằng 0.")
        except (TypeError, ValueError):
            errors.append("Mức giá tối đa (max_price) phải là số nguyên.")

    # Kiểm tra Giờ bay
    start_hour = params.get("start_hour")
    end_hour = params.get("end_hour")
    if start_hour is not None and end_hour is not None:
        try:
            sh, eh = int(start_hour), int(end_hour)
            if not (0 <= sh <= 23) or not (0 <= eh <= 23):
                errors.append("Giờ bay (start_hour, end_hour) phải nằm trong khoảng 0-23.")
            if sh > eh:
                errors.append("Giờ bắt đầu không được lớn hơn giờ kết thúc.")
        except (TypeError, ValueError):
            errors.append("Khung giờ bay phải là số nguyên.")

    # Kiểm tra Sort
    sort_pref = params.get("sort_preference")
    valid_sorts = {"price_asc", "price_desc", "departure_time", "duration_asc", None}
    if sort_pref not in valid_sorts:
        errors.append(f"Tiêu chí sắp xếp không hợp lệ: '{sort_pref}'.")

    return len(errors) == 0, errors


def is_round_trip_offer(flight_offer: dict, origin: str, destination: str, return_date: Optional[str] = None) -> bool:
    """
    Hàm hậu kiểm dữ liệu từ Duffel API: Xác định xem 1 object vé có thực sự là vé khứ hồi đúng tuyến hay không.
    Kế thừa từ bản MCP cũ.
    """
    itineraries = flight_offer.get("itineraries") or []
    if len(itineraries) < 2:
        return False

    outbound = itineraries[0]
    inbound = itineraries[1]

    # Kiểm tra tính logic của sân bay
    outbound_ok = (
        outbound.get("departure", {}).get("iata") == origin and 
        outbound.get("arrival", {}).get("iata") == destination
    )

    inbound_ok = (
        inbound.get("departure", {}).get("iata") == destination and 
        inbound.get("arrival", {}).get("iata") == origin
    )

    if not outbound_ok or not inbound_ok:
        return False

    if return_date:
        inbound_at = inbound.get("departure", {}).get("at", "")
        return inbound_at.startswith(return_date)

    return True