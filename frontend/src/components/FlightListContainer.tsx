'use client';

import { useEffect, useState, useMemo } from 'react';
import FlightOfferCard from './FlightOfferCard';
import { FlightOffer } from '@/types/FlightOffer';
import { chatAPI } from '@/services/chatAPI';
import { Heart, Scale, Loader2, ListFilter, X, BadgePercent, ChevronDown, ChevronUp } from 'lucide-react';
import { FlightFilters, FlightSort, PromoCardItem } from '@/types/ChatMessage';
import { applyFlightFilters, hasActiveFilters } from '@/utils/flightFilters';
import { PanelFilterState, quickChips } from '@/utils/quickFilters';
import PromoCards from './chat-ui/PromoCards';

/** Hãng chatbot hỗ trợ (khớp backend core/constants.py::SUPPORTED_AIRLINES — đã gỡ Bamboo/QH). */
export const AIRLINE_TABS = [
  { id: 'VN', label: 'Vietnam Airlines' },
  { id: 'VJ', label: 'Vietjet Air' },
] as const;
export type AirlineTab = (typeof AIRLINE_TABS)[number]['id'];

const SORT_LABELS: Record<FlightSort, string> = {
  price_asc: 'giá thấp → cao',
  price_desc: 'giá cao → thấp',
  departure_time: 'cất cánh sớm nhất',
  arrival_time: 'hạ cánh sớm nhất',
  duration_asc: 'thời gian bay ngắn nhất',
};

type Props = {
  conversationId: string;
  searchId: string;
  activeTab: AirlineTab;
  /** bộ lọc / sắp xếp từ action apply_filters của chatbot */
  initialFilters?: FlightFilters | null;
  initialSort?: FlightSort | null;
  /** tổng số khách — max_price so với giá/người, thẻ vé hiện giá/người */
  passengers?: number;
  onClearFilters?: () => void;
  /** chip lọc nhanh đổi bộ lọc / sắp xếp (lọc client-side, ChatLayout giữ trạng thái) */
  onChangeFilters?: (state: PanelFilterState) => void;
  /** khuyến mãi khớp chặng của lượt tìm vé (SHOW_PROMO_CARD placement="flight_panel") */
  promos?: PromoCardItem[];
  onAskAI: (prompt: string) => void;
  onCompareComplete?: (botResponse: any) => void;
};

const FlightListContainer = ({
  conversationId,
  searchId,
  activeTab,
  initialFilters,
  initialSort,
  passengers = 1,
  onClearFilters,
  onChangeFilters,
  promos = [],
  onAskAI,
  onCompareComplete,
}: Props) => {
  const [promosOpen, setPromosOpen] = useState(false);
  const [allFlights, setAllFlights] = useState<FlightOffer[]>([]);
  const [loading, setLoading] = useState(true);
  const [isComparing, setIsComparing] = useState(false);
  const [isExpired, setIsExpired] = useState(false);
  const [selectedFlights, setSelectedFlights] = useState<string[]>([]);

  useEffect(() => {
    const fetchFlights = async () => {
      if (!searchId) return;
      try {
        setLoading(true);
        setIsExpired(false);
        const data = await chatAPI.getCachedFlights(searchId);
        setAllFlights(data.flights || []);
        setSelectedFlights([]);
      } catch (error: any) {
        if (error.response?.status === 410) {
          setIsExpired(true);
        } else {
          console.error('Lỗi lấy vé:', error);
        }
      } finally {
        setLoading(false);
      }
    };
    fetchFlights();
  }, [searchId]);

  const displayedFlights = useMemo(() => {
    if (!allFlights || allFlights.length === 0) return [];

    const inTab = allFlights.filter((flight) => {
      if (flight.airlines && flight.airlines.length > 0) {
        return flight.airlines.includes(activeTab);
      }
      const firstItinerary = flight.itineraries?.[0];
      const carrierCode =
        firstItinerary?.flightNumber?.substring(0, 2)?.toUpperCase() ||
        firstItinerary?.segmentDetails?.[0]?.carrierCode;
      return carrierCode === activeTab;
    });
    return applyFlightFilters(inTab, initialFilters, initialSort, passengers);
  }, [allFlights, activeTab, initialFilters, initialSort, passengers]);

  const filtersActive = hasActiveFilters(initialFilters, initialSort);
  // chip tính trên MỌI vé của lượt tìm (không chỉ tab đang xem): "Chỉ VN / Chỉ VJ" cần biết có cả 2 hãng
  const panelState: PanelFilterState = { filters: initialFilters || {}, sort: initialSort || null };
  const chips = quickChips(allFlights, panelState);
  const chipRow = chips.length ? (
    <div className="mb-2 flex flex-wrap gap-1.5">
      {chips.map((chip) => (
        <button
          key={chip.key}
          type="button"
          onClick={() => onChangeFilters?.(chip.toggle(panelState))}
          className={`focus-visible:ring-ring rounded-full border px-3 py-1 text-[12.5px] font-medium transition-colors focus-visible:ring-2 focus-visible:outline-none ${
            chip.active
              ? 'border-primary bg-primary text-primary-foreground'
              : 'border-border bg-card text-muted-foreground hover:border-primary/40 hover:text-foreground'
          }`}
        >
          {chip.label}
        </button>
      ))}
    </div>
  ) : null;
  const promoStrip = promos.length ? (
    <div className="border-border bg-secondary/70 mb-2 rounded-xl border">
      <button
        type="button"
        onClick={() => setPromosOpen(!promosOpen)}
        className="text-secondary-foreground flex w-full items-center justify-between px-3.5 py-2 text-[13px] font-medium"
      >
        <span className="flex items-center gap-2">
          <BadgePercent size={15} /> Có {promos.length} ưu đãi cho chặng này
        </span>
        {promosOpen ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
      </button>
      {promosOpen && (
        <div className="px-3 pb-3">
          <PromoCards promos={promos} />
        </div>
      )}
    </div>
  ) : null;
  const filterBar = filtersActive ? (
    <div className="border-border bg-card text-foreground mb-2 flex items-center justify-between gap-3 rounded-xl border px-3.5 py-2 text-[13px]">
      <span className="flex items-center gap-2">
        <ListFilter size={15} className="text-primary" strokeWidth={2.2} />
        <span>
          Đang áp bộ lọc của trợ lý{initialSort ? ` · sắp xếp ${SORT_LABELS[initialSort] ?? initialSort}` : ''}
        </span>
      </span>
      {onClearFilters && (
        <button
          type="button"
          onClick={onClearFilters}
          className="text-muted-foreground hover:bg-muted hover:text-foreground flex shrink-0 items-center gap-1 rounded-lg px-2 py-1 text-[12px] font-medium transition-colors"
        >
          <X size={13} strokeWidth={2.2} /> Bỏ lọc
        </button>
      )}
    </div>
  ) : null;

  const toggleFlightSelection = (flightId: string) => {
    setSelectedFlights((prev) => {
      if (prev.includes(flightId)) {
        return prev.filter((id) => id !== flightId);
      }
      if (prev.length >= 3) {
        alert('Chỉ được chọn tối đa 3 chuyến bay cùng lúc để so sánh!');
        return prev;
      }
      return [...prev, flightId];
    });
  };

  const handleCompare = () => {
    if (selectedFlights.length === 0) return;

    setIsComparing(true);
    
    const flightDetails = selectedFlights.map((id, index) => {
      const flight = allFlights.find((f) => (f.id || (f as any).offerId) === id);
      
      if (flight) {
        const firstItinerary = flight.itineraries?.[0];
        
        const flightNumber = firstItinerary?.flightNumber;
        const carrierCode = firstItinerary?.segmentDetails?.[0]?.carrierCode;
        const displayCode = flightNumber || carrierCode || 'Chuyến bay';
        
        return `${index + 1}. Vé ${displayCode} <!-- MÃ HỆ THỐNG: ${id} -->`;
      }
      
      return `- <!-- MÃ HỆ THỐNG: ${id} -->`;
    });

    const promptMessage = `Hãy phân tích chi tiết và so sánh ưu nhược điểm của các chuyến bay tôi vừa chọn dưới đây:\n\n${flightDetails.join('\n')}\n\n`;
    
    onAskAI(promptMessage);

    setSelectedFlights([]);
    setIsComparing(false);
  };

  const handleSave = async () => {
      if (selectedFlights.length === 0) return;
      
      try {
        await Promise.all(selectedFlights.map(async (id) => {
          const flight = allFlights.find((f) => (f.id || (f as any).offerId) === id);
          if (flight) {
            const firstItinerary = flight.itineraries?.[0];
            const flightNumber = firstItinerary?.flightNumber;
            
            if (flightNumber) {
              await chatAPI.saveFlight(conversationId, searchId, flightNumber);
            }
          }
        }));

        alert(`Đã lưu thành công ${selectedFlights.length} vé vào danh sách yêu thích!`);
        setSelectedFlights([]);
        
      } catch (error) {
        console.error('Lỗi khi lưu vé:', error);
        alert('Có lỗi xảy ra khi lưu vé, vui lòng thử lại.');
      }
    };

  if (loading) {
    return (
      <div className="space-y-3 py-2">
        {Array.from({ length: 4 }).map((_, idx) => (
          <div key={idx} className="border-border bg-card h-36 animate-pulse rounded-2xl border p-5" />
        ))}
      </div>
    );
  }

  if (isExpired) {
    return (
      <div className="flex h-full items-center justify-center p-4">
        <div className="border-border bg-card max-w-md rounded-2xl border p-6 text-center shadow-sm">
          <p className="text-foreground text-base font-semibold">Phiên tìm kiếm đã hết hạn</p>
          <p className="text-muted-foreground mt-1.5 text-[13px]">
            Giá vé có thể đã thay đổi. Vui lòng yêu cầu AI tìm kiếm lại.
          </p>
        </div>
      </div>
    );
  }

  if (displayedFlights.length === 0) {
    return (
      <div className="flex h-full flex-col">
        {promoStrip}
        {chipRow}
        {filterBar}
        <div className="flex flex-1 items-center justify-center p-4 text-center">
          <div className="border-border bg-card max-w-sm rounded-2xl border border-dashed p-8">
            <p className="text-foreground text-[14px] font-semibold">Không có chuyến bay</p>
            <p className="text-muted-foreground mt-1 text-[13px]">
              {filtersActive
                ? 'Không có vé của hãng này khớp bộ lọc hiện tại.'
                : 'Hãng bay này không có vé phù hợp với yêu cầu của bạn.'}
            </p>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="relative flex flex-col gap-2.5 pb-24">
      {promoStrip}
      {chipRow}
      {filterBar}
      {displayedFlights.map((flight, idx) => {
        const flightId = flight.id || `flight-${idx}`;
        const isSelected = selectedFlights.includes(flightId);

        return (
          <div
            key={flightId}
            className={`flex items-center gap-2.5 rounded-2xl border p-1.5 transition-colors ${
              isSelected
                ? 'border-primary bg-primary/5'
                : 'border-transparent bg-transparent'
            }`}
          >
            <div
              className="flex h-full cursor-pointer items-center justify-center pl-1.5"
              onClick={() => toggleFlightSelection(flightId)}
            >
              <input
                type="checkbox"
                className="accent-primary pointer-events-none h-4 w-4 cursor-pointer rounded"
                checked={isSelected}
                readOnly
              />
            </div>

            <div className="w-full min-w-0 flex-1 overflow-hidden">
              <FlightOfferCard flight={flight} passengers={passengers} onAskAI={onAskAI} />
            </div>
          </div>
        );
      })}

      {selectedFlights.length > 0 && (
        <div className="border-sidebar-border bg-sidebar text-sidebar-foreground fixed bottom-4 left-1/2 z-50 flex w-max max-w-[95vw] -translate-x-1/2 items-center gap-3 rounded-2xl border px-3.5 py-2.5 shadow-xl sm:gap-4 sm:px-5 sm:py-3">
          <div className="flex items-center gap-2.5">
            <span className="bg-sidebar-primary text-sidebar-primary-foreground flex h-7 w-7 items-center justify-center rounded-lg text-[13px] font-bold tabular-nums">
              {selectedFlights.length}
            </span>
            <span className="text-sidebar-foreground/90 text-[13px] font-medium whitespace-nowrap">
              vé được chọn
            </span>
          </div>

          <div className="bg-sidebar-border h-5 w-px" />

          <button
            type="button"
            onClick={(e) => {
              e.preventDefault();
              handleSave();
            }}
            className="text-sidebar-foreground/85 hover:bg-sidebar-accent hover:text-sidebar-accent-foreground flex items-center gap-1.5 rounded-xl px-2.5 py-1.5 text-[13px] font-medium whitespace-nowrap transition-colors"
          >
            <Heart size={16} strokeWidth={2.2} />
            <span className="hidden sm:inline">Lưu vé</span>
          </button>

          <button
            type="button"
            onClick={(e) => {
              e.preventDefault();
              handleCompare();
            }}
            disabled={isComparing}
            className="bg-sidebar-primary text-sidebar-primary-foreground hover:bg-accent flex items-center gap-1.5 rounded-xl px-4 py-2 text-[13px] font-semibold whitespace-nowrap transition-colors disabled:cursor-not-allowed disabled:opacity-60"
          >
            {isComparing ? (
              <Loader2 size={16} className="animate-spin" />
            ) : (
              <Scale size={16} strokeWidth={2.2} />
            )}
            <span>{isComparing ? 'Đang gửi…' : 'Phân tích so sánh'}</span>
          </button>
        </div>
      )}
    </div>
  );
};

export default FlightListContainer;