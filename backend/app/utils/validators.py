"""
utils/validators.py
Module kiểm tra tính hợp lệ của dữ liệu đầu vào (Validation) trước khi gọi các Service (Duffel API, Qdrant).
Được thiết kế cho kiến trúc Modular Monolith và hỗ trợ Generative UI.
"""
from datetime import datetime
from typing import Tuple, List, Dict, Optional

from app.core.constants import SUPPORTED_AIRLINES, SUPPORTED_AIRLINES_SET
from app.core.constants import now

# Câu lỗi validation (node_results của search_flights, không có thẻ). Đặt tên để graph/response_templates.py nhận ra
# từng loại lỗi → câu trả lời soạn sẵn (final-v1). Đổi câu chữ ở đây = đổi cả nhận dạng bên đó.
MISSING_INFO_PREFIX = "Khách chưa cung cấp đủ "
NO_ADULT = "Mỗi lượt tìm kiếm bắt buộc phải có ít nhất 1 người lớn."
NEED_CHILD_AGE = "Cần xác nhận lại độ tuổi chính xác của trẻ em để áp dụng giá vé ưu đãi nhất."
TOO_MANY_PASSENGERS = "Vượt quá số khách. Hệ thống chỉ hỗ trợ đặt tối đa 9 khách. Vui lòng liên hệ bộ phận đoàn."
INFANTS_OVER_ADULTS = "Số lượng trẻ sơ sinh (infants) không được vượt quá số lượng người lớn (adults)."
MISSING_RETURN_DATE = "Khách muốn bay khứ hồi nhưng chưa cung cấp ngày về."
UNSUPPORTED_AIRLINE_PREFIX = "Hệ thống không hỗ trợ hãng bay "
DEPARTURE_IN_PAST = "Ngày đi (departure_date) nằm trong quá khứ."
RETURN_IN_PAST = "Ngày về (return_date) nằm trong quá khứ."
RETURN_BEFORE_DEPARTURE = "Ngày về không được phép diễn ra trước ngày đi."
BAD_DATE_FORMAT = "Định dạng ngày tháng không hợp lệ (phải là YYYY-MM-DD)."
SAME_PLACE_PREFIX = "Điểm đi và điểm đến trùng nhau: "      # + mã IATA + "."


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
        raw_errors.append(f"{MISSING_INFO_PREFIX}{missing_str}.")

    # Điểm đi trùng điểm đến: trước đây vẫn gọi Duffel → 422 "destination must be different from the origin" → node
    # báo "Lỗi kết nối hệ thống" (mô phỏng người dùng 07/12/2026: khách đổi điểm đến trùng điểm đi; model hiểu
    # "noi bai - tp.hcm" thành SGN → SGN). Không biết trường nào sai → xoá điểm đến để form hỏi lại, câu mẫu nhắc
    # khách gõ lại cả chặng nếu điểm đi chưa đúng.
    if origin and destination and origin.upper() == destination.upper():
        raw_errors.append(f"{SAME_PLACE_PREFIX}{origin.upper()}.")
        state_updates["destination"] = "CLEAR"

    # 2. Logic hành khách
    total_passengers = adults + children + infants

    if adults < 1:
        raw_errors.append(NO_ADULT)
        state_updates["adults"] = 1 

    # Không kèm has_kids: prompt extract để children/infants = null khi cần hỏi lại tuổi
    if need_age_confirmation:
        raw_errors.append(NEED_CHILD_AGE)
    
    if total_passengers > 9:
        raw_errors.append(TOO_MANY_PASSENGERS)
    
    if infants > adults:
        raw_errors.append(INFANTS_OVER_ADULTS)
        state_updates["infants"] = 0 

    # 3. Logic khứ hồi
    if round_trip and not return_date:
        raw_errors.append(MISSING_RETURN_DATE)
    
    # 4. Hãng bay
    for airline in preferred_airlines:
        if airline and airline != "CLEAR" and airline.upper() not in SUPPORTED_AIRLINES_SET:
            raw_errors.append(f"{UNSUPPORTED_AIRLINE_PREFIX}'{airline}'. "
                              f"Chỉ hỗ trợ {', '.join(SUPPORTED_AIRLINES)}.")
            state_updates["preferred_airlines"] = "CLEAR"

    # 5. Logic ngày tháng
    if departure_date: 
        try:
            dep_dt = datetime.strptime(departure_date, "%Y-%m-%d")
            today = now()
            
            if dep_dt.date() < today.date():
                raw_errors.append(DEPARTURE_IN_PAST)
                state_updates["departure_date"] = "CLEAR"
                
            if return_date:
                ret_dt = datetime.strptime(return_date, "%Y-%m-%d")
                if ret_dt.date() < today.date():
                    raw_errors.append(RETURN_IN_PAST)
                    state_updates["return_date"] = "CLEAR"
                if ret_dt.date() < dep_dt.date():
                    raw_errors.append(RETURN_BEFORE_DEPARTURE)
                    state_updates["return_date"] = "CLEAR"
                
        except ValueError:
            raw_errors.append(BAD_DATE_FORMAT)
            state_updates["departure_date"] = "CLEAR"
            if return_date:
                state_updates["return_date"] = "CLEAR"

    is_valid = len(raw_errors) == 0
    return is_valid, raw_errors, state_updates


def is_round_trip_offer(flight_offer: dict, origin: str, destination: str, return_date: Optional[str] = None) -> bool:
    """
    Hàm hậu kiểm dữ liệu từ Duffel API: Xác định xem 1 object vé có thực sự là vé khứ hồi đúng tuyến hay không.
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
