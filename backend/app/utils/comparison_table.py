"""
app/utils/comparison_table.py — bảng so sánh chuyến bay (Markdown) do CODE dựng cho analyze_flights (final-v1,
final_response_spec.md mục 4). Code đặt nguyên văn bảng vào câu trả lời (response_templates); LLM chỉ viết
"### Nhận xét" dựa trên bảng + các số so sánh tính sẵn → không tự tính / chép nhầm số.

Đầu vào: vé đã parse (flight_parser — giá VND = TỔNG mọi khách), số khách, tiêu chí khách hỏi (analysis_criteria).
  - Cột = chuyến, tiêu đề "<số hiệu> · <hạng vé ngắn>" (VN0157 · Lite) — cùng 1 chuyến nhiều hạng vé vẫn phân biệt được;
    không bao giờ trùng tiêu đề (trùng → thêm "#2", "#3"). Tối đa TABLE_MAX_FLIGHTS cột; cắt bớt → câu "Còn N chuyến
    không hiển thị trong bảng."
  - Hàng "Giá/người" luôn có; hàng khác (Hãng, giờ, thời gian bay, điểm dừng, hạng vé, máy bay, hành lý, đổi / hoàn vé)
    chỉ giữ khi các cột KHÁC nhau hoặc khách hỏi tiêu chí đó; hàng giống nhau → đoạn "Giống nhau: …" RIÊNG dưới bảng.
    1 chuyến → giữ mọi hàng. Hàng không cột nào có dữ liệu (vd máy bay, điều kiện vé hãng không trả) → bỏ hẳn.
  - Hàng "Hạng vé" = hạng KHOANG (Phổ thông / Thương gia…) — tên gói đã ở tiêu đề cột; chỉ vào bảng khi khoang khác nhau
    (khách hỏi tiêu chí linh hoạt / dịch vụ cũng không giữ: cùng khoang thì hàng này chỉ lặp lại 1 chữ).
  - In đậm ô tốt nhất của "Giá/người" và "Thời gian bay" (khi các cột khác nhau; thời gian bay chênh < 15 phút → không in
    đậm, coi như nhau). Thiếu dữ liệu → "—" + chú thích dưới bảng. Đổi / hoàn được nhưng Duffel không trả phí →
    "Được (phí chưa rõ)"; phí 0 → "Được (miễn phí)".
  - Tiện nghi (09/12/2026, flight_parser): "Ghế" (khoảng cách ghế inch · chỗ để chân · loại ghế), "Ổ cắm / Wifi",
    "Chọn ghế trước", "Phát thải CO₂" (kg/người = tổng ÷ số khách; in đậm ô thấp nhất khi chênh ≥ 5 kg) — cùng luật
    giữ / "Giống nhau" như hàng khác; hãng không trả (VJ: chọn ghế trước) → "—".
  - Khứ hồi: thêm hàng "Chiều về".
  - Luôn có dòng trống sau bảng (Markdown: dòng ngay sau bảng không có "|" vẫn bị hiểu là hàng bảng).
  - "### Ưu và nhược điểm" (pros_cons — CODE dựng, LLM chỉ viết "### Nên chọn"): mỗi cột "**<cột>** — Ưu: …; Nhược: …"
    chỉ gồm điểm KHÁC nhau giữa các cột (rẻ / đắt nhất, bay ngắn / lâu nhất khi chênh ≥ 15 phút, bay thẳng, có / không
    kèm hành lý, đổi miễn phí / có phí, được / không được hoàn, ghế rộng / hẹp nhất khi chênh ≥ 2 inch, có ổ cắm /
    wifi (chỉ ưu — không có không thành nhược: chuyến nội địa hầu như không có), được / không được chọn ghế trước, ít /
    nhiều phát thải nhất khi chênh ≥ 5 kg/người); ô "—" không thành ưu hay nhược. > 3 chuyến khác nhau
    của ≥ 2 hãng → 1 dòng / hãng. Bảng có đúng 2 hãng → thêm "Giá: <hãng> rẻ hơn <hãng> từ X đến Y/người".
Khối trả về: TABLE_HEADER → phần hiển thị (bảng + Giống nhau + chú thích "—" + chuyến bị cắt + ưu / nhược điểm) →
TABLE_END → "SO SÁNH TÍNH SẴN" (chênh lệch giá / thời gian bay / giá theo hãng, khác biệt giữa các hạng liền kề của cùng
chuyến — chỉ cho LLM, không hiển thị). Hàm thuần: không đọc Redis / DB.
"""
from dataclasses import dataclass, field
from datetime import datetime

from app.core.constants import AIRLINE_NAMES
from app.utils.flight_view import duration_minutes, format_money, price_per_person

TABLE_HEADER = "BẢNG SO SÁNH (hệ thống đã đặt sẵn trong câu trả lời):"
TABLE_END = "HẾT BẢNG SO SÁNH."
FACTS_HEADER = "SO SÁNH TÍNH SẴN (dùng cho nhận xét, không chép lại bảng):"
TABLE_MAX_FLIGHTS = 5               # bảng > 5 cột không đọc nổi trong bong bóng chat (màn hình hẹp)
MISSING = "—"
MISSING_NOTE = "(—: hãng chưa cung cấp thông tin này.)"
# chênh thời gian bay dưới ngưỡng này (vd 2h 5m ↔ 2h 10m) không phải tiêu chí chọn → "gần như nhau", không in đậm;
# trước đây LLM viết "VJ1513 bay nhanh hơn 5 phút" như một ưu điểm
NEAR_DURATION_MINUTES = 15
CONDITION_FEE_UNKNOWN = "Được (phí chưa rõ)"
CONDITION_FREE = "Được (miễn phí)"
CONDITION_NOT_ALLOWED = "Không"
CABIN_TEXT = {"ECONOMY": "Phổ thông", "PREMIUM_ECONOMY": "Phổ thông đặc biệt", "BUSINESS": "Thương gia",
              "FIRST": "Hạng nhất"}
STANDARD_FARE = "STANDARD"          # Duffel không có tên gói → flight_parser điền STANDARD, không đáng ghi
NO_BAGGAGE_PREFIX = "Không kèm"     # flight_parser: "Không kèm xách tay" / "Không kèm ký gửi"

ROW_PRICE = "Giá/người"
ROW_AIRLINE = "Hãng"
ROW_TIME = "Giờ bay"
ROW_DURATION = "Thời gian bay"
ROW_STOPS = "Điểm dừng"
ROW_CABIN = "Hạng vé"
ROW_AIRCRAFT = "Máy bay"
ROW_CARRY_ON = "Hành lý xách tay"
ROW_CHECKED = "Hành lý ký gửi"
ROW_CHANGE = "Đổi vé"
ROW_REFUND = "Hoàn vé"
ROW_SEAT = "Ghế"
ROW_COMFORT = "Ổ cắm / Wifi"
ROW_SEAT_SELECTION = "Chọn ghế trước"
ROW_EMISSIONS = "Phát thải CO₂"
ROW_RETURN = "Chiều về"
# tiêu chí khách hỏi (AnalysisCriteria) → hàng luôn giữ dù các chuyến giống nhau
CRITERIA_ROWS = {
    "TIME": (ROW_TIME,), "DURATION": (ROW_DURATION, ROW_STOPS), "BAGGAGE": (ROW_CARRY_ON, ROW_CHECKED),
    "FLEXIBILITY": (ROW_CHANGE, ROW_REFUND), "AIRCRAFT": (ROW_AIRCRAFT, ROW_SEAT),
    "SERVICE": (ROW_SEAT, ROW_COMFORT, ROW_SEAT_SELECTION),
}
# chênh dưới ngưỡng không phải điểm khác biệt đáng kể (đo 09/12/2026: ghế VN 31–32" ↔ VJ 28"; phát thải cùng chặng
# lệch 1–3 kg giữa các máy bay cùng cỡ, 26 ↔ 45 kg khi khác cỡ máy bay)
SEAT_PITCH_MIN_DIFF = 2             # inch
EMISSIONS_MIN_DIFF_KG = 5           # kg/người
LEGROOM_TEXT = {"less": "để chân hẹp", "standard": "để chân tiêu chuẩn", "more": "để chân rộng"}
SEAT_TYPE_TEXT = {"recliner": "ghế ngả", "full_flat_pod": "ghế nằm phẳng", "angle_flat": "ghế ngả gần phẳng",
                  "skycouch": "ghế dãy nằm được"}     # "standard" → không ghi (ghế thường)
YES, NO = "Được", "Không"
# ── ưu / nhược điểm (code dựng, đặt dưới bảng) ── LLM tự viết thì chép số bảng, đọc ô "—" thành "không hỗ trợ", tự tính
# chênh lệch sai (eval 23/11/2026: an-fares, an-3, an-six) → LLM chỉ viết "### Nên chọn"
PROS_CONS_HEADER = "### Ưu và nhược điểm"
# nhiều hơn 3 chuyến KHÁC nhau (không tính nhiều hạng cùng chuyến) → mỗi cột 1 dòng quá dài → gộp theo hãng
GROUP_BY_AIRLINE_AFTER = 3
AIRLINE_GAP_AIRLINES = 2            # chênh giá theo hãng chỉ khi bảng có đúng 2 hãng
NO_DIFFERENCE = "chưa thấy khác biệt so với các vé còn lại theo dữ liệu hiện có."


@dataclass
class Row:
    """Một hàng của bảng so sánh chuyến bay."""
    label: str
    cells: list[str]
    sort_values: list[float] = field(default_factory=list)    # có → in đậm ô nhỏ nhất (giá, thời gian bay)
    min_spread: float = 0           # chỉ in đậm khi (lớn nhất − nhỏ nhất) ≥ ngưỡng này (thời gian bay: NEAR_DURATION_MINUTES)


@dataclass
class Traits:
    """Ưu / nhược của 1 cột so với các cột còn lại (cụm chữ thường, vd "rẻ nhất", "không kèm hành lý ký gửi")."""
    pros: list[str] = field(default_factory=list)
    cons: list[str] = field(default_factory=list)


def comparison_table(flights: list[dict], passengers: int = 1, criteria: list[str] | None = None) -> str:
    """Khối bảng so sánh (xem docstring đầu file); không có chuyến → ""."""
    if not flights:
        return ""
    shown = flights[:TABLE_MAX_FLIGHTS]
    titles = column_titles(shown)
    table_rows, same = _split_rows(build_rows(shown, passengers), _requested_rows(criteria), comparing=len(shown) > 1)
    table = [_header_line(titles), "|---" * (len(shown) + 1) + "|"]
    table += [_row_line(row, bold_best=len(shown) > 1) for row in table_rows]
    display = ["\n".join(table)]
    if same:
        display.append("Giống nhau: " + "; ".join(same) + ".")
    if any(MISSING in row.cells for row in table_rows):
        display.append(MISSING_NOTE)
    if len(flights) > TABLE_MAX_FLIGHTS:
        display.append(f"Còn {len(flights) - TABLE_MAX_FLIGHTS} chuyến không hiển thị trong bảng.")
    summary = pros_cons(shown, titles, passengers)
    if summary:
        display.append(summary)
    parts = [TABLE_HEADER, "\n\n".join(display), TABLE_END]
    facts = comparison_facts(shown, titles, passengers)
    if facts:
        parts.append(FACTS_HEADER + "\n" + "\n".join(f"- {fact}" for fact in facts))
    return "\n\n".join(parts)


def table_blocks(context: str) -> list[str]:
    """Phần hiển thị (bảng + "Giống nhau" + chuyến bị cắt) của mọi bảng trong context analyze_flights —
    response_templates đặt nguyên văn vào câu trả lời."""
    blocks = []
    for chunk in context.split(TABLE_HEADER)[1:]:
        display = chunk.split(TABLE_END, 1)[0].strip()
        if display:
            blocks.append(display)
    return blocks


def column_titles(flights: list[dict]) -> list[str]:
    """'<số hiệu> · <hạng vé ngắn>'; trùng → thêm '#2', '#3' (vd 2 vé cùng chuyến, cùng gói khác giá)."""
    titles: list[str] = []
    for flight in flights:
        base = f"{_itinerary(flight, 0).get('flightNumber') or '?'} · {fare_label(flight)}"
        title, copy = base, 1
        while title in titles:
            copy += 1
            title = f"{base} #{copy}"
        titles.append(title)
    return titles


def fare_label(flight: dict) -> str:
    """Hạng vé ngắn: tên gói Duffel (Lite / Classic / Eco / Deluxe…), không có → hạng khoang (Phổ thông…)."""
    fare = flight.get("fareOption") or ""
    if fare and fare.upper() != STANDARD_FARE:
        return fare
    return CABIN_TEXT.get((flight.get("cabin") or "").upper(), flight.get("cabin") or MISSING)


def build_rows(flights: list[dict], passengers: int) -> list[Row]:
    """Các hàng của bảng so sánh: giá, hãng, giờ bay, thời gian bay, điểm dừng, hạng, hành lý, đổi / hoàn, tiện nghi."""
    outbound = [_itinerary(flight, 0) for flight in flights]
    rows = [
        Row(ROW_PRICE, [_price(flight, passengers) for flight in flights],
            [price_per_person(float(flight.get("price") or 0), passengers) for flight in flights]),
        Row(ROW_AIRLINE, [_airline(flight) for flight in flights]),
        Row(ROW_TIME, [_times(leg) for leg in outbound]),
        Row(ROW_DURATION, [leg.get("duration") or MISSING for leg in outbound],
            [duration_minutes(leg.get("duration")) for leg in outbound], min_spread=NEAR_DURATION_MINUTES),
        Row(ROW_STOPS, [_stops(leg) for leg in outbound]),
        Row(ROW_CABIN, [_cabin_class(flight) for flight in flights]),
        Row(ROW_AIRCRAFT, [_aircraft(leg) for leg in outbound]),
        Row(ROW_CARRY_ON, [_baggage(flight.get("cabinBaggage")) for flight in flights]),
        Row(ROW_CHECKED, [_baggage(flight.get("checkedBaggage")) for flight in flights]),
        Row(ROW_CHANGE, [_condition(flight.get("changeCondition")) for flight in flights]),
        Row(ROW_REFUND, [_condition(flight.get("refundCondition")) for flight in flights]),
        Row(ROW_SEAT, [_seat(flight.get("seat")) for flight in flights]),
        Row(ROW_COMFORT, [_comfort(flight) for flight in flights]),
        Row(ROW_SEAT_SELECTION, [_yes_no(flight.get("advanceSeatSelection")) for flight in flights]),
        Row(ROW_EMISSIONS, [_emissions(flight, passengers) for flight in flights],
            [_emissions_value(flight, passengers) for flight in flights], min_spread=EMISSIONS_MIN_DIFF_KG),
    ]
    if any(len(flight.get("itineraries") or []) > 1 for flight in flights):
        rows.append(Row(ROW_RETURN, [_return_leg(_itinerary(flight, 1)) for flight in flights]))
    return [row for row in rows if any(cell != MISSING for cell in row.cells)]   # cả hàng không có dữ liệu → bỏ


def flight_summary_line(flight: dict) -> str:
    """1 dòng cho câu hỏi chính sách về 1 chuyến cụ thể (policy_retrieval_node): hạng vé + hành lý + đổi / hoàn của
    ĐÚNG vé Duffel đó — 'VJ0805 (Vietjet, 17:35 → 19:05): hạng vé Phổ thông (Eco); hành lý xách tay 1 kiện; …'."""
    leg = _itinerary(flight, 0)
    parts = [f"hạng vé {_cabin(flight)}", f"hành lý xách tay {_baggage(flight.get('cabinBaggage'))}",
             f"hành lý ký gửi {_baggage(flight.get('checkedBaggage'))}"]
    for label, key in ((ROW_CHANGE, "changeCondition"), (ROW_REFUND, "refundCondition")):
        if flight.get(key):
            parts.append(f"{label.lower()} {_condition(flight[key]).lower()}")
    return f"{leg.get('flightNumber') or '?'} ({_airline(flight)}, {_times(leg)}): " + "; ".join(parts) + "."


def comparison_facts(flights: list[dict], titles: list[str], passengers: int) -> list[str]:
    """Chênh lệch code tính sẵn (giá rẻ nhất ↔ đắt nhất, bay ngắn nhất ↔ dài nhất) + ghi chú cùng chuyến nhiều hạng.
    CHỈ tên cột + số chênh lệch, KHÔNG ghi lại giá / thời gian bay đã có trong bảng: LLM chép nguyên dòng này vào
    "### Nhận xét" → lặp số liệu bảng (evaluate_final_response table_no_repeat 4/8, 11/2026)."""
    if len(flights) < 2:
        return []
    facts = []
    prices = [price_per_person(float(flight.get("price") or 0), passengers) for flight in flights]
    cheap, dear = prices.index(min(prices)), prices.index(max(prices))
    if prices[cheap] != prices[dear]:
        facts.append(f"Rẻ nhất: {titles[cheap]}; đắt nhất: {titles[dear]}; chênh "
                     f"{_money(prices[dear] - prices[cheap], passengers)}/người.")
    facts += _duration_facts([_itinerary(flight, 0) for flight in flights], titles)
    airline_gap = airline_price_gap(flights, passengers)
    if airline_gap:
        facts.append(airline_gap)
    facts += _same_flight_facts(flights, titles, passengers)
    return facts


def pros_cons(flights: list[dict], titles: list[str], passengers: int) -> str:
    """Mục "### Ưu và nhược điểm" (code đặt ngay dưới bảng): mỗi cột "**<cột>** — Ưu: …; Nhược: …" suy từ bảng, chỉ
    các điểm KHÁC nhau giữa các cột; ô "—" không thành ưu hay nhược. > 3 chuyến khác nhau của ≥ 2 hãng → gộp theo hãng.
    Kèm chênh giá giữa 2 hãng. < 2 cột → ""."""
    if len(flights) < 2:
        return ""
    traits = column_traits(flights, passengers)
    airline_gap = airline_price_gap(flights, passengers)
    if not airline_gap and not any(trait.pros or trait.cons for trait in traits):
        return ""                                   # các cột giống hệt nhau → không có gì để nói
    if _group_by_airline(flights):
        lines = _airline_group_lines(flights, titles, traits)
    else:
        lines = [f"- **{title}** — {_traits_text(trait)}" for title, trait in zip(titles, traits)]
    if airline_gap:
        lines.append(f"- Giá: {airline_gap}")
    return PROS_CONS_HEADER + "\n" + "\n".join(lines)


def column_traits(flights: list[dict], passengers: int) -> list[Traits]:
    """Ưu / nhược của từng cột so với các cột còn lại (thứ tự: giá, thời gian bay, điểm dừng, hành lý, đổi, hoàn,
    ghế, ổ cắm / wifi, chọn ghế trước, phát thải)."""
    traits = [Traits() for _ in flights]
    outbound = [_itinerary(flight, 0) for flight in flights]
    _extreme_traits(traits, [price_per_person(float(flight.get("price") or 0), passengers) for flight in flights],
                    best="rẻ nhất", worst="đắt nhất", min_spread=0)
    _extreme_traits(traits, [duration_minutes(leg.get("duration")) for leg in outbound],
                    best="bay ngắn nhất", worst="bay lâu nhất", min_spread=NEAR_DURATION_MINUTES)
    _stops_traits(traits, outbound)
    _baggage_traits(traits, [_baggage(flight.get("checkedBaggage")) for flight in flights], "hành lý ký gửi")
    _baggage_traits(traits, [_baggage(flight.get("cabinBaggage")) for flight in flights], "hành lý xách tay")
    _condition_traits(traits, [flight.get("changeCondition") for flight in flights], "đổi vé", fee_is_con=True)
    _condition_traits(traits, [flight.get("refundCondition") for flight in flights], "hoàn vé", fee_is_con=False)
    _seat_traits(traits, [_seat_pitch(flight) for flight in flights])
    _amenity_traits(traits, [flight.get("power") for flight in flights], "có ổ cắm điện")
    _amenity_traits(traits, [_wifi_label(flight) for flight in flights], None)
    _seat_selection_traits(traits, [flight.get("advanceSeatSelection") for flight in flights])
    _extreme_traits(traits, [_emissions_value(flight, passengers) for flight in flights],
                    best="ít phát thải CO₂ nhất", worst="phát thải CO₂ nhiều nhất", min_spread=EMISSIONS_MIN_DIFF_KG)
    return traits


def airline_price_gap(flights: list[dict], passengers: int) -> str | None:
    """'Vietjet rẻ hơn Vietnam Airlines từ X đến Y/người' — X, Y = chênh giữa vé rẻ nhất 2 hãng và giữa vé đắt nhất 2
    hãng (code tính: LLM tự tính thì sai, vd "từ 227.185đ đến 227.185đ"). Chỉ khi các cột thuộc đúng 2 hãng, mỗi vé 1 hãng."""
    prices: dict[str, list[float]] = {}
    for flight in flights:
        codes = flight.get("airlines") or []
        if len(codes) != 1:                       # vé liên danh / thiếu hãng → không so theo hãng
            return None
        price = price_per_person(float(flight.get("price") or 0), passengers)
        prices.setdefault(codes[0].upper(), []).append(price)
    if len(prices) != AIRLINE_GAP_AIRLINES:
        return None
    (cheap_code, cheap_prices), (other_code, other_prices) = sorted(prices.items(), key=lambda item: min(item[1]))
    cheap_name, other_name = AIRLINE_NAMES.get(cheap_code, cheap_code), AIRLINE_NAMES.get(other_code, other_code)
    lowest_gap = min(other_prices) - min(cheap_prices)          # ≥ 0: sắp theo giá thấp nhất
    highest_gap = max(other_prices) - max(cheap_prices)
    if lowest_gap > 0 and highest_gap > 0:
        low, high = sorted((lowest_gap, highest_gap))
        amount = _money(low, passengers) if low == high else f"từ {_money(low, passengers)} đến {_money(high, passengers)}"
        return f"{cheap_name} rẻ hơn {other_name} {amount}/người."
    parts = [_extreme_gap("rẻ nhất", cheap_name, other_name, lowest_gap, passengers),
             _extreme_gap("đắt nhất", cheap_name, other_name, highest_gap, passengers)]
    sentence = "; ".join(parts)
    return sentence[:1].upper() + sentence[1:] + "."


# ── ưu / nhược điểm ───────────────────────────────────────────────────────────────────────────────────────────

def _extreme_traits(traits: list[Traits], values: list[float], best: str, worst: str, min_spread: float) -> None:
    """Giá trị nhỏ nhất → ưu `best`, lớn nhất → nhược `worst`; bỏ qua khi thiếu dữ liệu (inf) hoặc chênh < min_spread
    (thời gian bay chênh < 15 phút là "gần như nhau", không phải ưu / nhược)."""
    known = [value for value in values if value != float("inf")]
    if len(known) < 2 or max(known) == min(known) or max(known) - min(known) < min_spread:
        return
    for trait, value in zip(traits, values):
        if value == min(known):
            trait.pros.append(best)
        elif value == max(known):
            trait.cons.append(worst)


def _stops_traits(traits: list[Traits], legs: list[dict]) -> None:
    """Thêm ưu / nhược điểm về bay thẳng hay có điểm dừng khi các chuyến khác nhau."""
    stops = [int(leg.get("stops") or 0) if leg else None for leg in legs]
    if len({count for count in stops if count is not None}) < 2:
        return
    for trait, count in zip(traits, stops):
        if count == 0:
            trait.pros.append("bay thẳng")
        elif count:
            trait.cons.append(f"{count} điểm dừng")


def _baggage_traits(traits: list[Traits], cells: list[str], label: str) -> None:
    """Chỉ khi các cột có dữ liệu KHÁC nhau; "—" bỏ qua."""
    if len({cell for cell in cells if cell != MISSING}) < 2:
        return
    for trait, cell in zip(traits, cells):
        if cell == MISSING:
            continue
        if cell == NO_BAGGAGE_PREFIX:
            trait.cons.append(f"không kèm {label}")
        else:
            trait.pros.append(f"có {label} {cell}")


def _condition_traits(traits: list[Traits], conditions: list[dict | None], label: str, fee_is_con: bool) -> None:
    """Đổi / hoàn: miễn phí → ưu; không được → nhược; có phí → nhược với đổi vé ("đổi vé có phí X"), ưu với hoàn vé
    ("được hoàn vé (có phí X)": hoàn được dù mất phí vẫn hơn không được hoàn). Thiếu dữ liệu ("—") → bỏ qua."""
    cells = [_condition(condition) for condition in conditions]
    if len({cell for cell in cells if cell != MISSING}) < 2:
        return
    for trait, condition in zip(traits, conditions):
        if not condition:
            continue
        penalty = condition.get("penalty")
        if not condition.get("allowed"):
            trait.cons.append(f"không được {label}")
        elif penalty is None:
            trait.pros.append(f"được {label} (phí chưa rõ)")
        elif penalty == 0:
            trait.pros.append(f"{label} miễn phí")
        elif fee_is_con:
            trait.cons.append(f"{label} có phí {format_money(penalty)}đ")
        else:
            trait.pros.append(f"được {label} (có phí {format_money(penalty)}đ)")


def _seat_traits(traits: list[Traits], pitches: list[int | None]) -> None:
    """Ghế rộng nhất → ưu, hẹp nhất → nhược (kèm số inch: "ghế rộng nhất (32")"); chênh < 2 inch → bỏ qua."""
    known = [pitch for pitch in pitches if pitch is not None]
    if len(known) < 2 or max(known) - min(known) < SEAT_PITCH_MIN_DIFF:
        return
    for trait, pitch in zip(traits, pitches):
        if pitch == max(known):
            trait.pros.append(f'ghế rộng nhất ({pitch}")')
        elif pitch == min(known):
            trait.cons.append(f'ghế hẹp nhất ({pitch}")')


def _amenity_traits(traits: list[Traits], values: list, label: str | None) -> None:
    """Ổ cắm / wifi: cột có → ưu, chỉ khi có cột không có (False). Không có KHÔNG thành nhược — chuyến nội địa
    hầu như không có, ghi "không có wifi" cho mọi vé VJ chỉ là nhiễu. label None → giá trị chính là câu ưu điểm."""
    if not any(value is False for value in values) or not any(values):
        return
    for trait, value in zip(traits, values):
        if value:
            trait.pros.append(label or value)


def _seat_selection_traits(traits: list[Traits], values: list[bool | None]) -> None:
    """Chọn ghế trước: chỉ khi có cột được VÀ cột không được (None — hãng không trả — bỏ qua)."""
    if True not in values or False not in values:
        return
    for trait, value in zip(traits, values):
        if value is True:
            trait.pros.append("được chọn ghế trước")
        elif value is False:
            trait.cons.append("không được chọn ghế trước")


def _traits_text(trait: Traits) -> str:
    """Câu ưu / nhược điểm của một cột."""
    segments = []
    if trait.pros:
        segments.append("Ưu: " + ", ".join(trait.pros))
    if trait.cons:
        segments.append("Nhược: " + ", ".join(trait.cons))
    return "; ".join(segments) + "." if segments else NO_DIFFERENCE


def _group_by_airline(flights: list[dict]) -> bool:
    """Có nên gộp ưu / nhược điểm theo hãng không (nhiều chuyến của ≥ 2 hãng)."""
    numbers = {_itinerary(flight, 0).get("flightNumber") or "?" for flight in flights}
    airlines = {_airline(flight) for flight in flights}
    return len(numbers) > GROUP_BY_AIRLINE_AFTER and len(airlines) >= 2


def _airline_group_lines(flights: list[dict], titles: list[str], traits: list[Traits]) -> list[str]:
    """1 dòng / hãng: điểm đúng với MỌI vé của hãng ghi thẳng, đúng với 1 phần → kèm tên cột trong ngoặc."""
    groups: dict[str, list[int]] = {}
    for index, flight in enumerate(flights):
        groups.setdefault(_airline(flight), []).append(index)
    lines = []
    for airline, indexes in groups.items():
        merged = Traits(_merge_group(indexes, titles, [trait.pros for trait in traits]),
                        _merge_group(indexes, titles, [trait.cons for trait in traits]))
        lines.append(f"- **{airline}** ({len(indexes)} vé) — {_traits_text(merged)}")
    return lines


def _merge_group(indexes: list[int], titles: list[str], items_per_column: list[list[str]]) -> list[str]:
    """Gộp ưu / nhược điểm của các chuyến cùng hãng: điểm chung giữ một lần."""
    owners: dict[str, list[int]] = {}
    for index in indexes:
        for item in items_per_column[index]:
            owners.setdefault(item, []).append(index)
    merged = []
    for item, owner_indexes in owners.items():
        if len(owner_indexes) == len(indexes):
            merged.append(item)
        else:
            merged.append(f"{item} ({', '.join(titles[index] for index in owner_indexes)})")
    return merged


def _extreme_gap(kind: str, first: str, second: str, gap: float, passengers: int) -> str:
    """gap = giá của `second` − giá của `first` (vé rẻ nhất / đắt nhất mỗi hãng)."""
    if gap == 0:
        return f"vé {kind} của hai hãng cùng giá"
    cheaper, other = (first, second) if gap > 0 else (second, first)
    return f"vé {kind} của {cheaper} rẻ hơn của {other} {_money(abs(gap), passengers)}/người"


# ── chia hàng / định dạng ─────────────────────────────────────────────────────────────────────────────────────

def _split_rows(rows: list[Row], kept_labels: set[str], comparing: bool) -> tuple[list[Row], list[str]]:
    """(hàng trong bảng, mô tả "Giống nhau"). Giá luôn trong bảng; hàng giống nhau ở mọi cột → "Giống nhau"."""
    table_rows, same = [], []
    for row in rows:
        all_same = len(set(row.cells)) == 1
        if row.label == ROW_PRICE or not comparing or not all_same or row.label in kept_labels:
            table_rows.append(row)
        else:
            same.append(f"{row.label}: {row.cells[0]}")
    return table_rows, same


def _duration_facts(legs: list[dict], titles: list[str]) -> list[str]:
    """Câu so sánh thời gian bay ngắn nhất / dài nhất giữa các chuyến."""
    minutes = [duration_minutes(leg.get("duration")) for leg in legs]
    known = [index for index, value in enumerate(minutes) if value != float("inf")]
    if len(known) < 2:
        return []
    short = min(known, key=lambda index: minutes[index])
    long = max(known, key=lambda index: minutes[index])
    gap = int(minutes[long] - minutes[short])
    if gap == 0:
        return ["Thời gian bay như nhau."]
    if gap < NEAR_DURATION_MINUTES:
        return [f"Thời gian bay gần như nhau (chỉ chênh {gap} phút) — không phải khác biệt đáng kể."]
    return [f"Bay ngắn nhất: {titles[short]}; dài nhất: {titles[long]}; chênh {gap} phút."]


def _same_flight_facts(flights: list[dict], titles: list[str], passengers: int) -> list[str]:
    """Nhiều cột cùng số hiệu chuyến = cùng 1 chuyến bay, chỉ khác hạng vé → ghi chú + khác biệt giữa từng cặp hạng
    LIỀN KỀ theo giá (Lite → Classic → Flex): khách cân nhắc "nâng 1 hạng thì được thêm gì, tốn thêm bao nhiêu"."""
    by_number: dict[str, list[int]] = {}
    for index, flight in enumerate(flights):
        by_number.setdefault(_itinerary(flight, 0).get("flightNumber") or "?", []).append(index)
    facts = []
    for number, indexes in by_number.items():
        if len(indexes) < 2:
            continue
        facts.append(f"{', '.join(titles[index] for index in indexes)} là CÙNG chuyến {number}, chỉ khác hạng vé.")
        by_price = sorted(indexes, key=lambda index: float(flights[index].get("price") or 0))
        for lower, higher in zip(by_price, by_price[1:]):
            facts.append(_fare_step_fact(flights[lower], flights[higher], titles[lower], titles[higher], passengers))
    return facts


def _fare_step_fact(lower: dict, higher: dict, lower_title: str, higher_title: str, passengers: int) -> str:
    """'<hạng trên> so với <hạng dưới>: đắt hơn X/người; thêm ký gửi 1 kiện; phí đổi vé thấp hơn Y; …'.
    Chỉ ghi SỐ CHÊNH, không ghi lại giá / phí đã có trong bảng (LLM chép nguyên dòng này → lặp số liệu bảng)."""
    gap = (price_per_person(float(higher.get("price") or 0), passengers)
           - price_per_person(float(lower.get("price") or 0), passengers))
    changes = [f"đắt hơn {_money(gap, passengers)}/người" if gap > 0 else "cùng giá"]
    baggage = _baggage_step(_baggage(lower.get("checkedBaggage")), _baggage(higher.get("checkedBaggage")))
    if baggage:
        changes.append(baggage)
    for label, key in (("đổi vé", "changeCondition"), ("hoàn vé", "refundCondition")):
        step = _condition_step(label, lower.get(key), higher.get(key))
        if step:
            changes.append(step)
    seat_selection = _seat_selection_step(lower.get("advanceSeatSelection"), higher.get("advanceSeatSelection"))
    if seat_selection:
        changes.append(seat_selection)
    if len(changes) == 1:
        changes.append("điều kiện vé như nhau theo dữ liệu hiện có")
    return f"{higher_title} so với {lower_title}: " + "; ".join(changes) + "."


def _baggage_step(lower: str, higher: str) -> str | None:
    """Mô tả khác biệt hành lý ký gửi giữa hai hạng liền kề."""
    if lower == higher or MISSING in (lower, higher):
        return None
    if lower == NO_BAGGAGE_PREFIX:
        return f"thêm hành lý ký gửi {higher}"
    if higher == NO_BAGGAGE_PREFIX:
        return "không kèm hành lý ký gửi"
    return f"hành lý ký gửi {lower} → {higher}"


def _condition_step(label: str, lower: dict | None, higher: dict | None) -> str | None:
    """Khác biệt điều kiện đổi / hoàn giữa 2 hạng; thiếu dữ liệu 1 bên → không so (không suy diễn)."""
    if not lower or not higher:
        return None
    # viết theo hạng ĐANG XÉT + ngoặc cho hạng dưới (như "đổi vé miễn phí (hạng dưới có phí)") — dạng mũi tên
    # "không được → được" bị LLM đọc ngược thành "không được hoàn vé" (eval 23/11/2026, an-fares)
    if lower["allowed"] != higher["allowed"]:
        return f"được {label} (hạng dưới không được)" if higher["allowed"] else f"không được {label} (hạng dưới được)"
    if not higher["allowed"]:
        return None
    low_fee, high_fee = lower.get("penalty"), higher.get("penalty")
    if low_fee is None or high_fee is None or low_fee == high_fee:
        return None
    if high_fee == 0:
        return f"{label} miễn phí (hạng dưới có phí)"
    if high_fee < low_fee:
        return f"phí {label} thấp hơn {format_money(low_fee - high_fee)}đ"
    return f"phí {label} cao hơn {format_money(high_fee - low_fee)}đ"


def _seat_selection_step(lower: bool | None, higher: bool | None) -> str | None:
    """Khác biệt chọn ghế trước giữa 2 hạng liền kề; thiếu dữ liệu 1 bên → không so."""
    if lower is None or higher is None or lower == higher:
        return None
    return "được chọn ghế trước (hạng dưới không được)" if higher else "không được chọn ghế trước (hạng dưới được)"


def _header_line(titles: list[str]) -> str:
    """Dòng tiêu đề của bảng Markdown."""
    return "| | " + " | ".join(titles) + " |"


def _row_line(row: Row, bold_best: bool) -> str:
    """Một hàng bảng Markdown, in đậm ô tốt nhất nếu chênh lệch đủ lớn."""
    cells = list(row.cells)
    finite = [value for value in row.sort_values if value != float("inf")]
    spread = (max(finite) - min(finite)) if finite else 0
    if bold_best and row.sort_values and len(set(row.sort_values)) > 1 and spread >= row.min_spread:
        best = min(row.sort_values)
        cells = [f"**{cell}**" if value == best else cell for cell, value in zip(cells, row.sort_values)]
    return f"| {row.label} | " + " | ".join(cells) + " |"


def _requested_rows(criteria: list[str] | None) -> set[str]:
    """Nhãn các hàng ứng với tiêu chí khách hỏi."""
    labels: set[str] = set()
    for criterion in criteria or []:
        labels.update(CRITERIA_ROWS.get(str(getattr(criterion, "value", criterion)).upper(), ()))
    return labels


def _itinerary(flight: dict, index: int) -> dict:
    """Chiều bay thứ index của vé, không có thì dict rỗng."""
    itineraries = flight.get("itineraries") or []
    return itineraries[index] if index < len(itineraries) else {}


def _airline(flight: dict) -> str:
    """Tên hãng của vé."""
    codes = flight.get("airlines") or []
    return " / ".join(AIRLINE_NAMES.get(code.upper(), code.upper()) for code in codes) or MISSING


def _money(amount: float, passengers: int) -> str:
    """Số tiền định dạng VND, thêm "~" khi là giá trung bình nhiều khách."""
    approx = "~" if passengers > 1 else ""            # > 1 khách: giá trung bình (vé trẻ em / em bé rẻ hơn)
    return f"{approx}{format_money(amount)}đ"


def _price(flight: dict, passengers: int) -> str:
    """Giá mỗi người của vé."""
    return _money(price_per_person(float(flight.get("price") or 0), passengers), passengers)


def _times(leg: dict) -> str:
    """Giờ cất cánh → hạ cánh, đánh dấu (+1) khi đến ngày hôm sau."""
    departure, arrival = _at(leg, "departure"), _at(leg, "arrival")
    if not departure or not arrival:
        return MISSING
    next_day = " (+1)" if arrival.date() > departure.date() else ""
    return f"{departure:%H:%M} → {arrival:%H:%M}{next_day}"


def _at(leg: dict, end: str) -> datetime | None:
    """Thời điểm đi hoặc đến của chặng."""
    try:
        return datetime.fromisoformat((leg.get(end) or {}).get("at") or "")
    except ValueError:
        return None


def _stops(leg: dict) -> str:
    """Số điểm dừng dạng chữ."""
    if not leg:
        return MISSING
    stops = int(leg.get("stops") or 0)
    return "Bay thẳng" if stops == 0 else f"{stops} điểm dừng"


def _cabin_class(flight: dict) -> str:
    """Tên hạng ghế tiếng Việt."""
    return CABIN_TEXT.get((flight.get("cabin") or "").upper(), flight.get("cabin") or MISSING)


def _cabin(flight: dict) -> str:
    """Khoang + tên gói ("Phổ thông (Eco)") — cho dòng tóm tắt 1 chuyến (bảng: gói đã ở tiêu đề cột)."""
    cabin = _cabin_class(flight)
    fare = flight.get("fareOption") or ""
    return f"{cabin} ({fare})" if fare and fare.upper() != STANDARD_FARE else cabin


def _aircraft(leg: dict) -> str:
    """Tên máy bay (aircraft.name Duffel); chỉ có mã IATA / không có → "—" (cả hàng "—" thì bỏ hàng)."""
    names = []
    for segment in leg.get("segmentDetails") or []:
        name = segment.get("aircraftName")
        if name and name not in names:
            names.append(name)
    return ", ".join(names) or MISSING


def _baggage(text: str | None) -> str:
    """Hành lý ký gửi dạng ngắn gọn."""
    if not text:
        return MISSING
    return NO_BAGGAGE_PREFIX if text.startswith(NO_BAGGAGE_PREFIX) else text


def _condition(condition: dict | None) -> str:
    """Điều kiện đổi / hoàn (flight_parser.ticket_condition) → 'Có phí 1.145.250đ' / 'Được (miễn phí)' /
    'Được (phí chưa rõ)' (Duffel báo được đổi / hoàn nhưng không trả phí) / 'Không' / '—' (không có dữ liệu)."""
    if not condition:
        return MISSING
    if not condition.get("allowed"):
        return CONDITION_NOT_ALLOWED
    penalty = condition.get("penalty")
    if penalty is None:
        return CONDITION_FEE_UNKNOWN
    return f"Có phí {format_money(penalty)}đ" if penalty > 0 else CONDITION_FREE


def _return_leg(leg: dict) -> str:
    """Mô tả chiều về: số hiệu, giờ bay, thời gian bay."""
    if not leg:
        return MISSING
    return f"{leg.get('flightNumber') or '?'} {_times(leg)} · {leg.get('duration') or MISSING}"


def _seat(seat: dict | None) -> str:
    """Ghế (flight_parser "seat") → '32" · để chân rộng · ghế ngả'; ghế thường không ghi loại; không dữ liệu → "—"."""
    if not seat:
        return MISSING
    parts = []
    if seat.get("pitch"):
        parts.append(f'{seat["pitch"]}"')
    if seat.get("legroom") in LEGROOM_TEXT:
        parts.append(LEGROOM_TEXT[seat["legroom"]])
    if seat.get("type") in SEAT_TYPE_TEXT:
        parts.append(SEAT_TYPE_TEXT[seat["type"]])
    return " · ".join(parts) or MISSING


def _seat_pitch(flight: dict) -> int | None:
    """Khoảng cách ghế (inch) của vé, không có → None."""
    return (flight.get("seat") or {}).get("pitch")


def _wifi_label(flight: dict) -> str | bool | None:
    """Wifi: có → cụm ưu điểm ("có wifi (trả phí)"), không → False, không dữ liệu → None."""
    wifi = flight.get("wifi")
    if not wifi:
        return wifi
    cost = {"free": " (miễn phí)", "paid": " (trả phí)"}.get(flight.get("wifiCost") or "", "")
    return f"có wifi{cost}"


def _comfort(flight: dict) -> str:
    """'Có ổ cắm · Wifi trả phí' / 'Không ổ cắm · Không wifi'; cả 2 không dữ liệu → "—"."""
    parts = []
    power = flight.get("power")
    if power is not None:
        parts.append("Có ổ cắm" if power else "Không ổ cắm")
    wifi = _wifi_label(flight)
    if wifi is False:
        parts.append("Không wifi")
    elif wifi:
        parts.append(wifi.replace("có wifi", "Wifi"))
    return " · ".join(parts) or MISSING


def _yes_no(value: bool | None) -> str:
    """True → "Được", False → "Không", None (hãng không trả) → "—"."""
    if value is None:
        return MISSING
    return YES if value else NO


def _emissions_value(flight: dict, passengers: int) -> float:
    """Phát thải CO₂ kg/người (tổng ÷ số khách); không dữ liệu → inf (như duration_minutes: bỏ qua khi so)."""
    total = flight.get("emissionsKg")
    if total is None:
        return float("inf")
    return round(total / max(1, passengers))


def _emissions(flight: dict, passengers: int) -> str:
    """'~29 kg/người' (> 1 khách: trung bình) / '29 kg/người'; không dữ liệu → "—"."""
    value = _emissions_value(flight, passengers)
    if value == float("inf"):
        return MISSING
    approx = "~" if passengers > 1 else ""
    return f"{approx}{int(value)} kg/người"
