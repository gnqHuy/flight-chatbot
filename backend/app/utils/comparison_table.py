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
  - Khứ hồi: thêm hàng "Chiều về".
  - Luôn có dòng trống sau bảng (Markdown: dòng ngay sau bảng không có "|" vẫn bị hiểu là hàng bảng).
Khối trả về: TABLE_HEADER → phần hiển thị (bảng + Giống nhau + chú thích "—" + chuyến bị cắt) → TABLE_END → "SO SÁNH TÍNH
SẴN" (chênh lệch giá / thời gian bay, khác biệt giữa các hạng liền kề của cùng chuyến — chỉ cho LLM nhận xét, không hiển
thị). Hàm thuần: không đọc Redis / DB.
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
ROW_RETURN = "Chiều về"
# tiêu chí khách hỏi (AnalysisCriteria) → hàng luôn giữ dù các chuyến giống nhau
CRITERIA_ROWS = {
    "TIME": (ROW_TIME,), "DURATION": (ROW_DURATION, ROW_STOPS), "BAGGAGE": (ROW_CARRY_ON, ROW_CHECKED),
    "FLEXIBILITY": (ROW_CHANGE, ROW_REFUND), "AIRCRAFT": (ROW_AIRCRAFT,),
}


@dataclass
class Row:
    label: str
    cells: list[str]
    sort_values: list[float] = field(default_factory=list)    # có → in đậm ô nhỏ nhất (giá, thời gian bay)
    min_spread: float = 0           # chỉ in đậm khi (lớn nhất − nhỏ nhất) ≥ ngưỡng này (thời gian bay: NEAR_DURATION_MINUTES)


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
    "### Nhận xét" → lặp số liệu bảng (eval_final table_no_repeat 4/8, 11/2026)."""
    if len(flights) < 2:
        return []
    facts = []
    prices = [price_per_person(float(flight.get("price") or 0), passengers) for flight in flights]
    cheap, dear = prices.index(min(prices)), prices.index(max(prices))
    if prices[cheap] != prices[dear]:
        facts.append(f"Rẻ nhất: {titles[cheap]}; đắt nhất: {titles[dear]}; chênh "
                     f"{_money(prices[dear] - prices[cheap], passengers)}/người.")
    facts += _duration_facts([_itinerary(flight, 0) for flight in flights], titles)
    facts += _same_flight_facts(flights, titles, passengers)
    return facts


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
    if len(changes) == 1:
        changes.append("điều kiện vé như nhau theo dữ liệu hiện có")
    return f"{higher_title} so với {lower_title}: " + "; ".join(changes) + "."


def _baggage_step(lower: str, higher: str) -> str | None:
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
    # "không được → được" bị gpt-4.1-mini đọc ngược thành "không được hoàn vé" (eval 23/11/2026, an-fares)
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


def _header_line(titles: list[str]) -> str:
    return "| | " + " | ".join(titles) + " |"


def _row_line(row: Row, bold_best: bool) -> str:
    cells = list(row.cells)
    finite = [value for value in row.sort_values if value != float("inf")]
    spread = (max(finite) - min(finite)) if finite else 0
    if bold_best and row.sort_values and len(set(row.sort_values)) > 1 and spread >= row.min_spread:
        best = min(row.sort_values)
        cells = [f"**{cell}**" if value == best else cell for cell, value in zip(cells, row.sort_values)]
    return f"| {row.label} | " + " | ".join(cells) + " |"


def _requested_rows(criteria: list[str] | None) -> set[str]:
    labels: set[str] = set()
    for criterion in criteria or []:
        labels.update(CRITERIA_ROWS.get(str(getattr(criterion, "value", criterion)).upper(), ()))
    return labels


def _itinerary(flight: dict, index: int) -> dict:
    itineraries = flight.get("itineraries") or []
    return itineraries[index] if index < len(itineraries) else {}


def _airline(flight: dict) -> str:
    codes = flight.get("airlines") or []
    return " / ".join(AIRLINE_NAMES.get(code.upper(), code.upper()) for code in codes) or MISSING


def _money(amount: float, passengers: int) -> str:
    approx = "~" if passengers > 1 else ""            # > 1 khách: giá trung bình (vé trẻ em / em bé rẻ hơn)
    return f"{approx}{format_money(amount)}đ"


def _price(flight: dict, passengers: int) -> str:
    return _money(price_per_person(float(flight.get("price") or 0), passengers), passengers)


def _times(leg: dict) -> str:
    departure, arrival = _at(leg, "departure"), _at(leg, "arrival")
    if not departure or not arrival:
        return MISSING
    next_day = " (+1)" if arrival.date() > departure.date() else ""
    return f"{departure:%H:%M} → {arrival:%H:%M}{next_day}"


def _at(leg: dict, end: str) -> datetime | None:
    try:
        return datetime.fromisoformat((leg.get(end) or {}).get("at") or "")
    except ValueError:
        return None


def _stops(leg: dict) -> str:
    if not leg:
        return MISSING
    stops = int(leg.get("stops") or 0)
    return "Bay thẳng" if stops == 0 else f"{stops} điểm dừng"


def _cabin_class(flight: dict) -> str:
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
    if not leg:
        return MISSING
    return f"{leg.get('flightNumber') or '?'} {_times(leg)} · {leg.get('duration') or MISSING}"
