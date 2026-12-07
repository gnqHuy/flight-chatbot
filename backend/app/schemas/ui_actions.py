"""
Contract của action giao diện (Generative UI) gửi cho frontend trong ChatResponse.ui_actions và lưu ở
messages.ui_actions.

Khung chung: {id, type, payload, submitted, values}. Payload là model riêng cho từng type (discriminated union
theo "type"). Action cũ (flight_list, apply_filters, require_flight_selection, error) giữ payload dạng dict như
trước → tin nhắn cũ vẫn đọc được. Kiểu TypeScript tương ứng: frontend/src/types/ChatMessage.ts.

Nguyên tắc: action do LUẬT trong node sinh ra (search_flights, policy_retrieval, promo_retrieval), LLM chỉ viết
câu trả lời. Dùng các hàm new_* bên dưới để tạo (luôn có id + payload đã kiểm tra).
"""
import uuid
from typing import Annotated, Any, Literal, Optional, Union

from pydantic import BaseModel, Field, TypeAdapter

from app.core.enums import ComponentType

MAX_SOURCES = 3


# ── payload ───────────────────────────────────────────────────────────────────────────────────────────────────

class LocationSuggestion(BaseModel):
    """Một sân bay gợi ý trong form chọn điểm đi / đến."""
    iata: str
    city: str
    airport: str
    # để ô tìm kiếm khớp không dấu / tên gọi khác: "ha noi", "hn", "sai gon", "hcm", "tan son nhat"…
    aliases: list[str] = Field(default_factory=list)


class RequireLocationPayload(BaseModel):
    """Dữ liệu form chọn điểm đi hoặc điểm đến."""
    target_field: Literal["origin", "destination"]
    suggestions: list[LocationSuggestion]


class RequireAgePayload(BaseModel):
    """Dữ liệu form xác nhận tuổi trẻ em."""
    count_hint: Optional[int] = Field(default=None, ge=1, le=8, description="số trẻ khách đã nói (nếu đoán được)")


class RequireDatePayload(BaseModel):
    """Dữ liệu form chọn ngày đi hoặc ngày về."""
    field: Literal["departure_date", "return_date"]
    min_date: str = Field(description="YYYY-MM-DD — ngày sớm nhất chọn được (ngày đi: hôm nay; ngày về: ngày đi)")


class PromoCardItem(BaseModel):
    """Một khuyến mãi hiển thị trên thẻ."""
    id: Optional[int] = None                 # flight_promotions.id (luôn có với dữ liệu thật)
    airline: str
    name: str
    code: Optional[str] = None
    discount_text: Optional[str] = None
    booking_end: Optional[str] = None          # yyyy-mm-dd
    travel_start: Optional[str] = None
    travel_end: Optional[str] = None
    routes: list[dict] = Field(default_factory=list)   # [{"from": "HAN", "to": "SGN"}]
    url: str


class ShowPromoCardPayload(BaseModel):
    """Dữ liệu thẻ khuyến mãi và vị trí hiển thị."""
    # message: thẻ trong tin nhắn (câu hỏi khuyến mãi); flight_panel: dải ưu đãi đầu panel danh sách vé
    placement: Literal["message", "flight_panel"]
    promos: list[PromoCardItem] = Field(min_length=1)


class SourceItem(BaseModel):
    """Một trang nguồn của câu trả lời."""
    title: str
    airline: Optional[str] = None
    url: str


class ShowSourcesPayload(BaseModel):
    """Danh sách trang nguồn hiển thị dưới câu trả lời."""
    sources: list[SourceItem] = Field(min_length=1, max_length=MAX_SOURCES)


# ── action ────────────────────────────────────────────────────────────────────────────────────────────────────

class _ActionBase(BaseModel):
    """Trường chung của mọi action: id, đã gửi chưa, giá trị khách đã gửi."""
    id: Optional[str] = None                   # action cũ (lưu trước đợt A-1) không có id
    submitted: bool = False
    values: Optional[dict[str, Any]] = None    # giá trị khách đã gửi (form) — dựng lại form đã khoá khi tải lịch sử


class RequireLocationAction(_ActionBase):
    """Action hiện form chọn điểm đi / đến."""
    type: Literal[ComponentType.REQUIRE_LOCATION]
    payload: RequireLocationPayload


class RequireAgeAction(_ActionBase):
    """Action hiện form xác nhận tuổi trẻ em."""
    type: Literal[ComponentType.REQUIRE_AGE_CONFIRMATION]
    payload: RequireAgePayload


class RequireDateAction(_ActionBase):
    """Action hiện form chọn ngày."""
    type: Literal[ComponentType.REQUIRE_DATE]
    payload: RequireDatePayload


class ShowPromoCardAction(_ActionBase):
    """Action hiện thẻ khuyến mãi."""
    type: Literal[ComponentType.SHOW_PROMO_CARD]
    payload: ShowPromoCardPayload


class ShowSourcesAction(_ActionBase):
    """Action hiện danh sách nguồn."""
    type: Literal[ComponentType.SHOW_SOURCES]
    payload: ShowSourcesPayload


class LegacyAction(_ActionBase):
    """flight_list / apply_filters / require_flight_selection / error / none — payload dict như trước."""
    type: Literal[ComponentType.NONE, ComponentType.ERROR, ComponentType.FLIGHT_LIST,
                  ComponentType.REQUIRE_FLIGHT_SELECTION, ComponentType.APPLY_FILTERS]
    payload: dict[str, Any] = Field(default_factory=dict)


UIAction = Annotated[Union[RequireLocationAction, RequireAgeAction, RequireDateAction, ShowPromoCardAction,
                           ShowSourcesAction, LegacyAction], Field(discriminator="type")]
UI_ACTION = TypeAdapter(UIAction)
# gửi được qua ui-submit
FORM_TYPES = (ComponentType.REQUIRE_LOCATION, ComponentType.REQUIRE_AGE_CONFIRMATION, ComponentType.REQUIRE_DATE)


def to_client(action: dict) -> UIAction:
    """dict lưu trong state / DB → model trả cho client (type lạ → "none" để client cũ bỏ qua)."""
    data = dict(action)
    if data.get("type") not in {item.value for item in ComponentType}:
        data = {**data, "type": ComponentType.NONE.value}
    return UI_ACTION.validate_python(data)


# ── tạo action (dùng trong node) ──────────────────────────────────────────────────────────────────────────────

def _new(type_: ComponentType, payload: BaseModel) -> dict:
    """Dựng action mới dạng dict với id ngẫu nhiên, chưa gửi."""
    return {"id": str(uuid.uuid4()), "type": type_.value, "payload": payload.model_dump(), "submitted": False}


def new_require_location(target_field: str, suggestions: list[LocationSuggestion]) -> dict:
    """Action form chọn điểm đi / đến kèm sân bay gợi ý."""
    return _new(ComponentType.REQUIRE_LOCATION, RequireLocationPayload(target_field=target_field,
                                                                       suggestions=suggestions))


def new_require_age(count_hint: int | None = None) -> dict:
    """Action form xác nhận tuổi trẻ em."""
    return _new(ComponentType.REQUIRE_AGE_CONFIRMATION, RequireAgePayload(count_hint=count_hint))


def new_require_date(field: str, min_date: str) -> dict:
    """Action form chọn ngày đi / ngày về."""
    return _new(ComponentType.REQUIRE_DATE, RequireDatePayload(field=field, min_date=min_date))


def new_promo_card(placement: str, promos: list[PromoCardItem]) -> dict:
    """Action thẻ khuyến mãi."""
    return _new(ComponentType.SHOW_PROMO_CARD, ShowPromoCardPayload(placement=placement, promos=promos))


def new_sources(sources: list[SourceItem]) -> dict:
    """Action danh sách nguồn, cắt còn tối đa MAX_SOURCES mục."""
    return _new(ComponentType.SHOW_SOURCES, ShowSourcesPayload(sources=sources[:MAX_SOURCES]))


def with_id(action: dict) -> dict:
    """Action cũ do node tạo bằng dict (flight_list, apply_filters…) → thêm id / submitted để client có khoá ổn định."""
    return {"id": str(uuid.uuid4()), "submitted": False, **action}
