'use client';
/** Thẻ một chuyến bay: hãng, giờ bay, thời gian, điểm dừng, giá / người, hành lý, đổi / hoàn vé, tiện nghi. */

import { FlightOffer } from '@/types/FlightOffer';
import { pricePerPerson } from '@/utils/flightFilters';
import React from 'react';
import {
  Plane,
  Briefcase,
  BaggageClaim,
  AlertCircle,
  Clock,
  Sparkles,
  Check,
  Heart,
  Trash2,
  Users,
  CalendarDays,
  Armchair,
  Plug,
  Wifi,
  Leaf,
  RefreshCw,
  Undo2,
} from 'lucide-react';
import { conditionLabel, emissionsPerPerson, seatLabel, wifiLabel } from '@/utils/flightExtras';

export const IATA_CITY_MAP: Record<string, string> = {
  HAN: 'Hà Nội',
  SGN: 'TP. Hồ Chí Minh',
  DAD: 'Đà Nẵng',
  CXR: 'Nha Trang',
  PQC: 'Phú Quốc',
  HPH: 'Hải Phòng',
  VII: 'Vinh',
  HUI: 'Huế',
  VCA: 'Cần Thơ',
  DLI: 'Đà Lạt',
  UIH: 'Quy Nhơn',
  THD: 'Thanh Hóa',
  VDH: 'Đồng Hới',
  VCL: 'Chu Lai',
  TBB: 'Tuy Hòa',
  PXU: 'Pleiku',
  BMV: 'Buôn Ma Thuột',
  VKG: 'Rạch Giá',
  CAH: 'Cà Mau',
  VCS: 'Côn Đảo',
  VDO: 'Vân Đồn',
  BKK: 'Bangkok',
  SIN: 'Singapore',
  ICN: 'Seoul',
  NRT: 'Tokyo',
  HND: 'Tokyo',
  KIX: 'Osaka',
  TPE: 'Đài Bắc',
  HKG: 'Hồng Kông',
  KUL: 'Kuala Lumpur',
  SYD: 'Sydney',
  MEL: 'Melbourne',
};

const AIRLINE_DISPLAY_NAMES: Record<string, string> = {
  VN: 'Vietnam Airlines',
  VJ: 'Vietjet Air',
  QH: 'Bamboo Airways',
};

/** Tên thành phố của sân bay: dữ liệu gốc nếu có, không thì tra bảng mã IATA. */
export function cityNameOf(iata?: string, rawCity?: string): string | null {
  if (rawCity && rawCity.trim() && rawCity.trim().toUpperCase() !== (iata || '').toUpperCase()) {
    return rawCity.trim();
  }
  if (!iata) return null;
  return IATA_CITY_MAP[iata.toUpperCase()] || null;
}

/** Ngày dạng dd/mm/yyyy. */
export function formatShortDateVi(isoAt?: string): string | null {
  if (!isoAt) return null;
  const datePart = isoAt.slice(0, 10);
  const [y, m, d] = datePart.split('-');
  if (!y || !m || !d) return null;
  return `${d}/${m}/${y}`;
}

/** Ngày đầy đủ kèm thứ bằng tiếng Việt. */
export function formatFullDateVi(isoAt?: string): string | null {
  if (!isoAt) return null;
  const datePart = isoAt.slice(0, 10);
  const [y, m, d] = datePart.split('-').map(Number);
  if (!y || !m || !d) return null;
  const dt = new Date(y, m - 1, d);
  const weekdays = ['Chủ Nhật', 'Thứ Hai', 'Thứ Ba', 'Thứ Tư', 'Thứ Năm', 'Thứ Sáu', 'Thứ Bảy'];
  const wd = weekdays[dt.getDay()];
  return `${wd}, ${String(d).padStart(2, '0')}/${String(m).padStart(2, '0')}/${y}`;
}

type Props = {
  flight: FlightOffer;
  /** tổng số khách (payload flight_list); không truyền (giỏ hàng) → số khách trong offer, không có → 1 */
  passengers?: number;
  onAskAI: (prompt: string) => void;
  /** Trạng thái chọn để so sánh / lưu vé trong danh sách chuyến bay */
  selected?: boolean;
  onToggleSelect?: () => void;
  /** Nhãn nổi bật tự tính từ danh sách vé thực tế */
  isCheapest?: boolean;
  isFastest?: boolean;
  /** Nút tim lưu nhanh trên thẻ (trong panel danh sách vé) */
  isSaved?: boolean;
  onToggleSave?: () => void;
  /** Chế độ hiển thị trong Drawer "Vé đã lưu": hiện dòng header chặng + ngày bay và nút bỏ lưu nhanh */
  showTripContextHeader?: boolean;
  onRemoveSaved?: () => void;
};

/** Phân tầng màu theo gói vé (badge thuần thông tin — bỏ viền cứng): Lite dùng bg-muted/65 trung tính; Classic/Deluxe/Flex dùng tông Deep Teal (--teal-soft / --teal). */
function getFareBadgeClasses(fareOption?: string | null): string {
  const f = (fareOption || '').toLowerCase();
  if (f.includes('lite') || f.includes('eco') || f.includes('tiết kiệm') || f.includes('basic')) {
    return 'border-0 bg-muted/65 text-foreground/80 font-medium';
  }
  if (
    f.includes('classic') ||
    f.includes('deluxe') ||
    f.includes('standard') ||
    f.includes('flex') ||
    f.includes('skyboss') ||
    f.includes('business') ||
    f.includes('plus')
  ) {
    return 'border-0 bg-teal-soft text-teal font-semibold';
  }
  return 'border-0 bg-muted/65 text-foreground/80 font-medium';
}

/** Thẻ vé kèm nút hỏi AI, chọn để so sánh, lưu vé. */
const FlightOfferCard: React.FC<Props> = ({
  flight,
  passengers,
  onAskAI,
  selected = false,
  onToggleSelect,
  isCheapest = false,
  isFastest = false,
  isSaved = false,
  onToggleSave,
  showTripContextHeader = false,
  onRemoveSaved,
}) => {
  const passengerCount = passengers || flight.passengers || 1;
  const selectable = typeof onToggleSelect === 'function';

  const formatTime = (time: string) => {
    if (!time) return '--:--';
    return new Date(time).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' });
  };

  // Backend (flight_parser) đã đổi giá sang VND — thẻ KHÔNG tự quy đổi nữa (tỷ giá ở 1 chỗ: USD_TO_VND_RATE).
  // Vé cũ trong giỏ hàng còn USD → hiện đúng tiền tệ của nó thay vì đổi theo tỷ giá đoán.
  const formatPrice = (price: number, currency: string) => {
    const code = (currency || 'VND').toUpperCase();
    return new Intl.NumberFormat('vi-VN', {
      style: 'currency',
      currency: code,
      maximumFractionDigits: code === 'VND' ? 0 : 2,
    }).format(price);
  };

  const formatDuration = (ptString: string) => {
    if (!ptString) return '--';
    return ptString.replace('PT', '').replace('H', 'h ').replace('M', 'm').toLowerCase().trim();
  };

  // Vẫn giữ lại flightNumbers để AI hiển thị trong câu trả lời cho tự nhiên
  const allFlightNumbers = flight.itineraries?.map((it) => it.flightNumber).filter(Boolean).join(' và ') || '';

  const firstItinerary = flight.itineraries?.[0];
  const firstSegment = firstItinerary?.segmentDetails?.[0];
  const primaryCarrierCode = (
    flight.airlines?.[0] ||
    flight.validatingAirline ||
    firstSegment?.carrierCode ||
    firstItinerary?.flightNumber?.slice(0, 2) ||
    ''
  ).toUpperCase();
  const airlineName = AIRLINE_DISPLAY_NAMES[primaryCarrierCode] || primaryCarrierCode || 'Hãng hàng không';

  // Các mã chuyến bay thực tế
  const flightCodes = (flight.itineraries || [])
    .map((it) => it.flightNumber || it.segmentDetails?.[0]?.flightNumber)
    .filter(Boolean);

  // Loại tàu bay thực tế (chỉ hiện khi dữ liệu thật trả về và không phải chuỗi rỗng / N/A)
  const rawAircraft = firstSegment?.aircraft?.trim();
  const aircraftName =
    rawAircraft && !['n/a', 'unknown', 'none', 'null', 'không rõ'].includes(rawAircraft.toLowerCase())
      ? rawAircraft
      : null;

  // Chặng & ngày bay cho dòng header trên thẻ trong Drawer "Vé đã lưu"
  const depIata = firstItinerary?.departure?.iata;
  const arrIata = firstItinerary?.arrival?.iata;
  const depCity = cityNameOf(depIata, firstItinerary?.departure?.city);
  const arrCity = cityNameOf(arrIata, firstItinerary?.arrival?.city);
  const shortDate = formatShortDateVi(firstItinerary?.departure?.at);

  // Kiểm tra hành lý thực tế
  const hasRealBaggage = (val?: string | null) =>
    Boolean(val && val.trim() && !['n/a', 'null', 'undefined'].includes(val.trim().toLowerCase()));

  // Số ghế còn lại hoặc hạn xuất vé nếu backend có trả về thật
  const seatsNum =
    typeof flight.bookableSeats === 'number'
      ? flight.bookableSeats
      : typeof flight.bookableSeats === 'string' && /^\d+$/.test(flight.bookableSeats.trim())
        ? Number(flight.bookableSeats.trim())
        : null;
  const lastTicketDay = formatShortDateVi(flight.lastTicketingDate);

  // Đổi / hoàn vé + tiện nghi (Duffel — null = hãng không trả → không hiện chip, không suy ra "không có")
  const changeText = conditionLabel(flight.changeCondition);
  const refundText = conditionLabel(flight.refundCondition);
  const seatText = seatLabel(flight.seat);
  const wifiText = wifiLabel(flight);
  const emissions = emissionsPerPerson(flight, passengerCount);
  // VJ: Duffel không trả tên gói → backend điền "STANDARD", không đáng hiện thành "Gói STANDARD"
  const fareName = flight.fareOption && flight.fareOption.toUpperCase() !== 'STANDARD' ? flight.fareOption : null;

  const handleCardKeyDown = (e: React.KeyboardEvent) => {
    if (!selectable) return;
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      onToggleSelect?.();
    }
  };

  return (
    <div
      role={selectable ? 'button' : undefined}
      tabIndex={selectable ? 0 : undefined}
      aria-pressed={selectable ? selected : undefined}
      onClick={selectable ? onToggleSelect : undefined}
      onKeyDown={selectable ? handleCardKeyDown : undefined}
      className={`text-card-foreground focus-visible:ring-primary/20 focus-visible:border-primary/60 group relative flex w-full flex-col overflow-hidden rounded-2xl border transition-all duration-150 focus-visible:ring-2 focus-visible:outline-none ${
        selectable ? 'cursor-pointer' : ''
      } ${
        selected
          ? 'border-primary/70 bg-primary/[0.03] ring-primary/15 shadow-xs ring-2'
          : 'border-border/70 bg-card hover:border-primary/35 hover:bg-card shadow-2xs hover:shadow-md'
      }`}
    >
      {/* Dòng Trip Context nhỏ gọn phía trên cùng thẻ (dành cho Drawer "Vé đã lưu") */}
      {showTripContextHeader && depIata && arrIata && (
        <div className="border-teal-border/45 bg-teal-soft/65 text-teal flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2 text-[12px] font-medium sm:px-5">
          <span className="flex items-center gap-1.5 font-semibold">
            <Plane size={13} className="shrink-0" />
            <span>
              {depCity ? `${depCity} (${depIata})` : depIata} → {arrCity ? `${arrCity} (${arrIata})` : arrIata}
            </span>
          </span>
          {shortDate && (
            <span className="flex items-center gap-1 tabular-nums">
              <CalendarDays size={12.5} className="shrink-0" />
              <span>{shortDate}</span>
            </span>
          )}
        </div>
      )}

      {/* TẦNG 1: HEADER THẺ GỌN (Tên hãng + Badge mã chuyến bay tông Teal + Loại máy bay | Nhãn Rẻ nhất/Nhanh nhất + Nút Lưu/Bỏ lưu + Check) */}
      <div className="border-border/50 flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2.5 sm:px-5">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <span className="text-foreground text-[13px] font-semibold">{airlineName}</span>
          {flightCodes.map((code) => (
            <span
              key={code}
              className="bg-teal-soft text-teal rounded-md border-0 px-2 py-0.5 font-mono text-[11px] font-bold tracking-wider whitespace-nowrap"
            >
              {code}
            </span>
          ))}
          {aircraftName && (
            <span className="text-muted-foreground text-[11.5px] whitespace-nowrap">· {aircraftName}</span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {isCheapest && (
            <span className="bg-primary/10 text-primary rounded-full border-0 px-2.5 py-0.5 text-[11px] font-semibold whitespace-nowrap">
              Rẻ nhất
            </span>
          )}
          {isFastest && (
            <span className="bg-teal-soft text-teal rounded-full border-0 px-2.5 py-0.5 text-[11px] font-semibold whitespace-nowrap">
              Nhanh nhất
            </span>
          )}

          {onToggleSave && (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onToggleSave();
              }}
              title={isSaved ? 'Đã lưu vào yêu thích' : 'Lưu chuyến bay này'}
              aria-label={isSaved ? 'Đã lưu vào yêu thích' : 'Lưu chuyến bay này'}
              className={`focus-visible:ring-primary/20 flex size-7 items-center justify-center rounded-full border-0 transition-colors focus-visible:ring-2 focus-visible:outline-none ${
                isSaved
                  ? 'bg-primary/10 text-primary'
                  : 'text-muted-foreground hover:bg-muted hover:text-primary bg-transparent'
              }`}
            >
              <Heart size={13.5} className={isSaved ? 'fill-primary' : ''} />
            </button>
          )}

          {onRemoveSaved && (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onRemoveSaved();
              }}
              title="Bỏ lưu chuyến bay này"
              aria-label="Bỏ lưu chuyến bay này"
              className="border-border/70 bg-card text-muted-foreground hover:border-destructive/35 hover:bg-destructive/10 hover:text-destructive focus-visible:ring-primary/20 inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11.5px] font-medium transition-colors focus-visible:ring-2 focus-visible:outline-none"
            >
              <Trash2 size={12.5} />
              <span>Bỏ lưu</span>
            </button>
          )}

          {selected && (
            <span
              aria-label="Đã chọn chuyến bay này"
              className="bg-primary text-primary-foreground flex size-5 items-center justify-center rounded-full"
            >
              <Check size={12} strokeWidth={2.8} />
            </span>
          )}
        </div>
      </div>

      {/* TẦNG 2 (GIỮA) & TẦNG 3 (CHÂN THẺ) */}
      <div className="flex flex-col sm:flex-row">
        {/* CỘT TRÁI: HÀNH TRÌNH & FOOTER METADATA */}
        <div className="flex min-w-0 flex-1 flex-col justify-between p-4 sm:p-5">
          <div className="flex flex-col gap-5">
            {flight.itineraries?.map((itinerary, index) => {
              const segments = itinerary.segmentDetails || [];
              const layovers = segments.filter((seg) => seg.layoverTime);
              const hasCodeshare = segments.some((seg) => seg.isCodeshare);
              const originCity = cityNameOf(itinerary.departure?.iata, itinerary.departure?.city);
              const destCity = cityNameOf(itinerary.arrival?.iata, itinerary.arrival?.city);
              const depTerminal = itinerary.departure?.terminal?.trim();
              const arrTerminal = itinerary.arrival?.terminal?.trim();

              return (
                <div key={index} className="relative flex flex-col">
                  {/* Hiển thị nhãn Chiều đi / Chiều về nếu là khứ hồi */}
                  {flight.itineraries.length > 1 && (
                    <span className="text-teal mb-2.5 flex items-center gap-1.5 text-[11px] font-semibold tracking-wider uppercase">
                      {index === 0 ? <Plane className="h-3 w-3 -rotate-45" /> : <Plane className="h-3 w-3 rotate-45" />}
                      {index === 0 ? 'Chiều đi' : 'Chiều về'}
                      {itinerary.flightNumber && (
                        <span className="font-mono text-[10.5px] font-bold">· {itinerary.flightNumber}</span>
                      )}
                    </span>
                  )}

                  <div className="flex flex-row items-center justify-between gap-3">
                    {/* Nơi đi */}
                    <div className="flex min-w-[72px] flex-col items-start sm:min-w-[84px]">
                      <p className="text-foreground text-xl font-bold tracking-tight whitespace-nowrap tabular-nums sm:text-2xl">
                        {formatTime(itinerary.departure.at)}
                      </p>
                      <div className="mt-0.5 flex items-center gap-1">
                        <span className="text-foreground font-mono text-[12.5px] font-bold">
                          {itinerary.departure.iata}
                        </span>
                        {depTerminal && (
                          <span className="bg-muted text-muted-foreground rounded px-1 py-px text-[10px] font-medium">
                            T{depTerminal}
                          </span>
                        )}
                      </div>
                      {originCity && (
                        <p className="text-muted-foreground mt-0.5 max-w-[100px] truncate text-[11px]">{originCity}</p>
                      )}
                    </div>

                    {/* Trục thời gian bay */}
                    <div className="flex min-w-[110px] flex-1 flex-col items-center px-2">
                      <div className="text-muted-foreground mb-1.5 flex items-center gap-1 text-[11.5px] font-medium whitespace-nowrap tabular-nums">
                        <Clock className="h-3 w-3 shrink-0" />
                        <span className="whitespace-nowrap">{formatDuration(itinerary.duration)}</span>
                      </div>

                      {/* Đường bay có điểm đầu & điểm cuối rõ ràng */}
                      <div className="relative flex w-full items-center py-1">
                        <span className="border-teal bg-card size-2 shrink-0 rounded-full border-2" />
                        <div className="bg-teal-border group-hover:bg-teal/50 h-[1.5px] flex-1 transition-colors" />
                        <div className="mx-1.5 flex items-center justify-center rounded-full px-1">
                          <Plane className="text-teal h-3.5 w-3.5 shrink-0" />
                        </div>
                        <div className="bg-teal-border group-hover:bg-teal/50 h-[1.5px] flex-1 transition-colors" />
                        <span className="bg-teal size-2 shrink-0 rounded-full" />
                      </div>

                      <span className="mt-1 text-center text-[11.5px] whitespace-nowrap">
                        {itinerary.stops === 0 ? (
                          <span className="text-teal font-semibold">Bay thẳng</span>
                        ) : (
                          <span className="text-accent font-semibold">{`${itinerary.stops} điểm dừng`}</span>
                        )}
                      </span>

                      {/* THỜI GIAN NỐI CHUYẾN */}
                      {layovers.length > 0 && (
                        <div className="mt-1.5 flex flex-wrap justify-center gap-1">
                          {layovers.map((layover, idx) => (
                            <span
                              key={idx}
                              className="bg-secondary/80 text-secondary-foreground flex items-center gap-1 rounded-md border-0 px-1.5 py-0.5 text-[10px] font-medium whitespace-nowrap tabular-nums"
                            >
                              <Clock className="h-2.5 w-2.5 shrink-0" /> Dừng {layover.layoverTime} tại{' '}
                              {layover.arrival.iata}
                            </span>
                          ))}
                        </div>
                      )}

                      {/* CẢNH BÁO CODESHARE */}
                      {hasCodeshare && (
                        <div className="mt-1 flex justify-center">
                          <span
                            className="bg-muted/70 text-muted-foreground flex items-center gap-1 rounded-md border-0 px-1.5 py-0.5 text-[10px] font-medium whitespace-nowrap"
                            title="Chuyến bay được khai thác bởi hãng hàng không đối tác"
                          >
                            <AlertCircle className="h-2.5 w-2.5 shrink-0" /> Bay liên danh
                            {firstSegment?.operatingCarrier ? ` (${firstSegment.operatingCarrier})` : ''}
                          </span>
                        </div>
                      )}
                    </div>

                    {/* Nơi đến */}
                    <div className="flex min-w-[72px] flex-col items-end text-right sm:min-w-[84px]">
                      <p className="text-foreground text-xl font-bold tracking-tight whitespace-nowrap tabular-nums sm:text-2xl">
                        {formatTime(itinerary.arrival.at)}
                      </p>
                      <div className="mt-0.5 flex items-center justify-end gap-1">
                        {arrTerminal && (
                          <span className="bg-muted text-muted-foreground rounded px-1 py-px text-[10px] font-medium">
                            T{arrTerminal}
                          </span>
                        )}
                        <span className="text-foreground font-mono text-[12.5px] font-bold">
                          {itinerary.arrival.iata}
                        </span>
                      </div>
                      {destCity && (
                        <p className="text-muted-foreground mt-0.5 max-w-[100px] truncate text-[11px]">{destCity}</p>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {/* TẦNG 3: FOOTER METADATA (Hành lý xách tay / ký gửi + đổi / hoàn vé + ghế / ổ cắm / wifi / CO₂ + Số ghế còn lại / Hạn xuất vé nếu có — bỏ viền cứng, thu gọn nhẹ mắt) */}
          <div className="border-border/50 mt-4 flex flex-wrap items-center gap-2 border-t pt-2.5">
            {hasRealBaggage(flight.cabinBaggage) && (
              <div className="bg-muted/60 text-foreground/80 flex items-center gap-1.5 rounded-md border-0 px-2 py-0.5 text-[11px] whitespace-nowrap">
                <Briefcase className="text-teal h-3 w-3 shrink-0" />
                <span>
                  Xách tay: <span className="text-foreground font-medium">{flight.cabinBaggage}</span>
                </span>
              </div>
            )}
            {hasRealBaggage(flight.checkedBaggage) && (
              <div className="bg-muted/60 text-foreground/80 flex items-center gap-1.5 rounded-md border-0 px-2 py-0.5 text-[11px] whitespace-nowrap">
                <BaggageClaim className="text-teal h-3 w-3 shrink-0" />
                <span>
                  Ký gửi: <span className="text-foreground font-medium">{flight.checkedBaggage}</span>
                </span>
              </div>
            )}
            {changeText && (
              <div className="bg-muted/60 text-foreground/80 flex items-center gap-1.5 rounded-md border-0 px-2 py-0.5 text-[11px] whitespace-nowrap">
                <RefreshCw className="text-teal h-3 w-3 shrink-0" />
                <span>
                  Đổi vé: <span className="text-foreground font-medium">{changeText}</span>
                </span>
              </div>
            )}
            {refundText && (
              <div className="bg-muted/60 text-foreground/80 flex items-center gap-1.5 rounded-md border-0 px-2 py-0.5 text-[11px] whitespace-nowrap">
                <Undo2 className="text-teal h-3 w-3 shrink-0" />
                <span>
                  Hoàn vé: <span className="text-foreground font-medium">{refundText}</span>
                </span>
              </div>
            )}
            {seatText && (
              <div className="bg-muted/60 text-foreground/80 flex items-center gap-1.5 rounded-md border-0 px-2 py-0.5 text-[11px] whitespace-nowrap" title="Khoảng cách giữa 2 hàng ghế (inch), theo dữ liệu hãng">
                <Armchair className="text-teal h-3 w-3 shrink-0" />
                <span>{seatText}</span>
              </div>
            )}
            {flight.advanceSeatSelection === true && (
              <div className="bg-muted/60 text-foreground/80 flex items-center gap-1.5 rounded-md border-0 px-2 py-0.5 text-[11px] whitespace-nowrap">
                <Check className="text-teal h-3 w-3 shrink-0" />
                <span>Chọn ghế trước</span>
              </div>
            )}
            {flight.power === true && (
              <div className="bg-muted/60 text-foreground/80 flex items-center gap-1.5 rounded-md border-0 px-2 py-0.5 text-[11px] whitespace-nowrap">
                <Plug className="text-teal h-3 w-3 shrink-0" />
                <span>Ổ cắm</span>
              </div>
            )}
            {wifiText && (
              <div className="bg-muted/60 text-foreground/80 flex items-center gap-1.5 rounded-md border-0 px-2 py-0.5 text-[11px] whitespace-nowrap">
                <Wifi className="text-teal h-3 w-3 shrink-0" />
                <span>{wifiText}</span>
              </div>
            )}
            {emissions != null && (
              <div className="bg-muted/60 text-foreground/80 flex items-center gap-1.5 rounded-md border-0 px-2 py-0.5 text-[11px] whitespace-nowrap tabular-nums" title="Ước tính lượng CO₂ phát thải mỗi khách (dữ liệu hãng qua Duffel)">
                <Leaf className="text-teal h-3 w-3 shrink-0" />
                <span>CO₂ {passengerCount > 1 ? '~' : ''}{emissions} kg</span>
              </div>
            )}
            {seatsNum != null && seatsNum > 0 && (
              <div className="bg-muted/60 text-foreground/80 flex items-center gap-1 rounded-md border-0 px-2 py-0.5 text-[11px] whitespace-nowrap tabular-nums">
                <Users className="text-teal h-3 w-3 shrink-0" />
                <span>
                  Còn <b className="text-foreground font-medium">{seatsNum}</b> chỗ
                </span>
              </div>
            )}
            {lastTicketDay && (
              <span className="text-muted-foreground ml-auto text-[11px] whitespace-nowrap tabular-nums">
                Xuất vé trước {lastTicketDay}
              </span>
            )}
          </div>
        </div>

        {/* CỘT PHẢI: HẠNG KHOANG, GÓI VÉ, GIÁ VÉ & NÚT HỎI AI */}
        <div
          className={`border-border/50 flex shrink-0 flex-col items-center justify-center border-t p-4 transition-colors sm:w-56 sm:border-t-0 sm:border-l sm:p-5 ${
            selected ? 'bg-primary/[0.04]' : 'bg-muted/20'
          }`}
        >
          <div className="mb-2 flex flex-col items-center gap-1 text-center">
            <span className="text-muted-foreground text-[11px] font-semibold tracking-wider whitespace-nowrap uppercase">
              {flight.cabin || 'Phổ thông'}
            </span>
            {fareName && (
              <span
                className={`inline-block rounded-full px-2.5 py-0.5 text-[11px] whitespace-nowrap ${getFareBadgeClasses(
                  fareName
                )}`}
              >
                Gói {fareName}
              </span>
            )}
          </div>

          {/* Giá/người là điểm nhấn chính duy nhất ở cột phải */}
          <p className="text-primary text-2xl font-extrabold tracking-tight whitespace-nowrap tabular-nums">
            {formatPrice(pricePerPerson(flight.price, passengerCount), flight.currency)}
            <span className="text-muted-foreground ml-1 text-xs font-normal">/người</span>
          </p>
          {passengerCount > 1 ? (
            <p className="text-muted-foreground mt-0.5 text-center text-[11px] whitespace-nowrap tabular-nums">
              Tổng {formatPrice(flight.price, flight.currency)} ({passengerCount} khách)
            </p>
          ) : (
            <p className="text-muted-foreground mt-0.5 text-[11px] whitespace-nowrap">Đã gồm thuế phí</p>
          )}

          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              onAskAI(
                `Phân tích ưu nhược điểm và hành lý của chuyến bay ${allFlightNumbers} (Hãng: ${
                  flight.airlines?.join(', ') || airlineName
                }).`
              );
            }}
            className="border-teal-border/60 bg-teal-soft/70 text-teal hover:border-teal/50 hover:bg-teal-soft focus-visible:ring-primary/20 mt-3.5 flex w-full items-center justify-center gap-1.5 rounded-xl border px-3.5 py-2 text-[12.5px] font-medium whitespace-nowrap shadow-none transition-colors focus-visible:ring-2 focus-visible:outline-none"
          >
            <Sparkles className="text-teal h-3.5 w-3.5 shrink-0" />
            <span>Hỏi AI chuyến này</span>
          </button>
        </div>
      </div>
    </div>
  );
};

export default FlightOfferCard;