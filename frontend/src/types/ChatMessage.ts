/** Kiểu dữ liệu tin nhắn chat, action giao diện và bộ lọc vé. */
import { Role } from './enums/Role';
import { ComponentType } from './enums/ComponentType';

export interface FlightListPayload {
  search_id: string;
  /** đợt A-1: bộ lọc / sắp xếp đang có trong state lúc tìm → panel vé mở ra đã lọc đúng */
  filters?: FlightFilters;
  sort?: FlightSort | null;
  /** tổng số khách (người lớn + trẻ em + em bé) — max_price so với giá/người; thẻ vé hiện giá/người */
  passengers?: number;
}

/** Bộ lọc backend gửi trong action apply_filters (khớp FE_FILTER_KEYS của filter_sort_flights_node). */
export interface FlightFilters {
  /** VND, GIÁ/NGƯỜI (giá vé ÷ passengers) */
  max_price?: number;
  start_hour?: number;
  end_hour?: number;
  non_stop?: boolean;
  preferred_airlines?: string[];
  excluded_airlines?: string[];
  travel_class?: string;
}

/** Khớp backend app/core/enums.py::SortPreference */
export type FlightSort = 'price_asc' | 'price_desc' | 'departure_time' | 'arrival_time' | 'duration_asc';

export interface ApplyFiltersPayload {
  search_id: string;
  filters: FlightFilters;
  sort?: FlightSort | null;
  /** như FlightListPayload.passengers */
  passengers?: number;
}

export interface ErrorPayload {
  msg: string;
}

// ── Generative UI (đợt A-1) — khớp backend app/schemas/ui_actions.py ──────────────────────────────────────

export interface LocationSuggestion {
  iata: string;
  city: string;
  airport: string;
  /** tên không dấu + bí danh ("ha noi", "hn", "sai gon", "hcm"…) để ô tìm kiếm khớp */
  aliases: string[];
}

export interface RequireLocationPayload {
  target_field: 'origin' | 'destination';
  suggestions: LocationSuggestion[];
}

export interface RequireAgePayload {
  count_hint?: number | null;
}

export interface RequireDatePayload {
  field: 'departure_date' | 'return_date';
  /** YYYY-MM-DD — ngày sớm nhất chọn được (ngày đi: hôm nay; ngày về: ngày đi) */
  min_date: string;
}

export interface PromoCardItem {
  id?: number | null;
  airline: string;
  name: string;
  code?: string | null;
  discount_text?: string | null;
  booking_end?: string | null;
  travel_start?: string | null;
  travel_end?: string | null;
  routes: { from: string | null; to: string | null }[];
  url: string;
}

export interface ShowPromoCardPayload {
  /** message: thẻ trong tin nhắn; flight_panel: dải ưu đãi đầu panel danh sách vé */
  placement: 'message' | 'flight_panel';
  promos: PromoCardItem[];
}

export interface SourceItem {
  title: string;
  airline?: string | null;
  url: string;
}

export interface ShowSourcesPayload {
  sources: SourceItem[];
}

/** Khung chung của mọi action (action cũ lưu trước đợt A-1 không có id). */
interface ActionFrame {
  id?: string | null;
  /** form đã gửi → khoá, hiện lựa chọn trong `values` */
  submitted?: boolean;
  values?: Record<string, unknown> | null;
}

export type ChatAction = ActionFrame &
  (
    | { type: ComponentType.FLIGHT_LIST | 'flight_list'; payload: FlightListPayload }
    | { type: ComponentType.APPLY_FILTERS | 'apply_filters'; payload: ApplyFiltersPayload }
    | { type: ComponentType.REQUIRE_FLIGHT_SELECTION | 'require_flight_selection'; payload: FlightListPayload }
    | { type: ComponentType.ERROR | 'error'; payload: ErrorPayload }
    | { type: ComponentType.REQUIRE_LOCATION | 'require_location'; payload: RequireLocationPayload }
    | { type: ComponentType.REQUIRE_AGE_CONFIRMATION | 'require_age_confirmation'; payload: RequireAgePayload }
    | { type: ComponentType.REQUIRE_DATE | 'require_date'; payload: RequireDatePayload }
    | { type: ComponentType.SHOW_PROMO_CARD | 'show_promo_card'; payload: ShowPromoCardPayload }
    | { type: ComponentType.SHOW_SOURCES | 'show_sources'; payload: ShowSourcesPayload }
  );

/** Action của 1 loại cụ thể (dùng trong component của registry): thành viên union có `type` chứa T.
 *  (Không dùng Extract<ChatAction, {type: T}>: 'error' khớp sai vì enum cũ khai ERROR = 'ERROR'.) */
export type ActionOf<T extends string> = ChatAction extends infer A
  ? A extends { type: infer U }
    ? T extends U
      ? A
      : never
    : never
  : never;

/** Bộ lọc panel vé gửi kèm mỗi tin nhắn (ui_context.active_filters) — khớp backend schemas/message.py::ActiveFilters. */
export interface ActiveFilters extends Omit<FlightFilters, 'travel_class'> {
  sort_preference?: FlightSort | null;
}

export interface ChatMessage {
  conversation_id: string;
  /** id thật của tin nhắn (lịch sử trả `id`, gửi tin trả `message_id`) */
  message_id: string;
  id?: string;
  /** 👍 = 1, 👎 = -1 — chỉ có ở tin nhắn của bot */
  my_feedback?: number | null;
  role: Role;
  content: string;
  intent: string;
  /** phần tử cuối của ui_actions (backend giữ để tương thích ngược) */
  action: ChatAction | null;
  /** mọi action giao diện của lượt, theo thứ tự (vd flight_list rồi apply_filters) */
  ui_actions?: ChatAction[] | null;
  created_at: string;
}

/** Action cần hiển thị của 1 tin nhắn: ui_actions nếu có, không thì action cũ (tin nhắn lưu trước khi có ui_actions). */
export function actionsOf(message: Pick<ChatMessage, 'action' | 'ui_actions'>): ChatAction[] {
  if (message.ui_actions && message.ui_actions.length > 0) return message.ui_actions;
  return message.action ? [message.action] : [];
}
