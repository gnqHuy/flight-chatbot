"""
utils/flight_parser.py
Parse dữ liệu thô từ Duffel API thành Dictionary chuẩn hóa dùng cho toàn hệ thống.
Áp dụng nguyên tắc 'None-safe' để tránh sập ứng dụng khi API thiếu trường dữ liệu.

Giá: Duffel trả USD → đổi sang VND NGAY lúc parse (config.USD_TO_VND_RATE). Mọi nơi sau (Redis, bộ lọc max_price,
thẻ vé, khối trạng thái, câu trả lời của bot) chỉ thấy VND: "price" / "basePrice" / "taxAndFees" (VND, làm tròn đồng),
"currency" = "VND". Giữ kèm "originalPrice" + "originalCurrency" = total_amount / total_currency của Duffel (tổng mọi
khách, tiền tệ gốc — KHÔNG phải "giá gốc" chưa thuế, cái đó là basePrice). "passengers" = số khách trong offer.
Vé đã lưu Redis trước khi đổi (USD, thiếu originalPrice) → is_current_format() = False → coi như hết hạn, tìm lại.
Điều kiện vé (offer.conditions Duffel): "changeCondition" / "refundCondition" = {"allowed": bool, "penalty": VND | None}
hoặc None (hãng không trả dữ liệu) — bảng so sánh (utils/comparison_table.py) hiện "Được / Có phí … / Không / —".
Chặng: "aircraft" = mã IATA (như cũ), "aircraftName" = tên đầy đủ (vd "Airbus A321neo").
Tiện nghi + điều kiện thêm (09/12/2026, đo 330 vé VN/VJ test Duffel — data/eval/out/duffel_raw_offers_20261209.json.gz):
  "seat" = {"pitch": inch | None, "legroom": "less" | "standard" | "more" | None, "type": "standard" | "recliner" |
  "full_flat_pod"… | None} (cabin.amenities.seat của chặng ĐẦU chiều đi — như hành lý), "power" / "wifi" = bool | None
  ("wifiCost" = "free" | "paid" | None), "advanceSeatSelection" = slices[0].conditions.advance_seat_selection (VN: Flex /
  Premium được, Lite / Classic không; VJ luôn null), "emissionsKg" = total_emissions_kg (TỔNG mọi khách). None = hãng không
  trả → giao diện / bảng không ghi gì (KHÔNG suy ra "không có"). Bỏ qua các trường đo được luôn trống hoặc vé nào cũng như
  nhau (nhà ga, điểm dừng kỹ thuật, quãng đường, giấy tờ, thanh toán ngay, tích dặm).
"""
from datetime import datetime
import logging
from app.core.config import USD_TO_VND_RATE

logger = logging.getLogger(__name__)

DISPLAY_CURRENCY = "VND"
# tiền tệ Duffel → hệ số nhân ra VND. Tiền tệ khác (chưa gặp) → bỏ vé + cảnh báo: hiển thị sai đơn vị còn tệ hơn thiếu vé
TO_VND = {"VND": 1.0, "USD": USD_TO_VND_RATE}
NOT_AVAILABLE = "n/a"                       # Duffel ghi "n/a" cho giá trị tiện nghi không rõ
LEGROOM_VALUES = {"less", "standard", "more"}
WIFI_COSTS = {"free", "paid"}


def is_current_format(flight: dict) -> bool:
    """Vé parse theo định dạng hiện tại (giá VND + có giá gốc Duffel)? Vé cũ trong Redis (USD) → False."""
    return flight.get("currency") == DISPLAY_CURRENCY and "originalPrice" in flight


def to_vnd(amount: float, rate: float) -> int:
    """Đổi số tiền sang VND theo tỉ giá, làm tròn."""
    return int(round(amount * rate))


def ticket_condition(raw_offer: dict, key: str) -> dict | None:
    """offer.conditions[key] ("change_before_departure" / "refund_before_departure") → {"allowed", "penalty" (VND)}.
    Duffel null = hãng không cung cấp → None (bảng hiện "—", KHÔNG suy ra "không được")."""
    condition = (raw_offer.get("conditions") or {}).get(key)
    if not isinstance(condition, dict) or condition.get("allowed") is None:
        return None
    penalty = None
    amount = condition.get("penalty_amount")
    rate = TO_VND.get((condition.get("penalty_currency") or "").upper())
    if amount is not None and rate is not None:
        penalty = to_vnd(float(amount), rate)
    return {"allowed": bool(condition["allowed"]), "penalty": penalty}


def cabin_amenities(segment_passenger: dict) -> dict:
    """segments[].passengers[].cabin.amenities → {"seat", "power", "wifi", "wifiCost"}; thiếu → None từng trường.
    Duffel ghi "n/a" cho giá trị không rõ (pitch "n/a" ở ghế nằm phẳng, cost "n/a" khi không có wifi)."""
    amenities = (segment_passenger.get("cabin") or {}).get("amenities") or {}
    wifi = amenities.get("wifi") or {}
    power = amenities.get("power") or {}
    return {
        "seat": _seat(amenities.get("seat")),
        "power": _available(power),
        "wifi": _available(wifi),
        "wifiCost": wifi.get("cost") if wifi.get("cost") in WIFI_COSTS else None,
    }


def emissions_kg(raw_offer: dict) -> int | None:
    """total_emissions_kg (chuỗi số, tổng mọi khách) → int; thiếu / lạ → None."""
    try:
        return int(round(float(raw_offer["total_emissions_kg"])))
    except (KeyError, TypeError, ValueError):
        return None


def _seat(seat: dict | None) -> dict | None:
    """Ghế: pitch (inch, int) + legroom + loại ghế; không trường nào có dữ liệu → None."""
    if not isinstance(seat, dict):
        return None
    pitch = seat.get("pitch")
    result = {
        "pitch": int(pitch) if str(pitch or "").isdigit() else None,
        "legroom": seat.get("legroom") if seat.get("legroom") in LEGROOM_VALUES else None,
        "type": seat.get("type") if seat.get("type") not in (None, "", NOT_AVAILABLE) else None,
    }
    return result if any(value is not None for value in result.values()) else None


def _available(amenity: dict) -> bool | None:
    """{"available": bool} → bool; không có khoá → None (hãng không trả)."""
    value = amenity.get("available")
    return value if isinstance(value, bool) else None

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
        original_total = float(raw_offer["total_amount"])
        original_currency = (raw_offer.get("total_currency") or DISPLAY_CURRENCY).upper()
        rate = TO_VND.get(original_currency)
        if rate is None:
            logger.warning("[FlightParser] Bỏ vé %s: tiền tệ %s chưa có tỷ giá sang VND", raw_offer.get("id"),
                           original_currency)
            return None
        grand_total = to_vnd(original_total, rate)
        base_price = to_vnd(float(raw_offer.get("base_amount") or 0), rate)
        tax_and_fees = to_vnd(float(raw_offer.get("tax_amount") or 0), rate)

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
        amenities = cabin_amenities(first_passenger)
        seat_selection = (first_slice.get("conditions") or {}).get("advance_seat_selection")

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
                    "aircraftName": _safe_get(seg, "aircraft", "name"),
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
            "price": grand_total,                       # VND, tổng cho MỌI hành khách
            "basePrice": base_price,
            "taxAndFees": tax_and_fees,
            "currency": DISPLAY_CURRENCY,
            "originalPrice": original_total,            # total_amount Duffel, tiền tệ gốc
            "originalCurrency": original_currency,
            "passengers": len(raw_offer.get("passengers") or []) or 1,
            "cabin": cabin,
            "fareOption": fare_option,
            "bookableSeats": bookable_seats,
            "lastTicketingDate": last_ticketing,
            "validatingAirline": validating_airline,
            "checkedBaggage": checked_str,
            "cabinBaggage": cabin_str,
            "changeCondition": ticket_condition(raw_offer, "change_before_departure"),
            "refundCondition": ticket_condition(raw_offer, "refund_before_departure"),
            **amenities,                                # seat, power, wifi, wifiCost
            "advanceSeatSelection": seat_selection if isinstance(seat_selection, bool) else None,
            "emissionsKg": emissions_kg(raw_offer),     # tổng mọi khách
            "airlines": sorted(list(all_airlines)),
            "itineraries": parsed_itineraries
        }
        
    except Exception as e:
        logger.error(f"[FlightParser] Lỗi nghiêm trọng khi parse vé Duffel: {e}", exc_info=True)
        return None
