"""
utils/flight_parser.py
Parse dữ liệu thô từ Duffel API thành Dictionary chuẩn hóa dùng cho toàn hệ thống.
Áp dụng nguyên tắc 'None-safe' để tránh sập ứng dụng khi API thiếu trường dữ liệu.
"""
from datetime import datetime, timezone
import logging
from app.core.i18n_service import i18n
from app.core.constants import SUPPORTED_AIRLINES

logger = logging.getLogger(__name__)

def _safe_get(obj: dict, *keys, default=None):
    """
    Hàm lấy nested key an toàn. 
    Thay vì dùng dict.get().get() dễ gây lỗi AttributeError khi gặp giá trị None.
    """
    for k in keys:
        if not isinstance(obj, dict):
            return default
        obj = obj.get(k)
        if obj is None:
            return default
    return obj

def _parse_duration(raw_duration: str) -> str:
    """Chuyển đổi PT2H30M -> 2h 30m"""
    if not raw_duration:
        return "N/A"
    return raw_duration.replace("PT", "").replace("H", "h ").replace("M", "m").lower().strip()

def _calc_layover(seg: dict, next_seg: dict) -> str | None:
    """Tính toán thời gian dừng (layover) giữa 2 chặng bay."""
    try:
        arr = datetime.strptime(seg["arriving_at"], "%Y-%m-%dT%H:%M:%S")
        dep = datetime.strptime(next_seg["departing_at"], "%Y-%m-%dT%H:%M:%S")
        mins = int((dep - arr).total_seconds() / 60)
        h, m = divmod(mins, 60)
        return f"{h}h {m}m" if h > 0 else f"{m}m"
    except Exception as e:
        logger.warning(f"Lỗi tính layover: {e}")
        return None

def format_duffel_flight_display(raw_offer: dict, lang: str = "vi") -> dict | None:
    """
    Parse 1 raw Duffel offer -> clean flight dict.
    Trả về None nếu lỗi nghiêm trọng (thiếu giá vé), tránh đẩy rác vào Frontend.
    """
    try:
        # 1. Các thông số giá cả cơ bản
        grand_total = float(raw_offer["total_amount"])
        base_price = float(raw_offer.get("base_amount", 0))
        tax_and_fees = float(raw_offer.get("tax_amount", 0))
        currency = raw_offer.get("total_currency", "VND")

        last_ticketing = _safe_get(raw_offer, "payment_requirements", "payment_required_by", default="N/A")
        validating_airline = _safe_get(raw_offer, "owner", "iata_code", default="UNKNOWN")
        bookable_seats = "N/A"

        # 2. Xử lý thông tin hạng ghế và hành lý (Lấy từ slice đầu tiên)
        first_slice = (raw_offer.get("slices") or [{}])[0]
        first_segment = (first_slice.get("segments") or [{}])[0]
        first_passenger = (first_segment.get("passengers") or [{}])[0]

        cabin = (first_passenger.get("cabin_class") or "ECONOMY").upper()
        fare_option = first_slice.get("fare_brand_name") or "STANDARD"

        baggages = first_passenger.get("baggages") or []
        checked_qty = sum(bag.get("quantity", 0) for bag in baggages if bag.get("type") == "checked")
        carry_on_qty = sum(bag.get("quantity", 0) for bag in baggages if bag.get("type") == "carry_on")

        checked_str = f"{checked_qty} kiện" if checked_qty > 0 else "Không kèm ký gửi"
        cabin_str = f"{carry_on_qty} kiện" if carry_on_qty > 0 else "Không kèm xách tay"

        all_airlines = set()
        parsed_itineraries = []

        # 3. Duyệt qua từng hành trình (Chiều đi / Chiều về)
        for slc in raw_offer.get("slices", []):
            segments = slc.get("segments") or []
            if not segments:
                continue

            first_seg = segments[0]
            last_seg = segments[-1]
            num_stops = len(segments) - 1
            
            formatted_duration = _parse_duration(slc.get("duration", ""))
            
            # Flight number đại diện cho cả hành trình
            mc_code = _safe_get(first_seg, "marketing_carrier", "iata_code", default="XX")
            mc_num = first_seg.get("marketing_carrier_flight_number") or ""
            slice_fn = f"{mc_code}{mc_num}"

            detailed_segments = []
            # 4. Duyệt qua từng chặng bay nhỏ (Transit)
            for i, seg in enumerate(segments):
                carrier_code = _safe_get(seg, "marketing_carrier", "iata_code", default="XX")
                operating_carrier = _safe_get(seg, "operating_carrier", "iata_code", default=carrier_code)
                all_airlines.add(carrier_code)
                is_codeshare = carrier_code != operating_carrier
                
                layover_time = _calc_layover(seg, segments[i + 1]) if i < len(segments) - 1 else None
                seg_pax = (seg.get("passengers") or [{}])[0]
                
                detailed_segments.append({
                    "carrierCode": carrier_code,
                    "operatingCarrier": operating_carrier,
                    "isCodeshare": is_codeshare,
                    "flightNumber": f"{carrier_code}{seg.get('marketing_carrier_flight_number', '')}",
                    "aircraft": _safe_get(seg, "aircraft", "iata_code", default="N/A"),
                    "duration": _parse_duration(seg.get("duration", "")),
                    "layoverTime": layover_time,
                    "cabin": (seg_pax.get("cabin_class") or cabin).upper(),
                    "bookingClass": seg_pax.get("fare_basis_code", "N/A"),
                    "departure": {
                        "iata": _safe_get(seg, "origin", "iata_code"),
                        "at": seg.get("departing_at", "N/A"),
                        "terminal": seg.get("origin_terminal", "N/A")
                    },
                    "arrival": {
                        "iata": _safe_get(seg, "destination", "iata_code"),
                        "at": seg.get("arriving_at", "N/A"),
                        "terminal": seg.get("destination_terminal", "N/A")
                    }
                })

            parsed_itineraries.append({
                "flightNumber": slice_fn,
                "duration": formatted_duration,
                "stops": num_stops,
                "departure": {
                    "iata": _safe_get(first_seg, "origin", "iata_code"),
                    "city": _safe_get(first_seg, "origin", "city_name"),
                    "at": first_seg.get("departing_at", "N/A"),
                    "terminal": first_seg.get("origin_terminal", "N/A")
                },
                "arrival": {
                    "iata": _safe_get(last_seg, "destination", "iata_code"),
                    "city": _safe_get(last_seg, "destination", "city_name"),
                    "at": last_seg.get("arriving_at", "N/A"),
                    "terminal": last_seg.get("destination_terminal", "N/A")
                },
                "segmentDetails": detailed_segments
            })

        return {
            "id": raw_offer["id"],
            "price": grand_total,
            "basePrice": base_price,
            "taxAndFees": tax_and_fees,
            "currency": currency,
            "cabin": cabin,
            "fareOption": fare_option,
            "bookableSeats": bookable_seats,
            "lastTicketingDate": last_ticketing,
            "validatingAirline": validating_airline,
            "checkedBaggage": checked_str,
            "cabinBaggage": cabin_str,
            "airlines": sorted(list(all_airlines)),
            "itineraries": parsed_itineraries
        }
        
    except Exception as e:
        logger.error(f"[FlightParser] Lỗi nghiêm trọng khi parse vé Duffel: {e}", exc_info=True)
        return None
    
def build_search_summary(
    search_id: str,
    flights: list[dict],
    origin: str,
    destination: str,
    departureDate: str,
    roundTrip: bool = False,
    returnDate: str | None = None,
) -> str:
    """Tạo chuỗi tóm tắt log tìm kiếm, kế thừa từ phiên bản MCP"""
    if not flights:
        return f"[DỮ LIỆU] Không tìm thấy vé cho tuyến {origin} -> {destination}"

    cheapest = min(flights, key=lambda f: f.get("price", 9e9))
    non_stop = sum(1 for f in flights if all(it.get("stops", 1) == 0 for it in (f.get("itineraries") or [])))
    
    trip_type = "round_trip" if (roundTrip and returnDate) else "one_way"

    summary = (
        f"[TÓM TẮT TÌM KIẾM]\n"
        f"Mã Search: {search_id}\n"
        f"Loại hình: {trip_type}\n"
        f"Số lượng vé: {len(flights)}\n"
        f"Bay thẳng: {non_stop}\n"
        f"Giá tốt nhất: {cheapest.get('price', 0):.0f} {cheapest.get('currency', 'VND')} ({', '.join(cheapest.get('airlines') or [])})\n"
        f"Chiều đi: {origin} -> {destination} (Ngày {departureDate})"
    )

    if trip_type == "round_trip":
        summary += f"\nChiều về: {destination} -> {origin} (Ngày {returnDate})"

    return summary

def group_flights_by_airline(flights: list, final_airlines: list) -> dict:
    """
    Nhóm danh sách vé máy bay theo hãng hàng không (phục vụ Render UI dạng Tabs).
    """
    grouped_flights = {tab: [] for tab in final_airlines}
    for f in flights:
        itineraries = f.get("itineraries", [])
        if not itineraries:
            continue
            
        fn = str(itineraries[0].get("flightNumber", "")).upper()
        airline_code = fn[:2] 
        if airline_code in grouped_flights:
            grouped_flights[airline_code].append(f)
            
    return grouped_flights