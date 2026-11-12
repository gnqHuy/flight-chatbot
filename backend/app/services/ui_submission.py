"""
Giá trị khách gửi từ giao diện → cập nhật search_filters, KHÔNG qua LLM (hàm thuần, dùng ở chat_service):

  form_update(action, values, current)   form REQUIRE_LOCATION / REQUIRE_AGE_CONFIRMATION (POST …/ui-submit)
  active_filters_update(active)          bộ lọc panel vé gửi kèm mỗi tin nhắn (ui_context.active_filters)
"""
from dataclasses import dataclass

from app.core.enums import ComponentType
from app.services import airports
from app.utils.helpers import CLEAR, replace_value

INFANT_MAX_AGE = 1          # < 2 tuổi: em bé (infant) — ngồi lòng người lớn
CHILD_MAX_AGE = 11          # 2–11 tuổi: trẻ em (child); ≥ 12: tính như người lớn
MAX_AGE = 17
MAX_PASSENGERS = 9          # = validators.validate_flight_params (giới hạn đặt vé của hãng / Duffel)
MAX_CHILDREN_IN_FORM = 8
# bộ lọc hiển thị panel vé (lọc / sắp xếp client-side) — key vắng trong active_filters nghĩa là khách đã bỏ lọc
PANEL_FILTER_KEYS = ("max_price", "start_hour", "end_hour", "non_stop",
                     "preferred_airlines", "excluded_airlines", "sort_preference")
LIST_KEYS = ("preferred_airlines", "excluded_airlines")


class InvalidSubmission(ValueError):
    """Giá trị form sai (IATA lạ, tuổi ngoài khoảng, quá số khách…) → API trả 422."""


@dataclass
class FormResult:
    filters_update: dict     # ghi vào search_filters
    message: str             # câu ghi làm user_message của lượt (log, lịch sử ngữ cảnh cho LLM)


def form_update(action: dict, values: dict, current_filters: dict) -> FormResult:
    action_type = action.get("type")
    if action_type == ComponentType.REQUIRE_LOCATION.value:
        return _location(action.get("payload") or {}, values)
    if action_type == ComponentType.REQUIRE_AGE_CONFIRMATION.value:
        return _ages(values, current_filters)
    raise InvalidSubmission(f"action loại {action_type} không gửi được")


def active_filters_update(active: dict) -> dict:
    """Panel là nguồn đúng: key có → giá trị đó (danh sách hãng GHI ĐÈ, không cộng dồn); key vắng / rỗng → CLEAR.
    Không đụng trường cốt lõi (điểm đi / đến, ngày, số khách, hạng ghế)."""
    update = {}
    for key in PANEL_FILTER_KEYS:
        value = active.get(key)
        if value is None or value == [] or value is False:
            update[key] = CLEAR
        elif key in LIST_KEYS:
            update[key] = replace_value([str(code).upper() for code in value])
        else:
            update[key] = value
    return update


def ages_to_passengers(ages: list[int], current_adults: int) -> dict:
    infants = sum(1 for age in ages if age <= INFANT_MAX_AGE)
    children = sum(1 for age in ages if INFANT_MAX_AGE < age <= CHILD_MAX_AGE)
    adults = current_adults + sum(1 for age in ages if age > CHILD_MAX_AGE)
    if infants > adults:
        raise InvalidSubmission(f"{infants} em bé dưới 2 tuổi nhưng chỉ có {adults} người lớn — mỗi em bé cần 1 người lớn")
    if adults + children + infants > MAX_PASSENGERS:
        raise InvalidSubmission(f"Tối đa {MAX_PASSENGERS} khách mỗi lần tìm vé")
    return {"adults": adults, "children": children, "infants": infants}


# ── phụ ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _location(payload: dict, values: dict) -> FormResult:
    target = payload.get("target_field")
    if target not in ("origin", "destination"):
        raise InvalidSubmission("form chọn sân bay thiếu target_field")
    iata = str(values.get("iata") or "").strip().upper()
    if not airports.is_known(iata):
        raise InvalidSubmission(f"Mã sân bay '{iata}' không có trong danh sách")
    field_label = "Điểm đi" if target == "origin" else "Điểm đến"
    return FormResult(filters_update={target: iata}, message=f"{field_label}: {airports.label(iata)}")


def _ages(values: dict, current_filters: dict) -> FormResult:
    ages = values.get("ages")
    if not isinstance(ages, list) or not ages or len(ages) > MAX_CHILDREN_IN_FORM:
        raise InvalidSubmission(f"Cần 1–{MAX_CHILDREN_IN_FORM} tuổi")
    if not all(isinstance(age, int) and not isinstance(age, bool) and 0 <= age <= MAX_AGE for age in ages):
        raise InvalidSubmission(f"Tuổi phải là số nguyên 0–{MAX_AGE}")
    passengers = ages_to_passengers(ages, int(current_filters.get("adults") or 1))
    ages_text = ", ".join(str(age) for age in ages)
    return FormResult(filters_update={**passengers, "need_age_confirmation": CLEAR},
                      message=f"Tuổi các bé: {ages_text}")
