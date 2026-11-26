'use client';

import { FlightOffer } from '@/types/FlightOffer';
import { pricePerPerson } from '@/utils/flightFilters';
import React from 'react';
import { Plane, Briefcase, BaggageClaim, AlertCircle, Clock, Sparkles } from 'lucide-react';

type Props = {
  flight: FlightOffer;
  /** tổng số khách (payload flight_list); không truyền (giỏ hàng) → số khách trong offer, không có → 1 */
  passengers?: number;
  onAskAI: (prompt: string) => void;
};

const FlightOfferCard: React.FC<Props> = ({ flight, passengers, onAskAI }) => {
  const passengerCount = passengers || flight.passengers || 1;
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
    return ptString.replace('PT', '').replace('H', 'h ').replace('M', 'm').toLowerCase();
  };

  // Vẫn giữ lại flightNumbers để AI hiển thị trong câu trả lời cho tự nhiên
  const allFlightNumbers = flight.itineraries?.map((it) => it.flightNumber).join(' và ') || '';

  return (
    <div className="border-border bg-card text-card-foreground hover:border-primary/40 group relative flex w-full flex-col overflow-hidden rounded-2xl border shadow-2xs transition-colors sm:flex-row">
      {/* CỘT TRÁI: CHI TIẾT CHUYẾN BAY */}
      <div className="flex flex-1 flex-col justify-center p-4 sm:p-5">
        <div className="flex flex-col gap-5">
          {flight.itineraries?.map((itinerary, index) => {
            const segments = itinerary.segmentDetails || [];
            const layovers = segments.filter((seg) => seg.layoverTime);
            const hasCodeshare = segments.some((seg) => seg.isCodeshare);

            return (
              <div key={index} className="relative flex flex-col">
                {/* Hiển thị nhãn Chiều đi / Chiều về nếu là khứ hồi */}
                {flight.itineraries.length > 1 && (
                  <span className="text-primary mb-2.5 flex items-center gap-1.5 text-[11px] font-semibold tracking-wider uppercase">
                    {index === 0 ? <Plane className="h-3 w-3 -rotate-45" /> : <Plane className="h-3 w-3 rotate-45" />}
                    {index === 0 ? 'Chiều đi' : 'Chiều về'}
                  </span>
                )}

                <div className="flex flex-row items-center justify-between gap-2">
                  {/* Nơi đi */}
                  <div className="flex w-16 flex-col items-start sm:w-20">
                    <p className="text-foreground text-xl font-bold tracking-tight tabular-nums sm:text-2xl">
                      {formatTime(itinerary.departure.at)}
                    </p>
                    <p className="text-muted-foreground mt-0.5 font-mono text-[12.5px] font-semibold">
                      {itinerary.departure.iata}
                    </p>
                  </div>

                  {/* Thông tin đường bay */}
                  <div className="flex min-w-0 flex-1 flex-col items-center px-2">
                    <div className="text-muted-foreground mb-1 flex items-center gap-1 text-[11px] font-medium tabular-nums">
                      <Clock className="h-3 w-3" />
                      {formatDuration(itinerary.duration)}
                    </div>

                    {/* Timeline */}
                    <div className="relative flex w-full items-center py-1.5">
                      <div className="bg-border group-hover:bg-primary/25 h-[1.5px] w-full rounded-full transition-colors" />
                      <div className="bg-card absolute left-1/2 flex -translate-x-1/2 items-center justify-center px-2">
                        <Plane className="text-primary/70 group-hover:text-primary h-3.5 w-3.5 transition-colors" />
                      </div>
                    </div>

                    <span className="text-muted-foreground mt-1 text-center text-[11px] font-medium">
                      {itinerary.stops === 0 ? (
                        'Bay thẳng'
                      ) : (
                        <span className="text-accent font-semibold">{`${itinerary.stops} điểm dừng`}</span>
                      )}
                    </span>

                    {/* Badge Flight Number */}
                    <span className="bg-muted text-secondary-foreground mt-1.5 rounded-md px-2 py-0.5 font-mono text-[10px] font-bold tracking-wider">
                      {itinerary.flightNumber}
                    </span>

                    {/* THỜI GIAN NỐI CHUYẾN */}
                    {layovers.length > 0 && (
                      <div className="mt-1.5 flex flex-wrap justify-center gap-1">
                        {layovers.map((layover, idx) => (
                          <span
                            key={idx}
                            className="border-border bg-secondary text-secondary-foreground flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium tabular-nums"
                          >
                            <Clock className="h-2.5 w-2.5" /> Dừng {layover.layoverTime} tại {layover.arrival.iata}
                          </span>
                        ))}
                      </div>
                    )}

                    {/* CẢNH BÁO CODESHARE */}
                    {hasCodeshare && (
                      <div className="mt-1.5 flex justify-center">
                        <span
                          className="border-border bg-muted text-muted-foreground flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium"
                          title="Chuyến bay được khai thác bởi hãng hàng không đối tác"
                        >
                          <AlertCircle className="h-2.5 w-2.5" /> Bay liên danh
                        </span>
                      </div>
                    )}
                  </div>

                  {/* Nơi đến */}
                  <div className="flex w-16 flex-col items-end sm:w-20">
                    <p className="text-foreground text-xl font-bold tracking-tight tabular-nums sm:text-2xl">
                      {formatTime(itinerary.arrival.at)}
                    </p>
                    <p className="text-muted-foreground mt-0.5 font-mono text-[12.5px] font-semibold">
                      {itinerary.arrival.iata}
                    </p>
                  </div>
                </div>
              </div>
            );
          })}
        </div>

        {/* Thông tin Hành lý */}
        <div className="border-border/60 mt-4 flex flex-wrap items-center gap-2 border-t pt-3">
          <div className="border-border bg-muted/60 text-muted-foreground flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11.5px]">
            <Briefcase className="h-3.5 w-3.5 shrink-0" />
            <span>
              Xách tay: <span className="text-foreground font-semibold">{flight.cabinBaggage || 'Không rõ'}</span>
            </span>
          </div>
          <div className="border-border bg-muted/60 text-muted-foreground flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11.5px]">
            <BaggageClaim className="h-3.5 w-3.5 shrink-0" />
            <span>
              Ký gửi: <span className="text-foreground font-semibold">{flight.checkedBaggage || 'Không có'}</span>
            </span>
          </div>
        </div>
      </div>

      {/* CỘT PHẢI: GIÁ TIỀN & ACTION */}
      <div className="border-border/60 bg-muted/35 flex flex-col items-center justify-center border-t p-4 sm:w-60 sm:border-t-0 sm:border-l sm:p-5">
        <div className="mb-1.5 flex flex-col items-center text-center">
          <span className="text-foreground text-[12.5px] font-bold tracking-wider uppercase">
            {flight.cabin || 'Phổ thông'}
          </span>
          {flight.fareOption && (
            <span className="bg-secondary text-secondary-foreground mt-0.5 inline-block rounded-full px-2 py-0.5 text-[11.5px] font-medium">
              Gói {flight.fareOption}
            </span>
          )}
        </div>

        {/* giá/người là số chính (bộ lọc max_price cũng so với giá/người); tổng ở dòng phụ khi > 1 khách */}
        <p className="text-primary text-xl font-bold tracking-tight tabular-nums sm:text-2xl">
          {formatPrice(pricePerPerson(flight.price, passengerCount), flight.currency)}
          <span className="text-muted-foreground ml-1 text-[12.5px] font-medium">/người</span>
        </p>
        {passengerCount > 1 && (
          <p className="text-muted-foreground mt-0.5 text-[11.5px] tabular-nums">
            Tổng {formatPrice(flight.price, flight.currency)} cho {passengerCount} khách
          </p>
        )}

        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onAskAI(
              `Phân tích ưu nhược điểm và hành lý của chuyến bay ${allFlightNumbers} (Hãng: ${
                flight.airlines?.join(', ') || 'N/A'
              }).`
            );
          }}
          className="border-primary/30 bg-card text-primary hover:bg-primary hover:text-primary-foreground focus-visible:ring-ring mt-4 flex w-full items-center justify-center gap-1.5 rounded-xl border px-3.5 py-2.5 text-[13px] font-semibold shadow-2xs transition-colors focus-visible:ring-2 focus-visible:outline-none"
        >
          <Sparkles className="h-3.5 w-3.5 shrink-0" />
          Hỏi AI chuyến này
        </button>
      </div>
    </div>
  );
};

export default FlightOfferCard;