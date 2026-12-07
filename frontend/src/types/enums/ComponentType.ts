/** Loại thành phần giao diện kèm tin nhắn (khớp ComponentType của backend). */
export enum ComponentType {
  NONE = 'none',
  DATE_PICKER = 'date_picker',
  FLIGHT_LIST = 'flight_list',
  APPLY_FILTERS = 'apply_filters',
  REQUIRE_FLIGHT_SELECTION = 'require_flight_selection',
  CONFIRM_FORM = 'confirm_form',
  ERROR = 'ERROR',
  // Generative UI (đợt A-1) — khớp backend app/core/enums.py::ComponentType
  REQUIRE_LOCATION = 'require_location',
  REQUIRE_AGE_CONFIRMATION = 'require_age_confirmation',
  REQUIRE_DATE = 'require_date',
  SHOW_PROMO_CARD = 'show_promo_card',
  SHOW_SOURCES = 'show_sources',
}
