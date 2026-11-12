"""
Trường khuyến mãi admin sửa tay (flight_promotions.manual_overrides) — hàm thuần, không đọc / ghi DB.

manual_overrides = {trường của flight_promotions: giá trị admin nhập}, ngày lưu dạng "yyyy-mm-dd".
Dùng ở:
  - steps/chunker: trộn override vào doc TRƯỚC khi dựng chunk (thẻ "Thông tin chương trình" + valid_until theo
    giá trị admin) và ghi đè lại dòng flight_promotions SAU khi điền từ kết quả LLM → chạy lại chunk / promo
    không làm mất chỗ admin sửa.
  - API admin (routes/admin/promotions.py): kiểm tra tên trường, ghi override lên dòng.
"""
from datetime import date

# trường flight_promotions admin được sửa → khoá tương ứng trong doc["promo"] (kết quả LLM format)
PROMO_DOC_KEYS = {
    "promo_name": "promo_name",
    "promo_code": "promo_code",
    "discount_text": "discount_text",
    "booking_start_date": "booking_start",
    "booking_end_date": "booking_end",
    "travel_start_date": "travel_start",
    "travel_end_date": "travel_end",
    "routes": "routes",
    "conditions": "conditions",
}
DOC_LEVEL_KEYS = {"scope": "scope"}           # nằm ở gốc doc, không trong doc["promo"]
EDITABLE_FIELDS = (*PROMO_DOC_KEYS, *DOC_LEVEL_KEYS)
DATE_FIELDS = ("booking_start_date", "booking_end_date", "travel_start_date", "travel_end_date")


def with_overrides(doc: dict | None, overrides: dict | None) -> dict | None:
    """Bản sao doc đã thay các trường admin sửa (doc gốc trong crawler_staging.formatted giữ nguyên)."""
    if not doc or not overrides:
        return doc
    merged = dict(doc)
    promo = dict(doc.get("promo") or {})
    for field, value in overrides.items():
        if field in DOC_LEVEL_KEYS:
            merged[DOC_LEVEL_KEYS[field]] = value
        elif field in PROMO_DOC_KEYS:
            promo[PROMO_DOC_KEYS[field]] = _route_doc_format(value) if field == "routes" else value
    merged["promo"] = promo
    return merged


def apply_to_row(row, overrides: dict | None) -> None:
    """Ghi đè các trường admin sửa lên dòng FlightPromotion (sau khi chunker điền từ kết quả LLM)."""
    for field, value in (overrides or {}).items():
        if field in EDITABLE_FIELDS:
            setattr(row, field, to_column_value(field, value))


def to_column_value(field: str, value):
    """Giá trị lưu trong JSON → giá trị cột (ngày "yyyy-mm-dd" → date)."""
    if field in DATE_FIELDS and isinstance(value, str):
        return date.fromisoformat(value[:10])
    if field == "routes":
        return list(value or [])
    return value


def to_json_value(value):
    """Giá trị admin gửi lên → lưu được trong JSONB (date → "yyyy-mm-dd")."""
    return value.isoformat() if isinstance(value, date) else value


def _route_doc_format(routes) -> list[dict]:
    """Cột routes [{"from","to"}] → định dạng của LLM trong doc ["from_code","to_code"]."""
    return [{"from_code": route.get("from"), "to_code": route.get("to")} for route in routes or []]
