"""
Giá trị khách gửi từ giao diện → cập nhật search_filters, KHÔNG qua LLM (hàm thuần, dùng ở chat_service):

  form_update(action, values, current)   form REQUIRE_LOCATION / REQUIRE_AGE_CONFIRMATION / REQUIRE_DATE (POST …/ui-submit)
  active_filters_update(active)          bộ lọc panel vé gửi kèm mỗi tin nhắn (ui_context.active_filters)
"""
import re
from dataclasses import dataclass
from datetime import date

from app.core.constants import now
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
DATE_FIELDS = ("departure_date", "return_date")
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")      # form lịch gửi đúng YYYY-MM-DD, không nhận dạng khác


class InvalidSubmission(ValueError):
    """Giá trị form sai (IATA lạ, tuổi ngoài khoảng, quá số khách…) → API trả 422."""


@dataclass
class FormResult:
    """Kết quả xử lý form: tham số ghi vào trạng thái tìm kiếm và câu ghi làm tin nhắn."""
    filters_update: dict     # ghi vào search_filters
    message: str             # câu ghi làm user_message của lượt (log, lịch sử ngữ cảnh cho LLM)


def form_update(action: dict, values: dict, current_filters: dict, today: date | None = None) -> FormResult:
    """Kiểm tra giá trị form khách gửi và đổi thành cập nhật trạng thái tìm kiếm."""
    action_type = action.get("type")
    if action_type == ComponentType.REQUIRE_LOCATION.value:
        return _location(action.get("payload") or {}, values)
    if action_type == ComponentType.REQUIRE_AGE_CONFIRMATION.value:
        return _ages(values, current_filters)
    if action_type == ComponentType.REQUIRE_DATE.value:
        return _date(action.get("payload") or {}, values, current_filters, today or now().date())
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
    """Đổi danh sách tuổi trẻ thành số người lớn / trẻ em / em bé; kiểm tra giới hạn."""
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
    """Form chọn sân bay → điểm đi hoặc điểm đến."""
    target = payload.get("target_field")
    if target not in ("origin", "destination"):
        raise InvalidSubmission("form chọn sân bay thiếu target_field")
    iata = str(values.get("iata") or "").strip().upper()
    if not airports.is_known(iata):
        raise InvalidSubmission(f"Mã sân bay '{iata}' không có trong danh sách")
    field_label = "Điểm đi" if target == "origin" else "Điểm đến"
    return FormResult(filters_update={target: iata}, message=f"{field_label}: {airports.label(iata)}")


def _ages(values: dict, current_filters: dict) -> FormResult:
    """Form xác nhận tuổi → số hành khách theo loại."""
    ages = values.get("ages")
    if not isinstance(ages, list) or not ages or len(ages) > MAX_CHILDREN_IN_FORM:
        raise InvalidSubmission(f"Cần 1–{MAX_CHILDREN_IN_FORM} tuổi")
    if not all(isinstance(age, int) and not isinstance(age, bool) and 0 <= age <= MAX_AGE for age in ages):
        raise InvalidSubmission(f"Tuổi phải là số nguyên 0–{MAX_AGE}")
    passengers = ages_to_passengers(ages, int(current_filters.get("adults") or 1))
    ages_text = ", ".join(str(age) for age in ages)
    return FormResult(filters_update={**passengers, "need_age_confirmation": CLEAR},
                      message=f"Tuổi các bé: {ages_text}")


def _date(payload: dict, values: dict, current_filters: dict, today: date) -> FormResult:
    """Form chọn ngày → ngày đi / ngày về, kiểm tra không ở quá khứ và ngày về sau ngày đi."""
    field = payload.get("field")
    if field not in DATE_FIELDS:
        raise InvalidSubmission("form chọn ngày thiếu field")
    if values.get("field") != field:
        raise InvalidSubmission(f"field '{values.get('field')}' không khớp form ({field})")
    chosen = _iso_date(values.get("date"))
    if chosen < today:
        raise InvalidSubmission("Ngày đã qua — chọn từ hôm nay trở đi")
    update = {field: chosen.isoformat()}
    if field == "return_date":
        departure = current_filters.get("departure_date")
        if departure and chosen.isoformat() < departure:
            raise InvalidSubmission("Ngày về phải từ ngày đi trở đi")
    else:
        # đổi ngày đi muộn hơn ngày về đang có → bỏ ngày về để lượt sau hỏi lại (như extract_intent)
        current_return = current_filters.get("return_date")
        if current_return and current_return < update[field]:
            update["return_date"] = CLEAR
    field_label = "Ngày đi" if field == "departure_date" else "Ngày về"
    return FormResult(filters_update=update, message=f"{field_label}: {chosen.strftime('%d/%m/%Y')}")


def _iso_date(raw) -> date:
    """Đọc ngày dạng YYYY-MM-DD, sai định dạng hoặc không tồn tại → lỗi."""
    if not isinstance(raw, str) or not ISO_DATE.match(raw):
        raise InvalidSubmission("Ngày phải dạng YYYY-MM-DD")
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise InvalidSubmission(f"Ngày '{raw}' không tồn tại") from None
