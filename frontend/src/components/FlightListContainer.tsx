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
          className={`rounded-full border px-3 py-1 text-[13px] font-medium transition-colors ${
            chip.active ? 'border-primary bg-primary text-white' : 'border-slate-200 bg-white text-slate-600 hover:border-primary/50'
          }`}
        >
          {chip.label}
        </button>
      ))}
    </div>
  ) : null;
  const promoStrip = promos.length ? (
    <div className="mb-2 rounded-xl border border-amber-200 bg-amber-50">
      <button
        type="button"
        onClick={() => setPromosOpen(!promosOpen)}
        className="flex w-full items-center justify-between px-3 py-2 text-sm font-medium text-amber-800"
      >
        <span className="flex items-center gap-2">
          <BadgePercent size={16} /> Có {promos.length} ưu đãi cho chặng này
        </span>
        {promosOpen ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
      </button>
      {promosOpen && (
        <div className="px-3 pb-3">
          <PromoCards promos={promos} />
        </div>
      )}
    </div>
  ) : null;
  const filterBar = filtersActive ? (
    <div className="mb-2 flex items-center justify-between gap-3 rounded-xl border border-indigo-100 bg-indigo-50 px-3 py-2 text-sm text-indigo-700">
      <span className="flex items-center gap-2">
        <ListFilter size={16} strokeWidth={2.5} />
        Đang áp bộ lọc của trợ lý{initialSort ? ` · sắp xếp ${SORT_LABELS[initialSort] ?? initialSort}` : ''}
      </span>
      {onClearFilters && (
        <button
          type="button"
          onClick={onClearFilters}
          className="flex items-center gap-1 rounded-lg px-2 py-1 font-medium hover:bg-indigo-100"
        >
          <X size={14} strokeWidth={2.5} /> Bỏ lọc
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
      <div className="flex h-full flex-col items-center justify-center space-y-4">
        <div className="h-10 w-10 animate-spin rounded-full border-4 border-blue-200 border-t-blue-600"></div>
        <p className="animate-pulse text-sm font-medium text-slate-500">
          Đang tải chuyến bay...
        </p>
      </div>
    );
  }

  if (isExpired) {
    return (
      <div className="flex h-full items-center justify-center">
        <div className="max-w-md rounded-2xl border border-amber-200 bg-amber-50 p-6 text-center">
          <p className="text-lg font-bold text-amber-800">⏳ Phiên tìm kiếm đã hết hạn</p>
          <p className="mt-2 text-sm text-amber-700">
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
        <div className="flex flex-1 items-center justify-center text-center">
          <div className="rounded-2xl border border-slate-100 bg-white p-8 shadow-sm">
            <span className="text-4xl">📭</span>
            <p className="mt-4 font-semibold text-slate-700">Không có chuyến bay</p>
            <p className="mt-1 text-sm text-slate-500">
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
    <div className="relative flex flex-col gap-2 pb-24">
      {promoStrip}
      {chipRow}
      {filterBar}
      {displayedFlights.map((flight, idx) => {
        const flightId = flight.id || `flight-${idx}`;
        const isSelected = selectedFlights.includes(flightId);

        return (
          <div
            key={flightId}
            className={`flex items-center gap-3 rounded-xl border p-2 transition-all duration-200 ${
              isSelected
                ? 'border-blue-400 bg-blue-50 shadow-sm'
                : 'border-transparent bg-transparent hover:bg-slate-50'
            }`}
          >
            <div
              className="flex h-full cursor-pointer items-center justify-center pl-2"
              onClick={() => toggleFlightSelection(flightId)}
            >
              <input
                type="checkbox"
                className="pointer-events-none h-5 w-5 cursor-pointer rounded border-gray-300 text-blue-600 focus:ring-blue-500"
                checked={isSelected}
                readOnly
              />
            </div>

            <div className="w-full flex-1 overflow-hidden">
              <FlightOfferCard flight={flight} passengers={passengers} onAskAI={onAskAI} />
            </div>
          </div>
        );
      })}

      {selectedFlights.length > 0 && (
        <div className="animate-fade-in-up fixed bottom-4 left-1/2 z-50 flex w-max -translate-x-1/2 items-center gap-4 sm:gap-5 rounded-2xl bg-[#1e293b] px-4 sm:px-5 py-3 shadow-2xl ring-1 ring-white/10">
          
          <div className="flex items-center gap-3">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-blue-600 text-sm font-bold text-white shadow-sm">
              {selectedFlights.length}
            </span>
            <span className="whitespace-nowrap text-sm font-medium text-slate-200">
              vé được chọn
            </span>
          </div>

          <div className="h-6 w-px bg-slate-700"></div>

          <button
            type="button"
            onClick={(e) => {
              e.preventDefault();
              handleSave();
            }}
            className="group flex items-center gap-2 whitespace-nowrap rounded-lg px-2 py-1.5 text-sm font-medium text-slate-300 transition-colors hover:bg-slate-700 hover:text-white"
          >
            <Heart size={18} strokeWidth={2.5} className="transition-transform group-hover:scale-110" />
            <span className="hidden sm:inline">Lưu vé</span>
          </button>

          <button
            type="button"
            onClick={(e) => {
              e.preventDefault();
              handleCompare();
            }}
            disabled={isComparing}
            className={`flex items-center gap-2 whitespace-nowrap rounded-xl px-5 py-2.5 text-sm font-bold text-white shadow-md transition-all duration-200 ${
              isComparing 
                ? 'cursor-not-allowed bg-slate-600' 
                : 'bg-blue-600 hover:-translate-y-0.5 hover:bg-blue-500 hover:shadow-blue-500/30'
            }`}
          >
            {isComparing ? (
              <Loader2 size={18} className="animate-spin" />
            ) : (
              <Scale size={18} strokeWidth={2.5} />
            )}
            <span>{isComparing ? 'Đang gửi...' : 'Phân tích so sánh'}</span>
          </button>
        </div>
      )}
    </div>
  );
};

export default FlightListContainer;