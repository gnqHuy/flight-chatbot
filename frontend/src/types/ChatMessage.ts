import { Role } from './enums/Role';
import { ComponentType } from './enums/ComponentType';

export interface FlightListPayload {
  search_id: string;
}

/** Bộ lọc backend gửi trong action apply_filters (khớp FE_FILTER_KEYS của filter_sort_flights_node). */
export interface FlightFilters {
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
}

export interface ErrorPayload {
  msg: string;
}

export type ChatAction =
  | { type: ComponentType.FLIGHT_LIST | 'flight_list'; payload: FlightListPayload }
  | { type: ComponentType.APPLY_FILTERS | 'apply_filters'; payload: ApplyFiltersPayload }
  | { type: ComponentType.REQUIRE_FLIGHT_SELECTION | 'require_flight_selection'; payload: FlightListPayload }
  | { type: ComponentType.ERROR | 'error'; payload: ErrorPayload };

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
