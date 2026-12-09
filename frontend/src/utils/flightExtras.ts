/**
 * Nhãn ngắn cho tiện nghi / điều kiện vé trên thẻ vé (FlightOfferCard), đọc các trường backend flight_parser thêm
 * 09/12/2026: seat, power, wifi, advanceSeatSelection, emissionsKg, changeCondition / refundCondition.
 * Trường null (hãng không trả dữ liệu) → không hiện gì: không suy ra "không có".
 */
import { FlightOffer, SeatInfo, TicketCondition } from '@/types/FlightOffer';

const LEGROOM_SHORT: Record<string, string> = { less: 'để chân hẹp', more: 'để chân rộng' };
// ghế thường ("standard") không ghi loại
const SEAT_TYPE_SHORT: Record<string, string> = {
  recliner: 'ghế ngả',
  full_flat_pod: 'ghế nằm phẳng',
  angle_flat: 'ghế ngả gần phẳng',
};

/** '32" · để chân rộng · ghế ngả'; không có dữ liệu → null. */
export function seatLabel(seat?: SeatInfo | null): string | null {
  if (!seat) return null;
  const parts: string[] = [];
  if (seat.pitch) parts.push(`${seat.pitch}"`);
  if (seat.legroom && LEGROOM_SHORT[seat.legroom]) parts.push(LEGROOM_SHORT[seat.legroom]);
  if (seat.type && SEAT_TYPE_SHORT[seat.type]) parts.push(SEAT_TYPE_SHORT[seat.type]);
  return parts.length ? `Ghế ${parts.join(' · ')}` : null;
}

/** 'Miễn phí' / 'Phí 763.500đ' / 'Có phí' (phí chưa rõ) / 'Không'; không dữ liệu → null. */
export function conditionLabel(condition?: TicketCondition | null): string | null {
  if (!condition) return null;
  if (!condition.allowed) return 'Không';
  if (condition.penalty == null) return 'Có phí';
  if (condition.penalty === 0) return 'Miễn phí';
  return `Phí ${condition.penalty.toLocaleString('vi-VN')}đ`;
}

/** 'Wifi trả phí' / 'Wifi miễn phí' / 'Wifi'; không có / không dữ liệu → null (chỉ hiện khi có). */
export function wifiLabel(flight: FlightOffer): string | null {
  if (!flight.wifi) return null;
  if (flight.wifiCost === 'paid') return 'Wifi trả phí';
  if (flight.wifiCost === 'free') return 'Wifi miễn phí';
  return 'Wifi';
}

/** CO₂ kg/người (tổng ÷ số khách); không dữ liệu → null. */
export function emissionsPerPerson(flight: FlightOffer, passengers: number): number | null {
  if (flight.emissionsKg == null) return null;
  return Math.round(flight.emissionsKg / Math.max(1, passengers));
}
