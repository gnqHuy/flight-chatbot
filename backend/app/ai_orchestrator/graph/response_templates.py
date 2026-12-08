"""
app/ai_orchestrator/graph/response_templates.py — CODE quyết định chế độ trả lời của lượt + soạn câu mẫu (final-v1).

final_response_node gọi plan_response(state):
  - TEMPLATE: lượt CHỈ có phần "thao tác giao diện" (tìm vé found / not found / 0 chuyến khớp lọc, áp bộ lọc, form
    đang chờ, hãng không hỗ trợ, lỗi hệ thống, chưa tìm vé / phiên hết hạn khi so sánh) → câu ghép bằng code,
    KHÔNG gọi LLM (nhanh hơn 2–4 s, không thể bịa số).
  - LLM: có ít nhất 1 phần cần LLM (chính sách, khuyến mãi, so sánh chuyến, ngoài phạm vi, chào hỏi, phần lạ) →
    các phần thao tác giao diện vẫn soạn sẵn bằng code (`lead`) + bảng so sánh chuyến (utils/comparison_table) →
    CODE đặt nguyên văn ở đầu câu trả lời, LLM chỉ viết phần tiếp theo. (Spec gốc: LLM chép nguyên; đo ở evaluate_final_response
    11/2026: LLM chỉ chép đúng câu soạn sẵn 2/3 lượt, bảng so sánh 3/6 — tự cắt hàng / vẽ bảng khác.)
  - Lời mời điền form (`forms`) do code thêm vào CUỐI câu trả lời ở cả 2 chế độ ("form đang chờ luôn đứng cuối").

Đọc state: node_results (phân loại theo thẻ / đúng chuỗi node sinh), ui_actions, search_filters, last_search
(turn_facts.search_view — số chuyến, chuyến rẻ nhất), error_msg. Không đọc DB / Redis, không gọi LLM.
Đặc tả: final_response_spec.md mục 1–2. Giá luôn là giá/người, dạng "2.562.815đ".
"""
from dataclasses import dataclass, field

from app.ai_orchestrator.graph import turn_facts
from app.ai_orchestrator.graph.nodes import analyze_flights_node, search_flight_node
from app.ai_orchestrator.rag import retrieval
from app.core.constants import AIRLINE_NAMES, ContextTag
from app.core.enums import ComponentType
from app.services import airports
from app.utils import validators
from app.utils.comparison_table import table_blocks
from app.utils.flight_view import EXTREME_KEYS, FlightBrief, format_money, price_per_person
from app.utils.promo_injector import PROMO_HINT_TAG

MODE_TEMPLATE = "template"
MODE_LLM = "llm"
PROMO_PANEL = "flight_panel"
# lượt chào hỏi / không có gì từ node → LLM đáp lại (dữ liệu duy nhất đưa vào <du_lieu>)
GREETING_HINT = ("[HỆ THỐNG]: Khách đang chào hỏi hoặc hỏi ngoài lề. Giao tiếp lịch sự, tự nhiên và hướng họ "
                 "về dịch vụ vé máy bay nếu phù hợp.")
POLITE_PREFIX = "Dạ, "
TABLE_ROW_PREFIX = "|"

# ── câu mẫu (spec mục 2) ──
ERROR_SENTENCE = ("Dạ, hệ thống đang gặp trục trặc nên chưa xử lý được yêu cầu này. "
                  "Bạn thử lại sau ít phút giúp mình nhé.")
UNSUPPORTED_AIRLINE_SENTENCE = "Dạ, hiện mình chỉ hỗ trợ Vietnam Airlines và Vietjet."
TOO_MANY_PASSENGERS_SENTENCE = ("Dạ, mỗi lượt mình chỉ tìm được tối đa 9 khách. Đoàn đông hơn bạn liên hệ trực tiếp "
                                "hãng bay giúp mình nhé.")
INFANTS_OVER_ADULTS_SENTENCE = ("Dạ, số em bé không được nhiều hơn số người lớn (mỗi người lớn đi kèm 1 em bé). "
                                "Bạn kiểm tra lại số khách giúp mình nhé.")
NO_SEARCH_SENTENCE = "Dạ, bạn tìm vé trước rồi mình so sánh các chuyến giúp nhé."
EXPIRED_SENTENCE = "Dạ, danh sách vé trước đã hết hạn. Bạn tìm lại vé giúp mình rồi mình so sánh nhé."
GENERIC_FOUND_SENTENCE = "Dạ, mình đã tìm được các chuyến bay. Bạn xem danh sách chi tiết trên màn hình nhé."
GENERIC_FILTER_SENTENCE = "Dạ, mình đã cập nhật bộ lọc. Bạn xem kết quả trên màn hình nhé."
ANALYSIS_INTRO = "Dạ, mình so sánh các chuyến như sau:"
AGE_FORM_SENTENCE = ("Bạn cho mình biết tuổi từng bé để tính đúng giá vé nhé "
                     "(dưới 2 tuổi là em bé, 2–11 tuổi là trẻ em).")
SELECT_FORM_SENTENCE = "Bạn tick chọn các chuyến muốn so sánh trên danh sách giúp mình nhé."
# điểm đi = điểm đến (validators.SAME_PLACE_PREFIX): validator đã xoá điểm đến → form chọn lại điểm đến đi kèm;
# điểm đi có thể chính là chỗ sai (model hiểu nhầm chặng) → nhắc khách gõ lại cả chặng
SAME_PLACE_SENTENCE = ("Dạ, điểm đi và điểm đến đang cùng là {place} nên mình chưa tìm vé được. Nếu điểm đi chưa "
                       "đúng, bạn nhắn lại cả chặng (ví dụ \"Hà Nội đi TP.HCM\") giúp mình nhé.")

# ── loại phần trong node_results ──
KIND_LLM = "llm"
KIND_IGNORE = "ignore"                  # thông tin phụ, câu khác đã nói (đổi bộ lọc, thẻ chọn chuyến → form)
KIND_SEARCH_FOUND = "search_found"
KIND_SEARCH_NOT_FOUND = "search_not_found"
KIND_FILTER = "filter"
KIND_ERROR = "error"
KIND_PROMO_PANEL = "promo_panel"
KIND_FORM_COVERED = "form_covered"      # lỗi thiếu / sai thông tin mà form trên giao diện sẽ hỏi lại
KIND_FIXED = "fixed"                    # câu cố định (FIXED_SENTENCES)

LLM_TAGS = (ContextTag.POLICY_INFO, ContextTag.PROMO_INFO, ContextTag.FLIGHT_ANALYSIS, ContextTag.OUT_OF_SCOPE,
            ContextTag.ASKED_FLIGHT)
FORM_COVERED_ERRORS = (validators.NEED_CHILD_AGE, validators.MISSING_RETURN_DATE, validators.DEPARTURE_IN_PAST,
                       validators.RETURN_IN_PAST, validators.RETURN_BEFORE_DEPARTURE, validators.BAD_DATE_FORMAT)
FIXED_SENTENCES = {
    search_flight_node.SEARCH_ERROR_NOTE: ERROR_SENTENCE,
    retrieval.POLICY_ERROR: ERROR_SENTENCE,
    retrieval.PROMO_ERROR: ERROR_SENTENCE,
    analyze_flights_node.NO_SEARCH_NOTE: NO_SEARCH_SENTENCE,
    analyze_flights_node.EXPIRED_NOTE: EXPIRED_SENTENCE,
    validators.TOO_MANY_PASSENGERS: TOO_MANY_PASSENGERS_SENTENCE,
    validators.INFANTS_OVER_ADULTS: INFANTS_OVER_ADULTS_SENTENCE,
}
FORM_TYPES = (ComponentType.REQUIRE_LOCATION.value, ComponentType.REQUIRE_DATE.value,
              ComponentType.REQUIRE_AGE_CONFIRMATION.value, ComponentType.REQUIRE_FLIGHT_SELECTION.value)


@dataclass
class ResponsePlan:
    """Kế hoạch câu trả lời: dùng câu mẫu hay gọi LLM, và các phần đặt trước / sau."""
    mode: str                                             # MODE_TEMPLATE | MODE_LLM
    lead: list[str] = field(default_factory=list)         # câu soạn sẵn (đầu câu trả lời), theo thứ tự task
    forms: list[str] = field(default_factory=list)        # lời mời điền form — luôn cuối câu trả lời
    llm_parts: list[str] = field(default_factory=list)    # node_results đưa LLM (<du_lieu>)

    @property
    def prewritten(self) -> str:
        """Phần câu soạn sẵn đặt ở đầu câu trả lời."""
        return join_paragraphs(self.lead)

    def template_text(self) -> str:
        """Câu trả lời hoàn chỉnh khi không cần gọi LLM."""
        return join_paragraphs(self.lead + self.forms)


def plan_response(state: dict) -> ResponsePlan:
    """Phân loại lượt (spec mục 1) và soạn câu cho các phần thao tác giao diện (mục 2)."""
    parts = [part for part in state.get("node_results") or [] if part]
    ui_actions = state.get("ui_actions") or []
    forms = form_sentences(ui_actions, state.get("search_filters") or {})
    plan = ResponsePlan(MODE_TEMPLATE, forms=forms)
    if state.get("error_msg"):                            # extract lỗi / lỗi node → không xử lý được yêu cầu
        plan.lead.append(ERROR_SENTENCE)
    kinds = [(classify_part(part), part) for part in parts]
    searched = any(kind == KIND_SEARCH_FOUND for kind, _ in kinds)
    for kind, part in kinds:
        _add_part(plan, state, kind, part, searched, has_forms=bool(forms))
    if not parts and not ui_actions and not state.get("error_msg"):
        plan.llm_parts.append(GREETING_HINT)
    if plan.llm_parts or not (plan.lead or plan.forms):   # không có gì để nói bằng mẫu → để LLM viết
        plan.mode = MODE_LLM
    if not plan.llm_parts and plan.mode == MODE_LLM:
        plan.llm_parts = parts or [GREETING_HINT]
    return plan


def classify_part(part: str) -> str:
    """Loại 1 phần node_results theo thẻ / đúng chuỗi node sinh. Không nhận ra → KIND_LLM (an toàn: LLM đọc được)."""
    if part.startswith(LLM_TAGS):
        return KIND_LLM
    # "chưa có dữ liệu chính sách / khuyến mãi" dùng chung thẻ SYS_NOT_FOUND với tìm vé → LLM nói theo câu hỏi
    if part == retrieval.POLICY_NOT_FOUND or part.startswith(retrieval.PROMO_NOT_FOUND_PREFIX):
        return KIND_LLM
    if part in FIXED_SENTENCES:
        return KIND_FIXED
    if part.startswith(ContextTag.FLIGHT_FOUND):
        return KIND_SEARCH_FOUND
    if part == search_flight_node.NOT_FOUND_NOTE:
        return KIND_SEARCH_NOT_FOUND
    if part.startswith(ContextTag.SYS_ERROR):
        return KIND_ERROR
    if part.startswith(ContextTag.FILTER_APPLIED):
        return KIND_FILTER
    if part.startswith((ContextTag.USER_UPDATE, ContextTag.NEED_FLIGHT_SELECTION)):
        return KIND_IGNORE
    if part.startswith(PROMO_HINT_TAG):
        return KIND_PROMO_PANEL
    if part.startswith((validators.UNSUPPORTED_AIRLINE_PREFIX, validators.SAME_PLACE_PREFIX)):
        return KIND_FIXED
    if part.startswith(validators.MISSING_INFO_PREFIX) or part in FORM_COVERED_ERRORS:
        return KIND_FORM_COVERED
    return KIND_LLM


def _add_part(plan: ResponsePlan, state: dict, kind: str, part: str, searched: bool, has_forms: bool) -> None:
    """Xếp một kết quả node vào phần câu mẫu, form hoặc phần đưa cho LLM."""
    if kind == KIND_LLM:
        plan.llm_parts.append(part)
        if part.startswith(ContextTag.FLIGHT_ANALYSIS):      # bảng code dựng → đặt nguyên văn, LLM chỉ nhận xét
            _add_tables(plan, part)
    elif kind == KIND_FORM_COVERED and not has_forms:      # lỗi cần hỏi lại nhưng không có form → LLM hỏi bằng lời
        plan.llm_parts.append(part)
    elif kind == KIND_FIXED:
        _add_unique(plan.lead, _fixed_sentence(part))
    elif kind == KIND_ERROR:
        _add_unique(plan.lead, ERROR_SENTENCE)
    elif kind == KIND_SEARCH_FOUND:
        _add_unique(plan.lead, search_sentence(state))
    elif kind == KIND_SEARCH_NOT_FOUND:
        _add_unique(plan.lead, not_found_sentence(state.get("search_filters") or {}))
    elif kind == KIND_FILTER and not searched:            # cùng lượt có tìm vé → câu tìm vé đã nói theo bộ lọc
        _add_unique(plan.lead, filter_sentence(state))
    elif kind == KIND_PROMO_PANEL:
        _append_promo_note(plan, state.get("ui_actions") or [])


def _add_tables(plan: ResponsePlan, part: str) -> None:
    """Đặt các bảng so sánh do code dựng vào đầu câu trả lời."""
    tables = table_blocks(part)
    if tables:
        _add_unique(plan.lead, ANALYSIS_INTRO)
        for table in tables:
            _add_unique(plan.lead, table)


def _fixed_sentence(part: str) -> str:
    """Câu mẫu cho một thẻ lỗi / thông báo cố định."""
    if part.startswith(validators.UNSUPPORTED_AIRLINE_PREFIX):
        return UNSUPPORTED_AIRLINE_SENTENCE
    if part.startswith(validators.SAME_PLACE_PREFIX):
        iata = part[len(validators.SAME_PLACE_PREFIX):].rstrip(".")
        return SAME_PLACE_SENTENCE.format(place=_place(iata))
    return FIXED_SENTENCES[part]


# ── câu tìm vé / lọc vé ───────────────────────────────────────────────────────────────────────────────────────

def search_sentence(state: dict) -> str:
    """Câu báo kết quả tìm vé: số chuyến khớp và chuyến rẻ nhất."""
    filters = state.get("search_filters") or {}
    view = turn_facts.search_view(state)
    if view.status != turn_facts.SEARCH_FOUND:            # hội thoại cũ chưa có last_search
        return GENERIC_FOUND_SENTENCE
    if not view.matching:
        return zero_match_sentence(view, filters)
    match_note = " khớp bộ lọc của bạn" if filter_parts(filters) else ""
    cheapest = cheapest_of(view)
    return (f"Dạ, mình tìm được {len(view.matching)} chuyến {route_text(filters)} ngày {dates_text(filters)}"
            f"{match_note}. Rẻ nhất là **{_flight_number(cheapest)}** ({airline_name(cheapest)}) cất cánh "
            f"{_departure_hour(cheapest)}, **{per_person_price(cheapest, view.passengers)}/người**. "
            "Bạn xem danh sách chi tiết trên màn hình nhé.")


def zero_match_sentence(view: turn_facts.SearchView, filters: dict) -> str:
    """Câu báo có chuyến nhưng không chuyến nào khớp bộ lọc."""
    return (f"Dạ, có {view.total} chuyến {route_text(filters)} ngày {dates_text(filters)} nhưng chưa chuyến nào khớp "
            f"bộ lọc hiện tại ({filters_text(filters)}). Bạn thử nới bộ lọc giúp mình nhé.")


def not_found_sentence(filters: dict) -> str:
    """Câu báo không có chuyến cho hành trình."""
    return (f"Dạ, hiện chưa có chuyến {route_text(filters)} ngày {dates_text(filters)}. "
            "Bạn thử ngày khác hoặc sân bay lân cận nhé.")


def filter_sentence(state: dict) -> str:
    """Câu báo kết quả sau khi lọc / sắp xếp vé."""
    filters = state.get("search_filters") or {}
    view = turn_facts.search_view(state)
    if view.status != turn_facts.SEARCH_FOUND:
        return GENERIC_FILTER_SENTENCE
    if not view.matching:
        return zero_match_sentence(view, filters)
    cheapest = cheapest_of(view)
    price = f"**{per_person_price(cheapest, view.passengers)}/người** ({_flight_number(cheapest)})"
    if not filters_text(filters):
        return f"Dạ, mình đã bỏ hết bộ lọc. Hiện có {view.total} chuyến, rẻ nhất {price}."
    return (f"Dạ, mình đã cập nhật bộ lọc ({filters_text(filters)}). Hiện còn {len(view.matching)} chuyến, "
            f"rẻ nhất {price}.")


def _append_promo_note(plan: ResponsePlan, ui_actions: list[dict]) -> None:
    """'Chặng này đang có k ưu đãi…' — thêm vào cùng đoạn với câu tìm vé (spec: "thêm 1 câu")."""
    count = _panel_promo_count(ui_actions)
    if not count:
        return
    note = f"Chặng này đang có {count} ưu đãi, mình đã gắn ở đầu danh sách vé."
    if plan.lead:
        plan.lead[-1] = f"{plan.lead[-1]} {note}"
    else:
        plan.lead.append(f"{POLITE_PREFIX}{note[0].lower()}{note[1:]}")


def _panel_promo_count(ui_actions: list[dict]) -> int:
    """Số ưu đãi trong dải đầu panel vé (SHOW_PROMO_CARD placement="flight_panel")."""
    count = 0
    for action in ui_actions:
        payload = action.get("payload") or {}
        if action.get("type") == ComponentType.SHOW_PROMO_CARD.value and payload.get("placement") == PROMO_PANEL:
            count += len(payload.get("promos") or [])
    return count


# ── form đang chờ ─────────────────────────────────────────────────────────────────────────────────────────────

def form_sentences(ui_actions: list[dict], filters: dict) -> list[str]:
    """Lời mời điền các form đang hiển thị, không lặp."""
    sentences: list[str] = []
    for action in ui_actions:
        sentence = _form_sentence(action, filters)
        if sentence:
            _add_unique(sentences, sentence)
    return sentences


def _form_sentence(action: dict, filters: dict) -> str | None:
    """Lời mời điền một form."""
    action_type = action.get("type")
    payload = action.get("payload") or {}
    if action_type == ComponentType.REQUIRE_DATE.value:
        return f"Bạn chọn ngày {_date_target(payload.get('field'), filters)} trên lịch giúp mình nhé."
    if action_type == ComponentType.REQUIRE_LOCATION.value:
        return f"Bạn chọn {_location_target(payload.get('target_field'), filters)} giúp mình nhé."
    if action_type == ComponentType.REQUIRE_AGE_CONFIRMATION.value:
        return AGE_FORM_SENTENCE
    if action_type == ComponentType.REQUIRE_FLIGHT_SELECTION.value:
        return SELECT_FORM_SENTENCE
    return None


def _date_target(field_name: str | None, filters: dict) -> str:
    """Chọn ngày đi, ngày về hay cả hai."""
    if field_name == "return_date":
        return "về"
    if filters.get("round_trip") and not filters.get("return_date"):
        return "đi và về"
    return "đi"


def _location_target(target_field: str | None, filters: dict) -> str:
    """Chọn điểm đi, điểm đến hay cả hai."""
    if target_field == "destination":
        return "điểm đến"
    if not filters.get("destination"):
        return "điểm đi và điểm đến"
    return "điểm đi"


# ── định dạng ─────────────────────────────────────────────────────────────────────────────────────────────────

def join_paragraphs(sentences: list[str]) -> str:
    """Mỗi phần 1 đoạn; chỉ đoạn đầu giữ "Dạ," (đọc liền không lặp), đoạn sau viết hoa chữ đầu. Bảng giữ nguyên."""
    paragraphs: list[str] = []
    for sentence in sentences:
        if sentence.startswith(TABLE_ROW_PREFIX):
            paragraphs.append(sentence)
            continue
        if paragraphs and sentence.startswith(POLITE_PREFIX):
            rest = sentence[len(POLITE_PREFIX):]
            sentence = rest[:1].upper() + rest[1:]
        elif not paragraphs and not sentence.startswith(POLITE_PREFIX):
            sentence = f"{POLITE_PREFIX}{sentence[:1].lower()}{sentence[1:]}"
        paragraphs.append(sentence)
    return "\n\n".join(paragraphs)


def route_text(filters: dict) -> str:
    """Hành trình dạng "điểm đi → điểm đến"."""
    return f"{_place(filters.get('origin'))} → {_place(filters.get('destination'))}"


def dates_text(filters: dict) -> str:
    """Ngày đi (và ngày về nếu khứ hồi) dạng chữ."""
    text = turn_facts.format_day(filters.get("departure_date")) or "chưa chọn"
    if filters.get("round_trip") and filters.get("return_date"):
        text += f", về {turn_facts.format_day(filters.get('return_date'))}"
    return text


def filter_parts(filters: dict) -> list[str]:
    """Bộ lọc hiển thị (không gồm sắp xếp), dạng ngắn: 'chỉ Vietnam Airlines', 'giá/người ≤ 3.000.000đ'…"""
    parts = []
    if filters.get("preferred_airlines"):
        parts.append("chỉ " + " và ".join(_airline_label(code) for code in filters["preferred_airlines"]))
    if filters.get("excluded_airlines"):
        parts.append("bỏ " + " và ".join(_airline_label(code) for code in filters["excluded_airlines"]))
    if filters.get("max_price") is not None:
        parts.append(f"giá/người ≤ {money(filters['max_price'])}")
    if filters.get("non_stop"):
        parts.append("bay thẳng")
    hours = _hours_text(filters.get("start_hour"), filters.get("end_hour"))
    if hours:
        parts.append(hours)
    return parts


def filters_text(filters: dict) -> str:
    """Bộ lọc + sắp xếp, dạng ngắn, cách nhau dấu phẩy ("" = không lọc, không sắp xếp)."""
    parts = filter_parts(filters)
    sort = getattr(filters.get("sort_preference"), "value", filters.get("sort_preference"))
    if sort:
        parts.append(f"sắp xếp {turn_facts.SORT_TEXT.get(sort, sort)}")
    return ", ".join(parts)


def money(amount: float) -> str:
    """Số tiền định dạng VND."""
    return f"{format_money(amount)}đ"


def per_person_price(brief: FlightBrief, passengers: int) -> str:
    """Giá mỗi người của vé."""
    return money(price_per_person(brief.price, passengers))


def cheapest_of(view: turn_facts.SearchView) -> FlightBrief:
    """Chuyến rẻ nhất trong các chuyến khớp bộ lọc."""
    return min(view.matching, key=EXTREME_KEYS["price"])


def airline_name(brief: FlightBrief) -> str:
    """Tên hãng của vé."""
    return " / ".join(_airline_label(code) for code in brief.airlines) or "?"


def _airline_label(code: str) -> str:
    """Tên đầy đủ của hãng theo mã."""
    return AIRLINE_NAMES.get(str(code).upper(), str(code).upper())


def _flight_number(brief: FlightBrief) -> str:
    """Số hiệu chiều đi."""
    return brief.legs[0].flight_number if brief.legs else "?"


def _departure_hour(brief: FlightBrief) -> str:
    """Giờ cất cánh chiều đi dạng HH:MM."""
    at = brief.legs[0].departure_at if brief.legs else ""
    return at[11:16] if len(at) >= 16 else "?"           # "2027-01-10T17:35:00" → "17:35"


def _hours_text(start_hour: int | None, end_hour: int | None) -> str | None:
    """Khoảng giờ cất cánh của bộ lọc dạng chữ."""
    if start_hour is None and end_hour is None:
        return None
    if end_hour is None:
        return f"cất cánh từ {start_hour}h"
    if start_hour is None:
        return f"cất cánh đến {end_hour}h"
    return f"cất cánh {start_hour}h–{end_hour}h"


def _place(iata: str | None) -> str:
    """Tên sân bay theo mã IATA."""
    return airports.label(iata) if iata else "?"


def _add_unique(items: list[str], item: str) -> None:
    """Thêm phần tử nếu chưa có trong danh sách."""
    if item and item not in items:
        items.append(item)
