import { FlightFilters, FlightSort } from '@/types/ChatMessage';
import { FlightOffer } from '@/types/FlightOffer';

/**
 * Lọc + sắp xếp danh sách vé phía client theo bộ lọc chatbot gửi trong action flight_list / apply_filters.
 * Backend app/utils/flight_view.py (displayed) làm Y HỆT để chatbot biết chuyến nào đang khớp — sửa luật ở đây thì sửa
 * cả bên đó. passengers = tổng số khách: max_price so với GIÁ/NGƯỜI (khách nói "dưới 1 triệu" là mỗi người).
 */
export function applyFlightFilters(
  flights: FlightOffer[],
  filters?: FlightFilters | null,
  sort?: FlightSort | null,
  passengers = 1,
): FlightOffer[] {
  const kept = filters ? flights.filter((flight) => matchesFilters(flight, filters, passengers)) : [...flights];
  return sort ? sortFlights(kept, sort) : kept;
}

/** Có bộ lọc hoặc sắp xếp nào đang áp dụng không. */
export function hasActiveFilters(filters?: FlightFilters | null, sort?: FlightSort | null): boolean {
  return Boolean(sort) || Boolean(filters && Object.keys(filters).length > 0);
}

/** Giá/người = tổng ÷ số khách (trung bình — vé trẻ em / em bé thực tế rẻ hơn người lớn). */
export function pricePerPerson(total: number, passengers: number): number {
  return total / Math.max(1, passengers);
}

/** Vé có khớp bộ lọc không (giá so theo giá / người). */
function matchesFilters(flight: FlightOffer, filters: FlightFilters, passengers: number): boolean {
  const airlines = (flight.airlines || []).map((code) => code.toUpperCase());
  if (filters.max_price != null && pricePerPerson(flight.price, passengers) > filters.max_price) return false;
  if (filters.non_stop && (flight.itineraries || []).some((it) => it.stops > 0)) return false;
  if (filters.travel_class && (flight.cabin || '').toUpperCase() !== filters.travel_class.toUpperCase()) return false;
  if (filters.preferred_airlines?.length && !airlines.some((code) => filters.preferred_airlines!.includes(code))) {
    return false;
  }
  if (filters.excluded_airlines?.length && airlines.some((code) => filters.excluded_airlines!.includes(code))) {
    return false;
  }
  const hour = departureHour(flight);
  if (hour != null) {
    if (filters.start_hour != null && hour < filters.start_hour) return false;
    if (filters.end_hour != null && hour > filters.end_hour) return false;
  }
  return true;
}

/** Sắp xếp vé theo kiểu chọn. */
function sortFlights(flights: FlightOffer[], sort: FlightSort): FlightOffer[] {
  const key: Record<FlightSort, (flight: FlightOffer) => number> = {
    price_asc: (flight) => flight.price,
    price_desc: (flight) => -flight.price,
    departure_time: (flight) => timeOf(flight.itineraries?.[0]?.departure?.at),
    arrival_time: (flight) => timeOf(flight.itineraries?.[0]?.arrival?.at),
    duration_asc: (flight) => totalDurationMinutes(flight),
  };
  return [...flights].sort((a, b) => key[sort](a) - key[sort](b));
}

/** Giờ cất cánh (0–23) của chiều đi; at dạng "2026-11-20T07:45:00". */
function departureHour(flight: FlightOffer): number | null {
  const at = flight.itineraries?.[0]?.departure?.at;
  const match = at ? /T(\d{2}):/.exec(at) : null;
  return match ? Number(match[1]) : null;
}

/** Thời điểm so sánh được; không có / sai định dạng → xếp cuối. */
function timeOf(at?: string): number {
  const time = at ? Date.parse(at) : NaN;
  return Number.isNaN(time) ? Number.MAX_SAFE_INTEGER : time;
}

/** Tổng thời lượng mọi chiều bay; duration dạng "2h 30m" / "45m" (backend flight_parser._parse_duration). */
function totalDurationMinutes(flight: FlightOffer): number {
  const itineraries = flight.itineraries || [];
  if (itineraries.length === 0) return Number.MAX_SAFE_INTEGER;
  return itineraries.reduce((sum, it) => sum + durationMinutes(it.duration), 0);
}

/** Đổi chuỗi thời gian bay ("1d 2h 10m") sang phút. */
export function durationMinutes(duration?: string): number {
  if (!duration) return Number.MAX_SAFE_INTEGER;
  const days = /(\d+)d/.exec(duration);
  const hours = /(\d+)h/.exec(duration);
  const minutes = /(\d+)m/.exec(duration);
  if (!days && !hours && !minutes) return Number.MAX_SAFE_INTEGER;
  return Number(days?.[1] ?? 0) * 1440 + Number(hours?.[1] ?? 0) * 60 + Number(minutes?.[1] ?? 0);
}
