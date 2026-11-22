"""
utils/flight_analysis.py
Chuyển đổi dữ liệu JSON chuyến bay thành dạng Text cấu trúc để làm Context cho LLM.
Giá: VND (flight_parser đã đổi từ USD). "price" là TỔNG mọi khách → in giá/người (tổng ÷ số khách, như bộ lọc
max_price và thẻ vé) + giá tổng; số khách do node truyền vào (search_filters).
"""
from datetime import datetime, timezone

from app.utils.comparison_table import comparison_table
from app.utils.flight_view import flight_key, price_per_person

def _fmt_price(p) -> str:
    """Định dạng giá tiền: 1500000 -> 1.500.000"""
    try:
        v = float(p)
        formatted = f"{v:,.0f}" if v == int(v) else f"{v:,.2f}".rstrip("0").rstrip(".")
        return formatted.replace(",", ".")
    except Exception:
        return str(p)

def _fmt_dt(dt_str: str) -> str:
    """Chuyển đổi 2026-03-15T05:30:00 thành 05:30 15/03/2026"""
    if not dt_str or dt_str == "N/A":
        return "N/A"
    try:
        dt = datetime.fromisoformat(dt_str)
        return dt.strftime("%H:%M %d/%m/%Y")
    except:
        # Fallback nếu format lỗi nhưng vẫn giữ lại thông tin
        return str(dt_str).replace("T", " ")

def _price_text(flight: dict, passengers: int) -> str:
    """'1.590.000 VND/người' hoặc '~1.590.000 VND/người (tổng 3.180.000 VND cho 2 khách)'."""
    currency = flight.get('currency') or 'VND'
    total = flight.get('price', 0)
    if passengers <= 1:
        return f"{_fmt_price(total)} {currency}/người"
    per_person = price_per_person(float(total or 0), passengers)
    return f"~{_fmt_price(round(per_person))} {currency}/người (tổng {_fmt_price(total)} {currency} cho {passengers} khách)"


def format_flights_to_text(parsed_flights: list, passengers: int = 1) -> str:
    """
    Biến danh sách vé đã được làm sạch thành chuỗi văn bản chuẩn mực 
    để cung cấp cho LLM sinh câu trả lời.
    """
    if not parsed_flights:
        return "Không có dữ liệu chi tiết cho các chuyến bay này."
        
    formatted_texts = []
    
    for idx, f in enumerate(parsed_flights, 1):
        try:
            flight_id = f.get('id') or str(idx)
            currency = f.get('currency') or 'VND'
            
            price_str = _price_text(f, passengers)
            base_str = f"{_fmt_price(f.get('basePrice', 0))} {currency}"
            tax_str = f"{_fmt_price(f.get('taxAndFees', 0))} {currency}"
            
            airlines = f.get('airlines') or []
            
            blocks = [
                f"=== [VÉ: {flight_id} của Hãng bay: {', '.join(airlines)}] ===",
                f"- Giá: {price_str} (tổng gồm giá vé cơ bản {base_str} | thuế/phí {tax_str})",
                f"- Hạng vé: {f.get('cabin') or 'N/A'} (Gói: {f.get('fareOption') or 'N/A'})",
                f"- Ghế trống hiện tại: {f.get('bookableSeats') or 'N/A'} ghế",
                f"- Hành lý xách tay: {f.get('cabinBaggage') or 'N/A'} | Ký gửi: {f.get('checkedBaggage') or 'N/A'}",
                f"- Hạn chót xuất vé: {f.get('lastTicketingDate') or 'N/A'}"
            ]
            
            itineraries = f.get('itineraries') or []
            if not itineraries:
                blocks.append("- Lỗi: Không có thông tin hành trình.")
                
            for it_idx, it in enumerate(itineraries):
                direction = "Chiều đi" if it_idx == 0 else "Chiều về"
                dep = it.get('departure') or {}
                arr = it.get('arrival') or {}
                
                blocks.append(f"\n[Hành trình {it_idx + 1}: {direction}]")
                blocks.append(f"  - Tuyến: {dep.get('city') or 'N/A'} ({dep.get('iata') or 'N/A'}) -> {arr.get('city') or 'N/A'} ({arr.get('iata') or 'N/A'})")
                blocks.append(f"  - Chuyến bay chính: {it.get('flightNumber') or 'N/A'}")
                blocks.append(f"  - Tổng thời gian: {it.get('duration') or 'N/A'} | Điểm dừng: {it.get('stops', 0)}")
                
                blocks.append("  * CHI TIẾT CÁC CHẶNG BAY:")
                segments = it.get('segmentDetails') or []
                
                for s_idx, seg in enumerate(segments):
                    seg_dep = seg.get('departure') or {}
                    seg_arr = seg.get('arrival') or {}
                    
                    is_codeshare = seg.get('isCodeshare', False)
                    op_carrier = seg.get('operatingCarrier') or 'N/A'
                    op_str = f" (⚠️ Khai thác thực tế bởi hãng: {op_carrier})" if is_codeshare else ""
                    
                    term_dep = seg_dep.get('terminal') or 'N/A'
                    term_arr = seg_arr.get('terminal') or 'N/A'
                    
                    blocks.append(f"    + Chặng {s_idx + 1}: {seg_dep.get('iata') or 'N/A'} -> {seg_arr.get('iata') or 'N/A'}")
                    blocks.append(f"      Mã chuyến: {seg.get('flightNumber') or 'N/A'}{op_str}")
                    blocks.append(f"      Khởi hành: {_fmt_dt(seg_dep.get('at'))} - Cổng/Terminal: {term_dep}")
                    blocks.append(f"      Hạ cánh: {_fmt_dt(seg_arr.get('at'))} - Cổng/Terminal: {term_arr}")
                    blocks.append(f"      Thời gian bay: {seg.get('duration') or 'N/A'} | Máy bay: {seg.get('aircraft') or 'N/A'} | Hạng ghế: {seg.get('cabin') or 'N/A'}")
                    
                    layover = seg.get('layoverTime')
                    if layover:
                        blocks.append(f"      ⏳ TRẠM DỪNG: Khách chờ nối chuyến tại {seg_arr.get('iata') or 'N/A'} trong {layover}")
            
            formatted_texts.append("\n".join(blocks))
            
        except Exception as e:
            print(f"[ERROR] Lỗi khi text-format chuyến bay thứ {idx}: {e}")
            formatted_texts.append(f"=== [LỖI TRÍCH XUẤT DỮ LIỆU VÉ ID {f.get('id', idx)}] ===")
            
    return "\n\n".join(formatted_texts)

def build_analysis_context(
    flights: list[dict],
    target_flights: list[str] | None = None,
    target_airlines: list[str] | None = None,
    target_offer_ids: list[str] | None = None,
    passengers: int = 1,
    criteria: list[str] | None = None,
) -> str:
    """
    Hàm cực kỳ quan trọng cho Intent 'ANALYZE_FLIGHTS'.
    Giúp lọc bớt danh sách vé gửi cho LLM sinh chữ, tránh bị quá tải token.
    final-v1: mỗi nhóm vé có thêm "BẢNG SO SÁNH" do code dựng (utils/comparison_table.py, LLM chép nguyên) trước
    phần chi tiết từng vé; criteria = analysis_criteria khách hỏi (giữ hàng tương ứng dù các chuyến giống nhau).
    """
    sections: list[str] = []

    # 1. Nếu khách hàng chỉ định ID vé (VD: So sánh vé fl_123 và fl_456)
    if target_offer_ids:
        targets_id_set = {oid.strip() for oid in target_offer_ids}
        matched_offers = [f for f in flights if f.get("id") in targets_id_set or f.get("offerId") in targets_id_set]
        
        if matched_offers:
            sections.append(f"[CHI TIẾT {len(matched_offers)} VÉ ĐƯỢC CHỌN ĐỂ SO SÁNH]\n"
                            + _with_table(matched_offers, passengers, criteria))
        else:
            sections.append(f"[KHÔNG TÌM THẤY]: Không có dữ liệu cho các mã hệ thống {target_offer_ids}.")
        return "\n\n".join(sections)

    # 2. Nếu khách hàng so sánh theo hãng (VD: So sánh Vietjet và Vietnam Airlines)
    if target_airlines:
        airline_flights = [
            f for f in flights
            if any(al.upper() in (target_airlines or []) for al in (f.get("airlines") or []))
        ]
        if airline_flights:
            seen: set[str] = set()
            examples: list[dict] = []
            # Chỉ lấy mỗi hãng 1 vé rẻ nhất làm đại diện để LLM so sánh, tránh ngập lụt context
            for f in sorted(airline_flights, key=lambda x: x.get("price", 999999)):
                key = "_".join(sorted(f.get("airlines") or []))
                if key not in seen:
                    seen.add(key)
                    examples.append(f)
            sections.append("[VÉ ĐẠI DIỆN RẺ NHẤT CỦA CÁC HÃNG]\n" + _with_table(examples, passengers, criteria))

    # 3. Nếu khách hàng hỏi mã chuyến bay cụ thể (VD: VN123)
    if target_flights:
        # so số hiệu đã chuẩn hoá (VJ805 = VJ0805 — Duffel giữ số 0 đầu, khách / model hay bỏ); id offer (/resume)
        targets_upper = {fn.strip().upper().replace(" ", "").replace("-", "") for fn in target_flights}
        target_keys = {flight_key(fn) for fn in target_flights} - {None}
        matched: list[dict] = []
        for f in flights:
            for it in (f.get("itineraries") or []):
                fn = (it.get("flightNumber") or "").strip().upper().replace(" ", "")
                if fn in targets_upper or flight_key(fn) in target_keys or f.get("id") in target_flights:
                    matched.append(f)
                    break
        if matched:
            sections.append(f"[CHI TIẾT CÁC CHUYẾN BAY: {', '.join(target_flights)}]\n"
                            + _with_table(matched, passengers, criteria))
        else:
            sections.append(f"[KHÔNG TÌM THẤY]: Không có dữ liệu cho mã chuyến {target_flights}.")

    # 4. Nếu hỏi chung chung (Hiển thị Tóm tắt tổng quan)
    if not target_flights and not target_airlines and not target_offer_ids:
        total = len(flights)
        cheapest = min(flights, key=lambda x: x.get("price", 9e9), default=None)
        fastest = None
        for f in flights:
            for it in (f.get("itineraries") or []):
                if it.get("stops", 1) == 0:
                    if fastest is None or f.get("price", 9e9) < fastest.get("price", 9e9):
                        fastest = f

        lines = [f"[TÓM TẮT: Hệ thống đang giữ {total} chuyến bay]"]
        if cheapest:
            lines.append(f"- Rẻ nhất: {_price_text(cheapest, passengers)} ({', '.join(cheapest.get('airlines') or [])})")
        if fastest and fastest != cheapest:
            lines.append(f"- Bay thẳng rẻ nhất: {_price_text(fastest, passengers)} ({', '.join(fastest.get('airlines') or [])})")
        sections.append("\n".join(lines))

    return "\n\n".join(sections)


def _with_table(flights: list[dict], passengers: int, criteria: list[str] | None) -> str:
    """Bảng so sánh (LLM chép nguyên) + chi tiết từng vé (để trả lời câu hỏi ngoài bảng: nối chuyến, nhà ga…)."""
    details = format_flights_to_text(flights, passengers)
    return f"{comparison_table(flights, passengers, criteria)}\n\n[CHI TIẾT TỪNG VÉ]\n{details}"
