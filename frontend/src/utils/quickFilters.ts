import { FlightFilters, FlightSort } from '@/types/ChatMessage';
import { FlightOffer } from '@/types/FlightOffer';

/**
 * Chip lọc nhanh trên panel danh sách vé — tính HOÀN TOÀN từ dữ liệu vé đang có (không gọi backend):
 * chỉ hiện chip có ý nghĩa (vd "Bay thẳng" khi có cả bay thẳng lẫn nối chuyến). Chip sáng khi bộ lọc hiện tại
 * khớp — kể cả bộ lọc do chatbot áp (apply_filters), nên chip và chat luôn đồng bộ.
 */
export interface PanelFilterState {
  filters: FlightFilters;
  sort: FlightSort | null;
}

export interface QuickChip {
  key: string;
  label: string;
  active: boolean;
  /** trạng thái mới khi bấm chip (bấm chip đang sáng = bỏ) */
  toggle: (state: PanelFilterState) => PanelFilterState;
}

const QUICK_AIRLINES = ['VN', 'VJ'];
const AIRLINE_SHORT: Record<string, string> = { VN: 'VN', VJ: 'VJ' };
const SORT_CHIPS: { sort: FlightSort; label: string }[] = [
  { sort: 'price_asc', label: 'Rẻ nhất' },
  { sort: 'departure_time', label: 'Sớm nhất' },
  { sort: 'duration_asc', label: 'Nhanh nhất' },
];
/** khung giờ cất cánh — start_hour / end_hour tính cả giờ cuối (flightFilters: giờ > end_hour mới bị loại) */
export const TIME_WINDOWS = [
  { key: 'morning', label: 'Sáng', start: 5, end: 11 },
  { key: 'afternoon', label: 'Chiều', start: 12, end: 17 },
  { key: 'evening', label: 'Tối', start: 18, end: 23 },
];

/** Các chip lọc nhanh phù hợp với danh sách vé hiện có. */
export function quickChips(flights: FlightOffer[], state: PanelFilterState): QuickChip[] {
  if (flights.length < 2) return [];
  return [...stopChips(flights, state), ...airlineChips(flights, state), ...sortChips(state), ...timeChips(flights, state)];
}

/** Chip bay thẳng (khi có cả chuyến thẳng và nối chuyến). */
function stopChips(flights: FlightOffer[], state: PanelFilterState): QuickChip[] {
  const direct = flights.some((flight) => maxStops(flight) === 0);
  const connecting = flights.some((flight) => maxStops(flight) > 0);
  if (!direct || !connecting) return [];
  const active = state.filters.non_stop === true;
  return [
    {
      key: 'non_stop',
      label: 'Bay thẳng',
      active,
      toggle: (current) => ({
        ...current,
        filters: active ? without(current.filters, ['non_stop']) : { ...current.filters, non_stop: true },
      }),
    },
  ];
}

/** Chip từng hãng (khi có ≥ 2 hãng). */
function airlineChips(flights: FlightOffer[], state: PanelFilterState): QuickChip[] {
  const present = QUICK_AIRLINES.filter((code) => flights.some((flight) => (flight.airlines || []).includes(code)));
  if (present.length < 2) return [];
  return present.map((code) => {
    const active = sameList(state.filters.preferred_airlines, [code]);
    return {
      key: `only_${code}`,
      label: `Chỉ ${AIRLINE_SHORT[code]}`,
      active,
      toggle: (current) => ({
        ...current,
        filters: active
          ? without(current.filters, ['preferred_airlines'])
          : without({ ...current.filters, preferred_airlines: [code] }, ['excluded_airlines']),
      }),
    };
  });
}

/** Chip sắp xếp. */
function sortChips(state: PanelFilterState): QuickChip[] {
  return SORT_CHIPS.map(({ sort, label }) => {
    const active = state.sort === sort;
    return { key: `sort_${sort}`, label, active, toggle: (current) => ({ ...current, sort: active ? null : sort }) };
  });
}

/** Chip khung giờ cất cánh có chuyến. */
function timeChips(flights: FlightOffer[], state: PanelFilterState): QuickChip[] {
  const windows = TIME_WINDOWS.filter((window) =>
    flights.some((flight) => {
      const hour = departureHour(flight);
      return hour != null && hour >= window.start && hour <= window.end;
    }),
  );
  if (windows.length < 2) return [];
  return windows.map((window) => {
    const active = state.filters.start_hour === window.start && state.filters.end_hour === window.end;
    return {
      key: `time_${window.key}`,
      label: window.label,
      active,
      toggle: (current) => ({
        ...current,
        filters: active
          ? without(current.filters, ['start_hour', 'end_hour'])
          : { ...current.filters, start_hour: window.start, end_hour: window.end },
      }),
    };
  });
}

// ── phụ ──────────────────────────────────────────────────────────────────────────────────────────────────────

function maxStops(flight: FlightOffer): number {
  return Math.max(0, ...(flight.itineraries || []).map((itinerary) => itinerary.stops || 0));
}

/** Giờ cất cánh chiều đi. */
function departureHour(flight: FlightOffer): number | null {
  const at = flight.itineraries?.[0]?.departure?.at;
  const match = at ? /T(\d{2}):/.exec(at) : null;
  return match ? Number(match[1]) : null;
}

/** Hai danh sách có cùng phần tử không. */
function sameList(list: string[] | undefined, expected: string[]): boolean {
  return !!list && list.length === expected.length && expected.every((item) => list.includes(item));
}

/** Bản sao bộ lọc đã bỏ các khoá chỉ định. */
function without(filters: FlightFilters, keys: (keyof FlightFilters)[]): FlightFilters {
  const copy = { ...filters };
  for (const key of keys) delete copy[key];
  return copy;
}
