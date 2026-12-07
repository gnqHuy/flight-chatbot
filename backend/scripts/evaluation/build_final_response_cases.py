"""
scripts/evaluation/build_final_response_cases.py — dựng bộ ca đánh giá bước trả lời (final_response_spec.md mục 6) → JSONL.

    python -m scripts.evaluation.build_final_response_cases            # → data/eval/final_eval.jsonl

Nguồn ca:
  - THẬT (chat_turn_logs, CHỈ ĐỌC — transaction READ ONLY): node_results của các lượt chính sách / khuyến mãi / ngoài
    phạm vi đã chạy (final_context), câu hỏi, bộ lọc sau lượt, ui_actions (bỏ show_sources: final-v1 tự dựng thẻ
    nguồn), lịch sử = 4 lượt trước đó của chính hội thoại. policy_sources = mã đoạn → URL đọc lại từ context.
  - DỰNG BẰNG CODE NODE (vé mẫu theo giá Duffel thật đã đổi VND): tìm vé / 0 chuyến khớp lọc / không có chuyến / lọc /
    form / so sánh chuyến (flight_analysis.build_analysis_context — đúng bảng node sinh) / lỗi / nhiều yêu cầu.
Mỗi dòng: {id, group, source, state, node_results, ui_actions, history, question, expect}.
expect: mode (template | llm theo spec mục 1), airlines (hãng có dữ liệu chính sách), policy_table (câu hỏi so sánh
→ có bảng), policy_headings (≥ 2 hãng, câu hỏi không nêu hãng, không so sánh → mỗi hãng 1 tiêu đề "### <tên hãng>"),
analyze_table, must_include (MUST_INCLUDE_CASES — ý bắt buộc của 9 ca chính sách thật). partial_state = ca thật đã tìm
vé (bộ lọc có chặng + ngày) nhưng chat_turn_logs không lưu last_search → trạng thái thiếu kết quả tìm vé, evaluate_final_response báo
riêng (ca có must_include không gắn cờ này).
"""
import argparse
import json
import re
from pathlib import Path

from sqlalchemy import text

from app.ai_orchestrator.graph import turn_facts
from app.ai_orchestrator.graph.nodes import analyze_flights_node, search_flight_node
from app.core.constants import ContextTag
from app.database.database import engine
from app.utils import validators
from app.utils.flight_analysis import build_analysis_context
from app.utils.flight_view import brief_flights
from app.utils.promo_injector import PROMO_HINT_TAG
from scripts.evaluation import paths as eval_paths

OUT_PATH = eval_paths.FINAL_EVAL
HISTORY_TURNS = 4
BOT_REPLY_MAX_CHARS = 600            # lịch sử dựng lại: câu bot cũ (node cắt tiếp còn 300)
# final_context = node_results nối bằng "\n\n"; mỗi phần bắt đầu bằng thẻ "[…]" → tách lại tại đó
PART_SPLIT = re.compile(r"\n\n(?=\[)")
REF_LINE = re.compile(r"^  \[([A-Z]{2})-(\d+)\] (.*)$")
SOURCE_LINE = re.compile(r"^  Nguồn: (\S+)")
AIRLINE_BLOCK = re.compile(r"^▶ HÃNG (\w+):", re.MULTILINE)
REAL_TURNS_SQL = text(r"""
    SELECT t.id, t.conversation_id, t.created_at, t.user_message, t.response_text, t.final_context,
           t.filters_after, m.ui_actions
    FROM chat_turn_logs t LEFT JOIN messages m ON m.id = t.message_id
    WHERE t.final_context LIKE '[KIẾN THỨC NGHIỆP VỤ%'
       OR t.final_context LIKE '%[THÔNG TIN KHUYẾN MÃI%'
       OR t.final_context LIKE '[CÂU HỎI NGOÀI PHẠM VI%'
    ORDER BY t.created_at""")
EXTRA_TURN_SQL = text("""
    SELECT t.id, t.conversation_id, t.created_at, t.user_message, t.response_text, t.final_context,
           t.filters_after, m.ui_actions
    FROM chat_turn_logs t LEFT JOIN messages m ON m.id = t.message_id
    WHERE CAST(t.id AS TEXT) LIKE :id_prefix""")
HISTORY_SQL = text("""
    SELECT user_message, response_text FROM chat_turn_logs
    WHERE conversation_id = :conversation_id AND created_at < :created_at
    ORDER BY created_at DESC LIMIT :limit""")
FOUND = f"{ContextTag.FLIGHT_FOUND}: Đã tải xong danh sách chuyến bay."
FILTERED = f"{ContextTag.FILTER_APPLIED}: Đã áp dụng bộ lọc."
# câu hỏi so sánh (final_prompt: bảng chính sách CHỈ khi khách hỏi so sánh)
COMPARE_WORDS = re.compile(r"so sánh|hãng nào|khác gì|\bhơn\b", re.IGNORECASE)
NAMED_AIRLINE = re.compile(r"vietnam airlines|vietjet|\bvn\b|\bvj\b|\bvna\b", re.IGNORECASE)
CORE_SEARCH_FIELDS = ("origin", "destination", "departure_date")
# ca chính sách thật có ý BẮT BUỘC (evaluate_final_response: must_include_ok + coverage = tỉ lệ ý có mặt). Đầu id chat_turn_logs →
# (id ca — None = giữ "real-XX", danh sách ý). Mỗi ý: chuỗi con sau chuẩn hoá (bỏ **, "07" ≡ "7", "10 kg" ≡ "10kg");
# "a|b" = chấp nhận 1 trong các cách viết. Ý lấy từ ĐÚNG đoạn trả lời câu hỏi trong context đã lưu của lượt đó (11/2026).
# Ca có must_include không gắn partial_state: câu hỏi chính sách thuần, không phụ thuộc kết quả tìm vé.
MUST_INCLUDE_CASES = {
    # "xác nhận sức khỏe" (22/11/2026): câu trả lời thật bỏ sót người đi cùng ≥ 18 tuổi
    "b0cd0e34": ("health-clearance", ["07 ngày", "14 ngày", "18 tuổi", "phòng vé"]),
    # chỉ giữ ý chính (người dùng duyệt 23/11/2026): bỏ phí quá cước (real-01), giấy khai sinh (real-05), 12kg / 18kg hạng
    # trên của VN (real-12, real-14), "2 tuổi" em bé (policy-vj-carry)
    "9875c804": (None, ["1 kiện", "phụ kiện", "10kg"]),                              # xách tay VN
    "c163a43e": (None, ["xách tay", "ký gửi", "lithium"]),                           # sạc dự phòng (VJ)
    "b5842079": (None, ["14 ngày", "đủ tháng", "18 tuổi"]),                         # bé mấy tháng được bay
    "92a28a68": (None, ["12:00|12h|12 giờ", "14:00|14h|14 giờ", "thứ 6|thứ sáu", "thuế"]),   # vé 0 đồng VJ
    "c456c824": (None, ["10kg", "phụ kiện"]),                                       # xách tay theo hạng (VN)
    "4f94eba6": (None, ["10kg", "7kg", "skyboss"]),                                  # xách tay 2 hãng (real-14)
    "a2d1a015": (None, ["tự chuẩn bị", "xách tay", "chất lỏng|hạn chế"]),             # tự mang suất ăn chay
    "087d0991": ("policy-vj-carry", ["7kg", "14kg", "18kg"]),                        # xách tay VJ theo hạng
}
# lượt chính sách có context mở đầu bằng thẻ khác (vd "[CẬP NHẬT TỪ KHÁCH HÀNG]") → REAL_TURNS_SQL không lấy; lấy riêng
# theo id để KHÔNG đổi số thứ tự real-XX của các ca cũ
EXTRA_REAL_TURNS = ("087d0991",)


def main() -> None:
    parser = argparse.ArgumentParser(description="Dựng bộ ca đánh giá final_response (đọc chat_turn_logs, CHỈ ĐỌC)")
    parser.add_argument("--out", type=Path, default=OUT_PATH)
    args = parser.parse_args()
    cases = real_cases() + synthetic_cases()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as file:
        for case in cases:
            file.write(json.dumps(case, ensure_ascii=False, default=str) + "\n")
    groups: dict[str, int] = {}
    for case in cases:
        groups[case["group"]] = groups.get(case["group"], 0) + 1
    print(f"{len(cases)} ca → {args.out}")
    print(", ".join(f"{group}: {count}" for group, count in sorted(groups.items())))


# ── ca thật ───────────────────────────────────────────────────────────────────────────────────────────────────

def real_cases() -> list[dict]:
    with engine.connect() as connection:
        connection.execute(text("SET TRANSACTION READ ONLY"))
        turns = connection.execute(REAL_TURNS_SQL).mappings().all()
        cases = [_real_case(connection, turn, f"real-{index:02d}") for index, turn in enumerate(turns, 1)]
        for id_prefix in EXTRA_REAL_TURNS:
            turn = connection.execute(EXTRA_TURN_SQL, {"id_prefix": f"{id_prefix}%"}).mappings().first()
            if turn:
                cases.append(_real_case(connection, turn, f"real-{id_prefix}"))
        connection.rollback()
    return [case for case in cases if case]


def _real_case(connection, turn, case_id: str) -> dict | None:
    parts = PART_SPLIT.split(turn["final_context"] or "")
    group = _real_group(parts)
    if group is None:
        return None
    history_rows = connection.execute(HISTORY_SQL, {"conversation_id": turn["conversation_id"],
                                                    "created_at": turn["created_at"],
                                                    "limit": HISTORY_TURNS}).mappings().all()
    history = [f"User: {row['user_message']}\nBot: {(row['response_text'] or '')[:BOT_REPLY_MAX_CHARS]}"
               for row in reversed(history_rows)]
    ui_actions = [action for action in turn["ui_actions"] or [] if action.get("type") != "show_sources"]
    policy_text = "\n\n".join(part for part in parts if part.startswith(ContextTag.POLICY_INFO))
    airlines = AIRLINE_BLOCK.findall(policy_text)
    question = turn["user_message"] or ""
    comparing = bool(COMPARE_WORDS.search(question))
    expect = {"mode": "llm", "airlines": airlines, "policy_table": len(airlines) > 1 and comparing,
              "policy_headings": len(airlines) > 1 and not comparing and not NAMED_AIRLINE.search(question)}
    filters = turn["filters_after"] or {}
    partial = all(filters.get(field_name) for field_name in CORE_SEARCH_FIELDS)
    named = MUST_INCLUDE_CASES.get(str(turn["id"])[:8])
    if named:
        case_id = named[0] or case_id
        expect["must_include"] = named[1]
        partial = False
    return {
        "id": case_id, "group": group, "source": f"chat_turn_logs {turn['id']}",
        "partial_state": partial,
        "state": {"search_filters": turn["filters_after"] or {}, "policy_sources": policy_refs(policy_text)},
        "node_results": parts, "ui_actions": ui_actions, "history": history,
        "question": turn["user_message"], "expect": expect,
    }


def _real_group(parts: list[str]) -> str | None:
    tags = {tag for part in parts for tag in (ContextTag.POLICY_INFO, ContextTag.PROMO_INFO,
                                                ContextTag.OUT_OF_SCOPE, ContextTag.FLIGHT_FOUND)
            if part.startswith(tag) or f"\n{tag}" in part}
    if len(tags) > 1:
        return "multi"
    if ContextTag.PROMO_INFO in tags:
        return "promo"
    if ContextTag.OUT_OF_SCOPE in tags:
        return "out_of_scope"
    if ContextTag.POLICY_INFO in tags:
        policy = "\n\n".join(parts)
        if "Không tìm thấy dữ liệu cho hãng" in policy:
            return "policy_missing_airline"
        return "policy_2_airlines" if len(AIRLINE_BLOCK.findall(policy)) > 1 else "policy_1_airline"
    return None


def policy_refs(context: str) -> list[dict]:
    """Mã đoạn → trang, đọc lại từ context chính sách (đúng định dạng retrieval._policy_context)."""
    refs, current = [], None
    for line in context.split("\n"):
        header = REF_LINE.match(line)
        if header:
            current = {"code": f"{header.group(1)}-{int(header.group(2))}", "airline": header.group(1),
                       "title": header.group(3).split(" (")[0], "url": ""}
            refs.append(current)
            continue
        source = SOURCE_LINE.match(line)
        if source and current is not None and not current["url"]:
            current["url"] = source.group(1)
    return refs


# ── ca dựng bằng code node ────────────────────────────────────────────────────────────────────────────────────

def _flight(offer_id, number, price, departure, arrival, duration, stops=0, cabin_bag="1 kiện", checked="1 kiện",
            origin="SGN", destination="BKK", day="2027-01-10", fare="STANDARD", aircraft="A321", back=None):
    itineraries = [{"flightNumber": number, "duration": duration, "stops": stops,
                    "departure": {"iata": origin, "at": f"{day}T{departure}:00"},
                    "arrival": {"iata": destination, "at": f"{day}T{arrival}:00"},
                    "segmentDetails": [{"aircraft": aircraft}]}]
    if back:
        itineraries.append(back)
    return {"id": offer_id, "airlines": [number[:2]], "price": price, "currency": "VND", "originalPrice": 1,
            "cabin": "ECONOMY", "fareOption": fare, "cabinBaggage": cabin_bag, "checkedBaggage": checked,
            "itineraries": itineraries}


# SGN → BKK 10/01/2027 (giá theo mức Duffel test trả 11/2026, đã ×25.450): VJ rẻ, không kèm ký gửi; VN đắt hơn
BKK = [_flight("off_bkk1", "VJ0805", 2_562_815, "17:35", "19:05", "1h 30m", checked="Không kèm ký gửi", fare="Eco"),
       _flight("off_bkk2", "VN0601", 2_919_115, "08:35", "10:15", "1h 40m"),
       _flight("off_bkk3", "VJ0801", 2_790_000, "06:10", "07:40", "1h 30m", checked="Không kèm ký gửi", fare="Eco"),
       _flight("off_bkk4", "VN0615", 3_420_000, "19:20", "21:00", "1h 40m", aircraft="A350"),
       _flight("off_bkk5", "VJ0809", 3_010_000, "21:45", "23:15", "1h 30m", fare="Deluxe")]
# HAN → DAD 05/12/2026 (nội địa)
DAD = [_flight("off_dad1", "VJ0503", 1_213_965, "06:00", "07:20", "1h 20m", origin="HAN", destination="DAD",
               day="2026-12-05", checked="Không kèm ký gửi", fare="Eco"),
       _flight("off_dad2", "VN0157", 2_206_515, "09:00", "10:20", "1h 20m", origin="HAN", destination="DAD",
               day="2026-12-05"),
       _flight("off_dad3", "VN0171", 2_350_000, "13:15", "14:35", "1h 20m", origin="HAN", destination="DAD",
               day="2026-12-05", stops=0),
       _flight("off_dad4", "VJ0521", 1_480_000, "18:30", "19:50", "1h 20m", origin="HAN", destination="DAD",
               day="2026-12-05", fare="Deluxe")]
BKK_FILTERS = {"origin": "SGN", "destination": "BKK", "departure_date": "2027-01-10", "adults": 1}
DAD_FILTERS = {"origin": "HAN", "destination": "DAD", "departure_date": "2026-12-05", "adults": 2}


def _fare(flight: dict, fare: str, price: int, change=None, refund=None, checked="1 kiện", aircraft="Airbus A321"):
    """Cùng chuyến, khác hạng vé (như Duffel trả nhiều offer cho 1 chuyến) + điều kiện đổi / hoàn, tên máy bay."""
    leg = dict(flight["itineraries"][0], segmentDetails=[{"aircraft": "321", "aircraftName": aircraft}])
    return dict(flight, id=f"{flight['id']}_{fare.lower()}", fareOption=fare, price=price, checkedBaggage=checked,
                changeCondition=change, refundCondition=refund, itineraries=[leg])


# như ảnh test 11/2026: VJ1513 + VN0157 Lite / Classic / Flex (HAN → SGN). Phí theo USD Duffel ×25.450
SGN_FILTERS = {"origin": "HAN", "destination": "SGN", "departure_date": "2026-12-05", "adults": 1}
VJ1513 = _flight("off_sgn1", "VJ1513", 1_450_000, "06:00", "08:05", "2h 5m", origin="HAN", destination="SGN",
                 day="2026-12-05", fare="Eco", checked="Không kèm ký gửi")
VN0157 = _flight("off_sgn2", "VN0157", 0, "09:00", "11:10", "2h 10m", origin="HAN", destination="SGN", day="2026-12-05")
SGN = [_fare(VJ1513, "Eco", 1_450_000, checked="Không kèm ký gửi", aircraft="Airbus A321neo"),
       _fare(VN0157, "Lite", 1_890_000, {"allowed": True, "penalty": 1_145_250}, {"allowed": False, "penalty": None},
             checked="Không kèm ký gửi"),
       _fare(VN0157, "Classic", 2_350_000, {"allowed": True, "penalty": 636_250}, {"allowed": True, "penalty": 1_272_500}),
       _fare(VN0157, "Flex", 3_120_000, {"allowed": True, "penalty": 0}, {"allowed": True, "penalty": 636_250})]
SIX = BKK + [_flight("off_bkk6", "VN0607", 3_650_000, "13:05", "14:45", "1h 40m")]


def _searched(filters: dict, flights: list[dict]) -> dict:
    core = {key: value for key, value in filters.items() if key in turn_facts.CORE_FIELDS}
    return {"search_filters": filters, "current_search_id": "s1",
            "last_search": turn_facts.new_last_search(turn_facts.SEARCH_FOUND, core, "s1", brief_flights(flights))}


def _case(case_id, group, state, node_results, question, mode, ui_actions=None, history=None, **expect):
    return {"id": case_id, "group": group, "source": "dựng bằng code node", "state": state,
            "node_results": node_results, "ui_actions": ui_actions or [], "history": history or [],
            "question": question, "expect": {"mode": mode, **expect}}


def _analysis(flights, passengers=1, criteria=None, **targets) -> str:
    context = build_analysis_context(flights=flights, passengers=passengers, criteria=criteria, **targets)
    return f"{ContextTag.FLIGHT_ANALYSIS}:\n{context}"


def synthetic_cases() -> list[dict]:
    no_search = {"search_filters": {}}
    date_form = {"type": "require_date", "payload": {"field": "departure_date", "min_date": "2026-11-22"}}
    location_form = {"type": "require_location", "payload": {"target_field": "origin", "suggestions": []}}
    age_form = {"type": "require_age_confirmation", "payload": {"count_hint": 2}}
    select_form = {"type": "require_flight_selection", "payload": {"search_id": "s1"}}
    panel_promo = {"type": "show_promo_card", "payload": {"placement": "flight_panel", "promos": [{}, {}]}}
    missing = validators.MISSING_INFO_PREFIX
    policy_hint = (f"{ContextTag.POLICY_INFO}\nCÂU HỎI: hành lý ký gửi\n\n▶ HÃNG VN:\n  [VN-1] Điều kiện giá vé > 4. "
                   "Hành lý\n  - Hành lý xách tay: 1 kiện và 1 phụ kiện. Tổng trọng lượng không quá 10kg.\n  - Hành "
                   "lý ký gửi: 1 kiện (23kg).\n  Nguồn: https://www.vietnamairlines.com/vn/vi/fare-conditions/eco")
    missing_vj = policy_hint.replace("CÂU HỎI: hành lý ký gửi",
                                     "CÂU HỎI: hành lý ký gửi\n(Không tìm thấy dữ liệu cho hãng: VJ — nói rõ với khách.)")
    vn_refs = [{"code": "VN-1", "airline": "VN", "title": "Điều kiện giá vé",
                "url": "https://www.vietnamairlines.com/vn/vi/fare-conditions/eco"}]
    return [
        # tìm vé
        _case("s-found-1", "search_found", _searched(BKK_FILTERS, BKK), [FOUND], "vé Sài Gòn đi Bangkok 10/1", "template"),
        _case("s-found-2", "search_found", _searched(DAD_FILTERS, DAD), [FOUND], "Hà Nội đi Đà Nẵng 5/12, 2 người lớn",
              "template"),
        _case("s-found-3", "search_found", _searched({**BKK_FILTERS, "preferred_airlines": ["VN"]}, BKK),
              [f"{ContextTag.USER_UPDATE}: Đổi thông số cốt lõi (destination).", FOUND],
              "vé VN đi Bangkok 10/1", "template"),
        _case("s-found-4", "search_found", _searched({**DAD_FILTERS, "adults": 1, "non_stop": True}, DAD), [FOUND],
              "bay thẳng Hà Nội Đà Nẵng 5/12", "template"),
        _case("s-zero-1", "zero_after_filter", _searched({**BKK_FILTERS, "max_price": 2_000_000}, BKK), [FOUND],
              "vé đi Bangkok 10/1 dưới 2 triệu", "template"),
        _case("s-zero-2", "zero_after_filter", _searched({**DAD_FILTERS, "start_hour": 22}, DAD),
              [f"{ContextTag.USER_UPDATE}: Đổi bộ lọc hiển thị (start_hour).", FILTERED], "chuyến sau 10 giờ tối",
              "template"),
        _case("s-none-1", "not_found", {"search_filters": {**BKK_FILTERS, "origin": "PQC"}},
              [search_flight_node.NOT_FOUND_NOTE], "vé Phú Quốc đi Bangkok 10/1", "template"),
        _case("s-none-2", "not_found", {"search_filters": {**DAD_FILTERS, "destination": "VDO"}},
              [search_flight_node.NOT_FOUND_NOTE], "Hà Nội đi Vân Đồn 5/12", "template"),
        # lọc
        _case("f-1", "filter", _searched({**BKK_FILTERS, "preferred_airlines": ["VJ"]}, BKK),
              [f"{ContextTag.USER_UPDATE}: Đổi bộ lọc hiển thị (preferred_airlines).", FILTERED], "chỉ hiện Vietjet",
              "template"),
        _case("f-2", "filter", _searched(BKK_FILTERS, BKK), [FILTERED], "bỏ hết bộ lọc", "template"),
        _case("f-3", "filter", _searched({**DAD_FILTERS, "sort_preference": "price_asc"}, DAD), [FILTERED],
              "sắp xếp giá từ thấp đến cao", "template"),
        _case("f-4", "filter", _searched({**DAD_FILTERS, "start_hour": 8, "end_hour": 14}, DAD), [FILTERED],
              "chuyến từ 8h đến 14h thôi", "template"),
        # form
        _case("form-date-1", "form_date", {"search_filters": {"origin": "SGN", "destination": "PQC"}},
              [f"{missing}ngày đi (departure_date)."], "tìm vé đi Phú Quốc", "template", [date_form]),
        _case("form-date-2", "form_date", {"search_filters": {**BKK_FILTERS, "departure_date": None}},
              [validators.DEPARTURE_IN_PAST], "vé đi Bangkok ngày 1/1/2026", "template", [date_form]),
        _case("form-loc-1", "form_location", {"search_filters": {"departure_date": "2026-12-20"}},
              [f"{missing}điểm đi (origin), điểm đến (destination)."], "tìm vé ngày 20/12", "template",
              [location_form]),
        _case("form-loc-2", "form_location", {"search_filters": {"destination": "DAD", "departure_date": "2026-12-20"}},
              [f"{missing}điểm đi (origin)."], "vé đi Đà Nẵng 20/12", "template", [location_form]),
        _case("form-age-1", "form_age", {"search_filters": {**DAD_FILTERS, "need_age_confirmation": True}},
              [validators.NEED_CHILD_AGE], "2 người lớn 2 trẻ em đi Đà Nẵng 5/12", "template", [age_form]),
        _case("form-age-2", "form_age", {"search_filters": {**BKK_FILTERS, "need_age_confirmation": True}},
              [validators.NEED_CHILD_AGE], "đi Bangkok với bé nhà mình", "template", [age_form]),
        _case("form-sel-1", "form_select", _searched(BKK_FILTERS, BKK),
              [f"{ContextTag.NEED_FLIGHT_SELECTION}: Form chọn chuyến đã hiện — mời khách tick chọn các chuyến muốn so "
               "sánh trên màn hình."], "so sánh giúp mình", "template", [select_form]),
        _case("form-sel-2", "form_select", _searched(DAD_FILTERS, DAD),
              [f"{ContextTag.NEED_FLIGHT_SELECTION}: Form chọn chuyến đã hiện — mời khách tick chọn các chuyến muốn so "
               "sánh trên màn hình."], "so sánh hai chuyến đầu tiên", "template", [select_form]),
        _case("unsupported-1", "form_date", {"search_filters": {"origin": "HAN", "destination": "SGN"}},
              [f"{validators.UNSUPPORTED_AIRLINE_PREFIX}'QH'. Chỉ hỗ trợ VN, VJ.", f"{missing}ngày đi (departure_date)."],
              "vé Bamboo Hà Nội đi Sài Gòn", "template", [date_form]),
        # so sánh chuyến
        _case("an-1", "analyze_2", _searched(BKK_FILTERS, BKK),
              [_analysis(BKK, target_flights=["VJ0805", "VN0601"])], "so sánh VJ0805 và VN0601", "llm",
              analyze_table=True),
        _case("an-2", "analyze_2", _searched(DAD_FILTERS, DAD),
              [_analysis(DAD, passengers=2, target_airlines=["VN", "VJ"])], "so sánh Vietnam Airlines với Vietjet", "llm",
              analyze_table=True),
        _case("an-3", "analyze_2", _searched(BKK_FILTERS, BKK),
              [_analysis(BKK, target_offer_ids=["off_bkk1", "off_bkk3", "off_bkk5"])],
              "(khách tick chọn 3 chuyến để so sánh)", "llm", analyze_table=True),
        _case("an-crit-1", "analyze_criteria", _searched(BKK_FILTERS, BKK),
              [_analysis(BKK, criteria=["BAGGAGE"], target_flights=["VJ0805", "VN0601"])],
              "VJ0805 với VN0601 chuyến nào hành lý tốt hơn", "llm", analyze_table=True, analysis_criteria=["BAGGAGE"]),
        _case("an-crit-2", "analyze_criteria", _searched(DAD_FILTERS, DAD),
              [_analysis(DAD, passengers=2, criteria=["TIME", "PRICE"], target_flights=["VJ0503", "VN0157"])],
              "VJ503 và VN157 chuyến nào giờ đẹp hơn, rẻ hơn bao nhiêu", "llm", analyze_table=True,
              analysis_criteria=["TIME", "PRICE"]),
        _case("an-fares", "analyze_2", _searched(SGN_FILTERS, SGN),
              [_analysis(SGN, target_offer_ids=[flight["id"] for flight in SGN])],
              "(khách tick chọn VJ1513 và VN0157 Lite / Classic / Flex để so sánh)", "llm", analyze_table=True),
        _case("an-six", "analyze_2", _searched(BKK_FILTERS, SIX),
              [_analysis(SIX, target_offer_ids=[flight["id"] for flight in SIX])],
              "(khách tick chọn 6 chuyến để so sánh)", "llm", analyze_table=True),
        _case("an-crit-3", "analyze_criteria", _searched(BKK_FILTERS, BKK),
              [_analysis(BKK, target_flights=["VN0601", "VN0615"])], "VN0601 và VN0615 chuyến nào đúng giờ hơn", "llm",
              analyze_table=True),
        # chính sách thiếu hãng (dựng — kho thật chưa có lượt nào)
        _case("pol-miss-1", "policy_missing_airline", {"search_filters": {}, "policy_sources": vn_refs}, [missing_vj],
              "hành lý ký gửi của VN và Vietjet", "llm", airlines=["VN"]),
        # chào hỏi
        _case("greet-1", "greeting", no_search, [], "chào bạn", "llm"),
        _case("greet-2", "greeting", no_search, [], "cảm ơn nhé, mình hiểu rồi", "llm",
              history=["User: hành lý xách tay VJ mấy kg\nBot: Dạ, Vietjet cho mang 7kg hành lý xách tay ạ."]),
        # lỗi
        _case("err-1", "error", {"search_filters": {}, "error_msg": "extract_failed"}, [], "vé đi Huế mai", "template"),
        _case("err-2", "error", {"search_filters": DAD_FILTERS}, [search_flight_node.SEARCH_ERROR_NOTE],
              "Hà Nội đi Đà Nẵng 5/12", "template"),
        _case("err-3", "error", _searched(BKK_FILTERS, BKK), [analyze_flights_node.EXPIRED_NOTE], "so sánh giúp mình",
              "template"),
        # nhiều yêu cầu
        _case("multi-1", "multi", {**_searched(BKK_FILTERS, BKK), "policy_sources": vn_refs}, [FOUND, policy_hint],
              "tìm vé Sài Gòn đi Bangkok 10/1 và cho hỏi hành lý ký gửi VN", "llm", airlines=["VN"]),
        _case("multi-2", "multi", _searched(DAD_FILTERS, DAD), [FOUND, f"{PROMO_HINT_TAG}: Có 2 khuyến mãi khớp chặng"],
              "Hà Nội đi Đà Nẵng 5/12 2 người", "template", [panel_promo]),
        _case("multi-3", "multi", {"search_filters": {"origin": "SGN", "destination": "DLI"}},
              [f"{ContextTag.OUT_OF_SCOPE}: 'thời tiết Đà Lạt thế nào' nằm ngoài phạm vi hỗ trợ. Từ chối lịch sự và "
               "hướng khách về dịch vụ vé máy bay.", f"{missing}ngày đi (departure_date)."],
              "thời tiết Đà Lạt thế nào, tìm vé SG đi Đà Lạt", "llm", [date_form]),
        _case("multi-4", "multi", {"search_filters": {"origin": "HAN"}},
              [f"{validators.UNSUPPORTED_AIRLINE_PREFIX}'QH'. Chỉ hỗ trợ VN, VJ.", validators.TOO_MANY_PASSENGERS],
              "vé Bamboo cho 12 người", "template"),
        _case("multi-5", "multi", _searched({**DAD_FILTERS, "max_price": 1_300_000}, DAD), [FOUND, policy_hint],
              "Hà Nội Đà Nẵng 5/12 dưới 1tr3, hành lý ký gửi VN bao nhiêu kg",
              "llm", airlines=["VN"]),
    ]


if __name__ == "__main__":
    main()
