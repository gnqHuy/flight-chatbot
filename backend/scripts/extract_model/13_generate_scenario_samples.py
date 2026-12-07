"""
scripts/extract_model/13_generate_scenario_samples.py — C1 / C3: kịch bản + NHÃN CODE cho train A (~250) và val kịch bản (~165) của 7_final,
rồi chia lô cho Gem "Realize vé máy bay" (quy trình 02_generate_gemini_batches cũ: Gem chỉ viết câu + spans, nhãn do code).

  python -m scripts.extract_model.13_generate_scenario_samples [--train 250 --val 165 --size 50]

Dùng lại từ điển / hàm phụ của scripts/extract_model/01_generate_scenarios.py (file cũ KHÔNG sửa). Trong tiến trình này thay 3 chỗ
của module cũ cho đúng quy ước đã chốt khi duyệt golden_v2 / bước 1:
  - g_policy: chủ đề theo 24 nhóm của golden_v2, chọn xoay vòng (mỗi chủ đề 3–8 % số câu chính sách);
  - g_filter: đổi hãng → reset ĐÚNG trường đang chứa hãng cũ (luật duyệt 27/11/2026, label_rules._airline_change);
  - multi_intent: có vế tìm vé mới thì không thêm vế lọc tách riêng (lọc nói cùng câu tìm vé → gộp vào search_flight).
Bộ sinh mới dồn vào điểm yếu ft-v3 trên val_eval (c0_val_eval_errors.md) + danh sách người dùng (01/12/2026).
Seed mới (train 4001, val 4002), id mới (A0001…, VS001…). Ghi data/finetune/v4/1_scenarios_v4/{train_a,val_s}.jsonl và
data/finetune/v4/2_gemini_v4/in/{train_a,val_s}_NNN.txt. Không gọi API.
"""
import importlib
import argparse
import json
from collections import Counter

base = importlib.import_module("scripts.extract_model.01_generate_scenarios")
from scripts.extract_model import golden_and_training_paths
from scripts.extract_model import label_rules

SCENARIO_DIR = golden_and_training_paths.V4_DATA / "1_scenarios_v4"
GEMINI_IN = golden_and_training_paths.V4_DATA / "2_gemini_v4" / "in"
TRAIN_SEED, VAL_SEED = 4001, 4002
R = base.R                              # dùng chung bộ sinh ngẫu nhiên của module cũ (seed đặt ở main)

# 24 chủ đề chính sách của golden_v2 → các topic_keyword (khoá POLICY cũ, đã có "ý cụ thể")
POLICY_GROUPS = {
    "bảo hiểm du lịch": ["bảo hiểm du lịch", "TripCARE"],
    "check-in / giờ đóng quầy": ["check-in online", "giờ đóng quầy", "thẻ lên tàu bay"],
    "hoãn / hủy chuyến": ["chậm chuyến", "hủy chuyến", "đổi lịch bay từ hãng"],
    "chọn chỗ ngồi": ["đặt chỗ ngồi"],
    "giấy tờ tùy thân nội địa": ["giấy tờ tùy thân"],
    "hoàn / hủy vé": ["hoàn vé", "credit shell", "vé khứ hồi bỏ chặng"],
    "hành khách cần hỗ trợ": ["xe lăn", "hành khách khuyết tật", "người cao tuổi", "chó dẫn đường"],
    "hành lý ký gửi / quá cước": ["hành lý ký gửi", "hành lý quá khổ"],
    "hành lý xách tay": ["hành lý xách tay"],
    "hạng vé": ["hạng ghế", "SkyBOSS", "Deluxe"],
    "hội viên & tích dặm": ["tích dặm", "Bông Sen Vàng", "Lotusmiles", "hội viên FUN"],
    "mua thêm hành lý": ["mua thêm hành lý"],
    "nâng hạng vé": ["nâng hạng"],
    "nối chuyến / quá cảnh": ["nối chuyến", "di chuyển giữa nhà ga"],
    "phòng chờ / quầy thủ tục": ["phòng chờ"],
    "mang thai / sức khỏe": ["phụ nữ mang thai", "xác nhận sức khỏe", "bay khi đang ốm"],
    "suất ăn": ["suất ăn", "suất ăn đặc biệt", "mang đồ ăn lên máy bay"],
    "thanh toán / giữ chỗ / VAT": ["thanh toán", "hóa đơn VAT", "đặt vé gấp"],
    "thú cưng": ["vận chuyển thú cưng"],
    "thất lạc / để quên đồ": ["hành lý thất lạc", "bồi thường hành lý", "để quên đồ trên máy bay"],
    "trẻ em / em bé": ["trẻ em đi một mình", "em bé sơ sinh", "giấy tờ cho trẻ em", "xe đẩy em bé"],
    "visa / nhập cảnh": ["visa", "hộ chiếu"],
    "vật phẩm đặc biệt": ["chất lỏng", "sạc dự phòng", "nhạc cụ", "dụng cụ thể thao", "vật phẩm cấm", "rượu bia",
                          "kim tiêm y tế"],
    "đổi vé / ngày / tên": ["đổi ngày bay", "đổi tên hành khách"],
}
# "hãng có hỗ trợ xin visa không" gần "làm visa hộ" (= out_of_scope theo quy ước golden_v2) → bỏ ý này khỏi chính sách
DROPPED_ANGLES = ("hãng có hỗ trợ xin visa không",)
# dịch vụ không hỗ trợ / ngoài phạm vi (quy ước golden_v2: làm visa hộ / đổi tiền / thuê xe → out_of_scope)
OOS_SERVICES = ["gọi taxi từ sân bay về trung tâm", "làm visa hộ", "đổi tiền ngoại tệ", "thuê xe tự lái",
                "thuê xe máy ở nơi đến", "đặt xe đưa đón sân bay", "làm hộ chiếu nhanh", "đặt phòng khách sạn",
                "mua sim du lịch", "đặt tour tham quan"]
# trẻ ở ranh giới tuổi: (cách nói, entity) — 2 tuổi = trẻ em, 12 tuổi = người lớn, < 24 tháng = em bé
AGE_TRAPS = [("bé 2 tuổi", {"children": 1}), ("con 12 tuổi", {"adults": 1}), ("bé 23 tháng", {"infants": 1}),
             ("bé tròn 1 tuổi", {"infants": 1}), ("cháu 11 tuổi", {"children": 1}), ("con trai 13 tuổi", {"adults": 1}),
             ("bé 18 tháng", {"infants": 1}), ("bé vừa 2 tuổi", {"children": 1})]
RELATIVE_DAYS = ["lùi 1 ngày", "ngày hôm sau", "sớm hơn 2 hôm", "dời sau 3 ngày", "hôm trước đó", "lùi lại 2 ngày"]
DIRECTIONS = {"HAN": "ra Hà Nội", "SGN": "vào Sài Gòn", "DAD": "ra Đà Nẵng", "HPH": "ra Hải Phòng", "VII": "ra Vinh",
              "PQC": "ra Phú Quốc", "VCA": "về Cần Thơ"}
ANALYZE_ASKS = [("nên chọn chuyến nào tốt nhất", []), ("chuyến nào đáng mua nhất", []),
                ("nên chọn chuyến nào, ưu tiên giá rẻ và bay nhanh", ["PRICE", "DURATION"]),
                ("chuyến nào tốt nhất về giờ bay", ["TIME"]), ("ưu nhược điểm các chuyến đang xem", [])]
AIRLINE_COMPARE = [("hãng nào dễ đổi vé hơn", "FLEXIBILITY"), ("hãng nào hành lý tốt hơn", "BAGGAGE"),
                   ("hãng nào dịch vụ tốt hơn", "SERVICE"), ("hãng nào rẻ hơn", "PRICE")]
TRAIN_STYLES = ["chuẩn", "chuẩn", "văn nói thân mật", "ngắn gọn kiểu chat", "không dấu", "không dấu",
                "viết tắt + không dấu", "viết tắt + không dấu", "viết tắt + không dấu", "có lỗi gõ nhẹ",
                "lịch sự trang trọng"]


# ── thay 3 chỗ của module cũ (chỉ trong tiến trình này) ──────────────────────────────────────────────────────

class PolicyCycle:
    """Xoay vòng 24 nhóm chủ đề (xáo theo seed) → mỗi nhóm xuất hiện đều."""

    def __init__(self) -> None:
        self.queue: list[str] = []

    def next_group(self) -> str:
        if not self.queue:
            self.queue = list(POLICY_GROUPS)
            R.shuffle(self.queue)
        return self.queue.pop()


POLICY_CYCLE = PolicyCycle()


def g_policy_v4(_today):
    keyword = base.pick(POLICY_GROUPS[POLICY_CYCLE.next_group()])
    lock, angles = base.POLICY[keyword]
    angles = [angle for angle in angles if angle not in DROPPED_ANGLES] or angles
    entities = {"topic_keyword": keyword}
    hints = [f"hỏi về: {keyword}", f"ý cụ thể: {base.pick(angles)}"]
    if R.random() < (0.6 if lock else 0.4):
        airline = lock or base.pick(["VN", "VJ"])
        entities["preferred_airlines"] = [airline]
        hints.append(f"hãng: {base.pick(base.AIRLINE_NAMES[airline])}")
    return base.part("hỏi quy định / chính sách", hints, base.task("policy_question", **entities))


def g_filter_v4(today, state):
    """Như g_filter cũ, riêng nhánh hãng (của bản cũ) thay bằng luật reset mới (chỉ reset trường đang chứa hãng cũ)."""
    part = ORIGINAL_G_FILTER(today, state)
    if set(part["task"].get("entities", {})) & set(label_rules.AIRLINE_FIELDS):
        return airline_filter_part(state)
    return part


def airline_filter_part(state: dict, new_airline: str | None = None):
    airline = new_airline or base.pick(["VN", "VJ"])
    name = base.pick(base.AIRLINE_NAMES[airline])
    old_fields = [field for field in label_rules.AIRLINE_FIELDS if state.get(field)]
    if R.random() < 0.5 and not state.get("excluded_airlines"):
        entities = {"excluded_airlines": [airline]}
        hint = f"bỏ / không đi {name}"
    else:
        entities = {"preferred_airlines": [airline]}
        hint = f"chỉ xem {name}"
    if old_fields and any(state.get(field) != entities.get(field) for field in old_fields):
        entities["reset_params"] = old_fields
        hint += " (đổi hãng, thay cho hãng đang chọn / đang loại)"
    return base.part("lọc / sắp xếp kết quả đang có", [hint], base.task("filter_sort_flights", **entities))


ORIGINAL_G_FILTER = base.g_filter
ORIGINAL_BUILD = base.build


def build_v4(group, today):
    """build cũ; multi_intent có vế tìm vé mới → không có vế lọc tách riêng (thử lại tối đa 20 lần)."""
    for _ in range(20):
        state, history, parts = ORIGINAL_BUILD(group, today)
        intents = [part["task"]["intent"] for part in parts if part["task"]]
        new_search = any(part["brief"] == "tìm vé máy bay" for part in parts)
        if not (group.startswith("multi_intent") and new_search and "filter_sort_flights" in intents):
            return state, history, parts
    return state, history, parts


def patch_base_module() -> None:
    base.g_policy = g_policy_v4
    base.SINGLE["policy"] = g_policy_v4          # SINGLE giữ tham chiếu hàm lúc nạp module → thay cả ở đây
    base.g_filter = g_filter_v4


# ── bộ sinh điểm yếu (trả về state, history, parts) ──────────────────────────────────────────────────────────

def state_with(today, **forced):
    state, history = base.state_after_search(today)
    for key in label_rules.AIRLINE_FIELDS + ("non_stop",):
        if key not in forced:
            continue
        state.pop("preferred_airlines", None)
        state.pop("excluded_airlines", None)
    state.update(forced)
    return state, history


def f_reset_airline(today):
    """C0: câu ngắn đổi hãng / "X cũng được" trên kết quả đang có → filter_sort_flights (không phải search_flight)."""
    kind = R.random()
    if kind < 0.3:
        return f_reset_any_airline(today)
    if kind < 0.55:
        return f_also_airline(today)
    old_field = base.pick(list(label_rules.AIRLINE_FIELDS))
    old_airline = base.pick(["VN", "VJ"])
    state, history = state_with(today, **{old_field: [old_airline]})
    new_airline = "VJ" if old_airline == "VN" else "VN"
    if old_field == "excluded_airlines":
        new_airline = old_airline if R.random() < 0.3 else new_airline     # đang loại X → giờ chỉ xem X
    name = base.pick(base.AIRLINE_NAMES[new_airline])
    entities = {"preferred_airlines": [new_airline], "reset_params": [old_field]}
    hint = base.pick([f"thôi đổi qua {name}", f"chuyển sang xem {name}", f"chỉ lấy {name} thôi"])
    return state, history, [base.part("lọc / sắp xếp kết quả đang có", [f"\"{hint}\" (thay hãng đang lọc)"],
                                      base.task("filter_sort_flights", **entities))]


def f_reset_any_airline(today):
    state, history = state_with(today, preferred_airlines=[base.pick(["VN", "VJ"])])
    hint = base.pick(["hãng nào cũng được", "hãng nào cũng ok", "không cần lọc hãng nữa"])
    return state, history, [base.part("bỏ điều kiện đang áp", [f"\"{hint}\""],
                                      base.task("filter_sort_flights",
                                                reset_params=["preferred_airlines", "excluded_airlines"]))]


def f_also_airline(today):
    """"VN cũng được": đang chỉ xem X → thêm Y vào danh sách (thay giá trị: reset preferred); đang loại Y → bỏ loại."""
    airline = base.pick(["VN", "VJ"])
    other = "VJ" if airline == "VN" else "VN"
    name = base.pick(base.AIRLINE_NAMES[airline])
    if R.random() < 0.5:
        state, history = state_with(today, preferred_airlines=[other])
        entities = {"preferred_airlines": [other, airline], "reset_params": ["preferred_airlines"]}
    else:
        state, history = state_with(today, excluded_airlines=[airline])
        entities = {"reset_params": ["excluded_airlines"]}
    hint = base.pick([f"{name} cũng được", f"{name} cũng ok", f"bay {name} cũng được"])
    return state, history, [base.part("lọc / sắp xếp kết quả đang có", [f"\"{hint}\" (nới bộ lọc hãng)"],
                                      base.task("filter_sort_flights", **entities))]


def f_reset_nonstop(today):
    state, history = state_with(today, non_stop=True)
    hint = base.pick(["nối chuyến cũng được", "quá cảnh cũng không sao", "không cần bay thẳng nữa"])
    return state, history, [base.part("bỏ điều kiện đang áp", [f"\"{hint}\""],
                                      base.task("filter_sort_flights", reset_params=["non_stop"]))]


def f_add_adults(today):
    state, history = base.state_after_search(today)
    if R.random() < 0.5:
        state["adults"] = R.choice([2, 3])
    added = R.choice([1, 1, 2])
    adults = state.get("adults", 1) + added
    hint = base.pick([f"thêm {added} người lớn nữa", f"cho thêm {added} người lớn", f"thêm {added} vé người lớn"])
    return state, history, [base.part("thay đổi yêu cầu tìm vé hiện tại", [f"\"{hint}\""],
                                      base.task("search_flight", adults=adults))]


def f_airline_or(today):
    """Tìm vé mới, chỉ muốn bay "X hoặc Y" → preferred_airlines đủ 2 hãng (lỗi sinh nhãn cũ chỉ giữ hãng cuối)."""
    part = base.g_search(today, with_pax=False, vague_rate=0.0, filters_rate=0.0)
    first, second = R.sample(["VN", "VJ", "QH", "VU"], 2)
    names = [base.pick(base.AIRLINE_NAMES[code]) if code in base.AIRLINE_NAMES else base.OTHER_AIRLINES[code]
             for code in (first, second)]
    joiner = base.pick(["hoặc", "hay", "với"])
    part["hints"].append(f"chỉ muốn bay {names[0]} {joiner} {names[1]} (cả hai hãng đều được)")
    part["task"]["entities"]["preferred_airlines"] = [first, second]
    return {}, [], [part]


def f_oos_service(today):
    service = base.pick(OOS_SERVICES)
    oos = base.part("hỏi dịch vụ ngoài vé máy bay (chatbot không hỗ trợ)", [f"chủ đề: {service}"], base.task("out_of_scope"))
    if R.random() < 0.6:
        return {}, [], [oos]
    return {}, [], [base.g_search(today, filters_rate=0.1), oos]


def f_analyze_best(today):
    """"Nên chọn chuyến nào tốt nhất" → analyze (không phải sort)."""
    state, history = base.state_after_search(today)
    ask, criteria = base.pick(ANALYZE_ASKS)
    entities = {"analysis_criteria": criteria} if criteria else {}
    hints = [f"\"{ask}\" (hỏi tư vấn chọn chuyến, KHÔNG phải yêu cầu sắp xếp / lọc)"]
    return state, history, [base.part("so sánh / phân tích chuyến bay", hints, base.task("analyze_flights", **entities))]


def f_analyze_airlines(today):
    """C0: "VN hay VJ đổi vé dễ hơn / hành lý tốt hơn" → analyze_flights compare_airlines + tiêu chí (không phải policy)."""
    state, history = base.state_after_search(today)
    ask, criterion = base.pick(AIRLINE_COMPARE)
    entities = {"compare_airlines": ["VN", "VJ"], "analysis_criteria": [criterion]}
    hints = [f"so sánh {base.pick(base.AIRLINE_NAMES['VN'])} và {base.pick(base.AIRLINE_NAMES['VJ'])}: \"{ask}\""]
    return state, history, [base.part("so sánh / phân tích chuyến bay", hints, base.task("analyze_flights", **entities))]


def f_day_only(today):
    day = R.randint(1, 28)
    if R.random() < 0.5:
        part = base.g_search(today, with_pax=False, vague_rate=0.0, filters_rate=0.0)
        entities = part["task"]["entities"]
        entities.pop("departure_date", None)
        entities["reset_params"] = ["departure_date"]
        part["hints"] = [hint for hint in part["hints"] if not hint.startswith("ngày đi")] + \
            [f"ngày đi: \"ngày {day}\" (KHÔNG nói tháng)"]
        return {}, [], [part]
    state, history = base.state_after_search(today)
    return state, history, [base.part("thay đổi yêu cầu tìm vé hiện tại",
                                      [f"đổi ngày đi sang \"ngày {day}\" (KHÔNG nói tháng)"],
                                      base.task("search_flight", reset_params=["departure_date"]))]


def f_relative_day(today):
    """"Ngày hôm sau / lùi N ngày" so với ngày bay đang chọn → không ghi ngày, reset (+N chỉ tính từ hôm nay)."""
    state, history = base.state_after_search(today)
    hint = base.pick(RELATIVE_DAYS)
    return state, history, [base.part("thay đổi yêu cầu tìm vé hiện tại",
                                      [f"đổi ngày bay: \"{hint}\" (so với ngày đang tìm)"],
                                      base.task("search_flight", reset_params=["departure_date"]))]


def f_hours(today):
    state, history = base.state_after_search(today)
    kind = R.random()
    if kind < 0.6:
        frame = base.pick(["sáng sớm", "buổi trưa", "đêm khuya", "ban ngày", "buổi tối"])
        start, end = base.HOURS[frame]
        entities, hint = {"start_hour": start, "end_hour": end}, f"chỉ lấy chuyến {frame}"
    elif kind < 0.8:
        hour = R.randint(6, 10)
        entities, hint = {"start_hour": hour + 12}, f"bay sau {hour}h tối" if hour >= 7 else f"bay sau {hour}h chiều"
    else:
        hour = R.randint(7, 10)
        entities, hint = {"end_hour": hour}, f"bay trước {hour}h sáng"
    return state, history, [base.part("lọc / sắp xếp kết quả đang có", [f"\"{hint}\""],
                                      base.task("filter_sort_flights", **entities))]


def f_class_view(today):
    state, history = base.state_after_search(today)
    class_name = base.pick(list(base.CLASSES))
    hint = base.pick([f"xem vé hạng {class_name}", f"cho xem hạng {class_name}", f"chuyển sang hạng {class_name}"])
    return state, history, [base.part("thay đổi yêu cầu tìm vé hiện tại", [f"\"{hint}\" (đổi hạng ghế để tìm lại)"],
                                      base.task("search_flight", travel_class=base.CLASSES[class_name]))]


def f_age_trap(today):
    part = base.g_search(today, with_pax=False, vague_rate=0.0, filters_rate=0.0)
    adults = R.choice([1, 2])
    phrase, extra = base.pick(AGE_TRAPS)
    entities = part["task"]["entities"]
    entities["adults"] = adults + extra.get("adults", 0)
    for key in ("children", "infants"):
        if extra.get(key):
            entities[key] = extra[key]
    part["hints"].append(f"hành khách: \"{adults} người lớn và {phrase}\" (giữ đúng tuổi)")
    return {}, [], [part]


def f_direction(today):
    destination = base.pick(list(DIRECTIONS))
    part = base.g_search(today, with_pax=False, vague_rate=0.1, filters_rate=0.0)
    entities = part["task"]["entities"]
    entities["destination"] = destination
    if entities.get("origin") == destination:
        entities["origin"] = "SGN" if destination != "SGN" else "HAN"
    part["hints"] = [hint for hint in part["hints"] if not hint.startswith(("điểm đến", "điểm đi"))]
    if "origin" in entities:
        part["hints"].insert(0, f"điểm đi: {base.name_of(entities['origin'])}")
    part["hints"].insert(1, f"điểm đến nói kiểu \"{DIRECTIONS[destination]}\"")
    return {}, [], [part]


def f_direction_vague(today):
    """"ra Bắc / vào Nam" không nêu thành phố → KHÔNG gán điểm đến (quy ước 9 training_label_prompt)."""
    part = base.g_search(today, with_pax=False, vague_rate=0.1, filters_rate=0.0)
    entities = part["task"]["entities"]
    entities.pop("destination", None)
    phrase = base.pick(["ra Bắc", "vào Nam", "ra miền Bắc", "vào miền Nam", "ra miền Trung"])
    part["hints"] = [hint for hint in part["hints"] if not hint.startswith("điểm đến")]
    part["hints"].insert(1 if "origin" in entities else 0, f"hướng bay chung chung \"{phrase}\" (KHÔNG nêu thành phố đến)")
    return {}, [], [part]


def f_zero_fare(today):
    promo = base.part("hỏi khuyến mãi", ["hỏi về: vé 0 đồng"], base.task("promo_search", topic_keyword="vé 0 đồng"))
    if R.random() < 0.5:
        return {}, [], [promo]
    return {}, [], [promo, base.g_search(today, filters_rate=0.1)]


def from_group(group):
    return lambda today: build_v4(group, today)


FOCUS = {   # (nhóm ghi vào kịch bản, bộ sinh, trọng số) — tổng ~250 cho train A
    "multi34": ("multi_intent_3_4", from_group("multi_intent_3_4"), 28),
    "reset_airline": ("multi_turn_reset", f_reset_airline, 18),
    "reset_nonstop": ("multi_turn_reset", f_reset_nonstop, 7),
    "add_adults": ("multi_turn_delta", f_add_adults, 14),
    "airline_or": ("search_single", f_airline_or, 12),
    "oos_service": ("out_of_scope", f_oos_service, 18),
    "analyze_best": ("analyze", f_analyze_best, 9),
    "analyze_airlines": ("analyze", f_analyze_airlines, 16),
    "day_only": ("date", f_day_only, 12),
    "relative_day": ("multi_turn_delta", f_relative_day, 15),
    "hours": ("filter_sort", f_hours, 13),
    "class_view": ("multi_turn_delta", f_class_view, 8),
    "age_trap": ("search_passengers", f_age_trap, 18),
    "direction": ("search_single", f_direction, 10),
    "direction_vague": ("search_single", f_direction_vague, 8),
    "zero_fare": ("promo", f_zero_fare, 12),
    "multi2": ("multi_intent_2", from_group("multi_intent_2"), 16),
    "policy": ("policy", from_group("policy"), 16),
}


# ── ghép + xuất ──────────────────────────────────────────────────────────────────────────────────────────────

def make(sample_id: str, group: str, generator: str, builder, styles: list[str]) -> dict:
    now = base.current_time()
    state, history, parts = builder(now.date())
    if R.random() < 0.08 and group != "out_of_scope":       # lời chào đi kèm → không có task
        parts.insert(0, base.part("mở đầu bằng lời chào", [f"\"{base.pick(base.GREETINGS)}\""], None))
    tasks = [part["task"] for part in parts if part["task"]]
    template = f"v4:{generator}:" + "+".join(part["task"]["intent"] if part["task"] else "greet" for part in parts)
    return {"id": sample_id, "template_id": template, "group": group, "generator": generator, "style": base.pick(styles),
            "current_time": now.strftime("%Y-%m-%dT%H:%M:00+07:00"), "chat_history": history, "current_filters": state,
            "parts": [{"brief": part["brief"], "hints": part["hints"], "has_task": part["task"] is not None}
                      for part in parts],
            "expected_output": {"tasks": tasks}}


def plan(total: int, weights: dict[str, int]) -> list[str]:
    scale = total / sum(weights.values())
    names = [name for name, weight in weights.items() for _ in range(round(weight * scale))]
    R.shuffle(names)
    return names


def train_a(total: int) -> list[dict]:
    R.seed(TRAIN_SEED)
    names = plan(total, {name: weight for name, (_, _, weight) in FOCUS.items()})
    return [make(f"A{index:04d}", FOCUS[name][0], name, FOCUS[name][1], TRAIN_STYLES)
            for index, name in enumerate(names, 1)]


def val_s(total: int) -> list[dict]:
    """Nửa theo phân bố nhóm của 6_final (đo năng lực chung), nửa theo điểm yếu (đo phần mới)."""
    R.seed(VAL_SEED)
    half = total // 2
    general = plan(half, base.GROUP_WEIGHTS)
    focus = plan(total - half, {name: weight for name, (_, _, weight) in FOCUS.items()})
    rows = [make(f"VS{index:03d}", group, f"base:{group}", from_group(group), base.STYLES)
            for index, group in enumerate(general, 1)]
    rows += [make(f"VS{index:03d}", FOCUS[name][0], name, FOCUS[name][1], base.STYLES)
             for index, name in enumerate(focus, len(general) + 1)]
    return rows


def check(rows: list[dict]) -> list[str]:
    """Nhãn code phải qua label_rules (state + task) — kiểm trên query_context giả = các hint."""
    problems = []
    for row in rows:
        record = {"messages": [{"role": "system", "content": ""},
                               {"role": "user", "content": f"<current_filters>{json.dumps(row['current_filters'])}"
                                                           "</current_filters>"},
                               {"role": "assistant", "content": json.dumps(fake_tasks(row), ensure_ascii=False)}]}
        problems += [f"{row['id']}: {problem}" for problem in label_rules.rule_violations(record)]
    return problems


def fake_tasks(row: dict) -> dict:
    hints = [" ".join(part["hints"]) for part in row["parts"] if part["has_task"]]
    return {"tasks": [{**task, "query_context": hint} for task, hint in zip(row["expected_output"]["tasks"], hints)]}


def write(rows: list[dict], name: str, size: int) -> None:
    SCENARIO_DIR.mkdir(parents=True, exist_ok=True)
    with (SCENARIO_DIR / f"{name}.jsonl").open("w", encoding="utf-8") as file:
        for row in rows:
            file.write(json.dumps(row, ensure_ascii=False) + "\n")
    GEMINI_IN.mkdir(parents=True, exist_ok=True)
    (GEMINI_IN.parent / "out").mkdir(exist_ok=True)
    compact = importlib.import_module("scripts.extract_model.02_generate_gemini_batches").compact      # import tại chỗ: module cũ đọc paths khi nạp
    for start in range(0, len(rows), size):
        lines = [json.dumps(compact(row), ensure_ascii=False) for row in rows[start:start + size]]
        (GEMINI_IN / f"{name}_{start // size + 1:03d}.txt").write_text(
            f"Viết tin nhắn cho {len(lines)} kịch bản sau, mỗi kịch bản 1 dòng JSON, đúng thứ tự:\n" + "\n".join(lines),
            encoding="utf-8")


def read_rows(name: str) -> list[dict]:
    with (SCENARIO_DIR / f"{name}.jsonl").open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def print_c0_quota(rows: list[dict]) -> None:
    """3 điểm yếu C0 người dùng đặt hạn mức (01/12/2026) + "ra Bắc / vào Nam" không nêu thành phố."""
    tasks = [(row, task) for row in rows for task in row["expected_output"]["tasks"]]
    compare = sum(1 for _, task in tasks if task["intent"] == "analyze_flights"
                  and task.get("entities", {}).get("compare_airlines") and task.get("entities", {}).get("analysis_criteria"))
    short_reset = sum(1 for row, task in tasks if row["group"] == "multi_turn_reset" and task["intent"] == "filter_sort_flights"
                      and set(task.get("entities", {})) & {"preferred_airlines", "excluded_airlines"}
                      | set(task.get("entities", {}).get("reset_params") or []) & set(label_rules.AIRLINE_FIELDS))
    zero_fare = sum(1 for _, task in tasks if task["intent"] == "promo_search"
                    and task.get("entities", {}).get("topic_keyword") == "vé 0 đồng")
    vague_direction = sum(1 for row in rows if row["generator"] == "direction_vague")
    print(f"hạn mức C0 (train A): so sánh hãng theo tiêu chí {compare} (≥ 15) · câu ngắn đổi / bỏ hãng {short_reset} (≥ 15) "
          f"· vé 0 đồng {zero_fare} (≥ 10) · ra Bắc / vào Nam không thành phố {vague_direction} (~8)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Kịch bản v4 (train A + val kịch bản) + lô Gemini web")
    parser.add_argument("--train", type=int, default=250)
    parser.add_argument("--val", type=int, default=165)
    parser.add_argument("--size", type=int, default=50)
    parser.add_argument("--only", choices=("train", "val"), help="chỉ sinh lại 1 phần (phần kia giữ nguyên file)")
    args = parser.parse_args()
    patch_base_module()
    rows_a, rows_v = train_a(args.train), val_s(args.val)
    if args.only == "train":         # val_s đã gửi / chốt: không ghi lại (R của val độc lập seed 4002)
        rows_v = read_rows("val_s")
    elif args.only == "val":
        rows_a = read_rows("train_a")
    problems = check(rows_a + rows_v)
    if problems:
        print("Nhãn code vi phạm rules_v4 (sửa bộ sinh trước khi gửi Gem):", *problems[:20], sep="\n  ")
    if args.only != "val":
        write(rows_a, "train_a", args.size)
    if args.only != "train":
        write(rows_v, "val_s", args.size)
    print_c0_quota(rows_a)
    for name, rows in (("train A", rows_a), ("val kịch bản", rows_v)):
        print(f"{name}: {len(rows)} kịch bản · nhóm {dict(Counter(row['group'] for row in rows))}")
        print(f"   bộ sinh {dict(Counter(row['generator'] for row in rows))}")
        print(f"   văn phong {dict(Counter(row['style'] for row in rows))}")
    policies = Counter(task["entities"]["topic_keyword"] for row in rows_a + rows_v for task in row["expected_output"]["tasks"]
                       if task["intent"] == "policy_question")
    groups = Counter(next(group for group, keys in POLICY_GROUPS.items() if keyword in keys)
                     for keyword in policies.elements())
    print(f"câu chính sách {sum(groups.values())}: {dict(groups)}")
    print(f"→ {SCENARIO_DIR} · lô Gem: {GEMINI_IN}")


if __name__ == "__main__":
    main()
