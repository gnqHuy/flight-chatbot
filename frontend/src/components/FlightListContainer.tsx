'use client';
/** Panel danh sách vé: tab theo hãng, chip lọc nhanh, bộ lọc / sắp xếp, chọn chuyến để so sánh. */

import { useEffect, useState, useMemo, useRef } from 'react';
import FlightOfferCard, { cityNameOf, formatFullDateVi } from './FlightOfferCard';
import { FlightOffer } from '@/types/FlightOffer';
import { chatAPI } from '@/services/chatAPI';
import { useAuth, AUTH_RESET_EVENT } from '@/context/AuthContext';
import { notify } from '@/lib/notify';
import {
  Heart,
  Scale,
  Loader2,
  X,
  BadgePercent,
  ChevronDown,
  ChevronUp,
  SlidersHorizontal,
  ArrowUpDown,
} from 'lucide-react';
import { FlightFilters, FlightSort, PromoCardItem } from '@/types/ChatMessage';
import { applyFlightFilters, durationMinutes, hasActiveFilters } from '@/utils/flightFilters';
import { PanelFilterState, TIME_WINDOWS, quickChips } from '@/utils/quickFilters';
import PromoCards from './chat-ui/PromoCards';
import CustomSelect from './ui/CustomSelect';

/** Hãng chatbot hỗ trợ (khớp backend core/constants.py::SUPPORTED_AIRLINES — đã gỡ Bamboo/QH). */
export const AIRLINE_TABS = [
  { id: 'VN', label: 'Vietnam Airlines' },
  { id: 'VJ', label: 'Vietjet Air' },
] as const;
export type AirlineTab = (typeof AIRLINE_TABS)[number]['id'];

export interface TripSummaryInfo {
  originIata: string;
  originCity: string | null;
  destIata: string;
  destCity: string | null;
  departureDateText: string | null;
  returnDateText: string | null;
  totalFlights: number;
  countByAirline: Record<AirlineTab, number>;
}

const SORT_OPTIONS: { value: FlightSort; label: string }[] = [
  { value: 'price_asc', label: 'Rẻ nhất' },
  { value: 'departure_time', label: 'Sớm nhất' },
  { value: 'duration_asc', label: 'Nhanh nhất' },
  { value: 'price_desc', label: 'Giá cao → thấp' },
  { value: 'arrival_time', label: 'Hạ cánh sớm nhất' },
];

const SORT_LABELS: Record<FlightSort, string> = {
  price_asc: 'Rẻ nhất',
  price_desc: 'Giá cao → thấp',
  departure_time: 'Sớm nhất',
  arrival_time: 'Hạ cánh sớm nhất',
  duration_asc: 'Nhanh nhất',
};

/** Bản sao bộ lọc đã bỏ các khoá chỉ định. */
function withoutFilterKeys(filters: FlightFilters, keys: (keyof FlightFilters)[]): FlightFilters {
  const next = { ...filters };
  for (const k of keys) delete next[k];
  return next;
}

/** Tổng thời gian bay của vé (phút). */
function flightTotalMinutes(flight: FlightOffer): number {
  const itineraries = flight.itineraries || [];
  if (!itineraries.length) return Number.MAX_SAFE_INTEGER;
  return itineraries.reduce((sum, it) => sum + durationMinutes(it.duration), 0);
}

/** Id của vé ĐẦU TIÊN có giá trị nhỏ nhất (giá trị null = thiếu dữ liệu, bỏ qua); không vé nào có dữ liệu → null. */
function firstMinimumId(flights: FlightOffer[], valueOf: (flight: FlightOffer) => number | null): string | null {
  let bestId: string | null = null;
  let bestValue = Number.POSITIVE_INFINITY;
  for (const flight of flights) {
    const value = valueOf(flight);
    if (value != null && value < bestValue) {
      bestValue = value;
      bestId = flight.id;
    }
  }
  return bestId;
}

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
  /** báo thông tin tóm tắt chặng bay & số lượng vé lên ChatLayout để hiển thị ở Trip Context Header */
  onTripSummaryChange?: (summary: TripSummaryInfo | null) => void;
  /** mở nhanh Drawer Vé đã lưu từ nút hành động trên toast thông báo */
  onOpenSavedFlights?: () => void;
};

/** Tải vé của phiên tìm kiếm, lọc / sắp xếp giống backend và hiển thị theo tab. */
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
  onTripSummaryChange,
  onOpenSavedFlights,
}: Props) => {
  const { user, sessionEpoch } = useAuth();
  const [promosOpen, setPromosOpen] = useState(false);
  const [filterPanelOpen, setFilterPanelOpen] = useState(false);
  const filterPopoverRef = useRef<HTMLDivElement>(null);

  const [allFlights, setAllFlights] = useState<FlightOffer[]>([]);
  const [loading, setLoading] = useState(true);
  const [isComparing, setIsComparing] = useState(false);
  const [isExpired, setIsExpired] = useState(false);
  const [selectedFlights, setSelectedFlights] = useState<string[]>([]);
  const [savedFlightNumbers, setSavedFlightNumbers] = useState<string[]>([]);

  useEffect(() => {
    const handleAuthReset = () => {
      setAllFlights([]);
      setSelectedFlights([]);
      setSavedFlightNumbers([]);
    };
    window.addEventListener(AUTH_RESET_EVENT, handleAuthReset);
    return () => window.removeEventListener(AUTH_RESET_EVENT, handleAuthReset);
  }, []);

  useEffect(() => {
    const fetchFlights = async () => {
      if (!searchId) {
        setAllFlights([]);
        setSelectedFlights([]);
        return;
      }
      try {
        setLoading(true);
        setIsExpired(false);
        const data = await chatAPI.getCachedFlights(searchId);
        const list = data.flights || [];
        setAllFlights(list);
        setSelectedFlights([]);
      } catch (error: any) {
        if (error.response?.status === 410 || error.response?.status === 404) {
          setIsExpired(true);
        } else {
          console.error('Lỗi lấy vé:', error);
          notify.error('Không tải được danh sách chuyến bay', {
            id: 'fetch-flights-error',
            description: 'Vui lòng kiểm tra kết nối mạng hoặc yêu cầu AI tìm kiếm lại.',
          });
        }
      } finally {
        setLoading(false);
      }
    };
    fetchFlights();
  }, [searchId, user?.id, sessionEpoch]);

  // Đồng bộ danh sách vé đã lưu để hiển thị trạng thái tim đỏ trên từng thẻ
  useEffect(() => {
    if (!conversationId) {
      setSavedFlightNumbers([]);
      return;
    }
    chatAPI
      .getSavedFlights(conversationId)
      .then((data) => {
        const nums = (data.flights || [])
          .map((f) => f.itineraries?.[0]?.flightNumber)
          .filter((n): n is string => Boolean(n));
        setSavedFlightNumbers(nums);
      })
      .catch(() => {
        setSavedFlightNumbers([]);
      });
  }, [conversationId, searchId, user?.id, sessionEpoch]);

  // Tính thông tin tóm tắt chặng bay (Trip Context Header) từ dữ liệu thật của lượt tìm kiếm
  useEffect(() => {
    if (!onTripSummaryChange) return;
    if (!allFlights.length) {
      onTripSummaryChange(null);
      return;
    }
    const sample = allFlights[0];
    const outbound = sample.itineraries?.[0];
    const inbound = sample.itineraries?.[1];
    const originIata = outbound?.departure?.iata || '';
    const destIata = outbound?.arrival?.iata || '';

    const countOf = (tab: AirlineTab) =>
      allFlights.filter((flight) => {
        if (flight.airlines && flight.airlines.length > 0) return flight.airlines.includes(tab);
        const code =
          flight.itineraries?.[0]?.flightNumber?.substring(0, 2)?.toUpperCase() ||
          flight.itineraries?.[0]?.segmentDetails?.[0]?.carrierCode;
        return code === tab;
      }).length;

    onTripSummaryChange({
      originIata,
      originCity: cityNameOf(originIata, outbound?.departure?.city),
      destIata,
      destCity: cityNameOf(destIata, outbound?.arrival?.city),
      departureDateText: formatFullDateVi(outbound?.departure?.at),
      returnDateText: inbound ? formatFullDateVi(inbound?.departure?.at) : null,
      totalFlights: allFlights.length,
      countByAirline: { VN: countOf('VN'), VJ: countOf('VJ') },
    });
  }, [allFlights, onTripSummaryChange]);

  useEffect(() => {
    if (!filterPanelOpen) return;
    const handleOutsideClick = (event: MouseEvent) => {
      if (filterPopoverRef.current && !filterPopoverRef.current.contains(event.target as Node)) {
        setFilterPanelOpen(false);
      }
    };
    document.addEventListener('mousedown', handleOutsideClick);
    return () => document.removeEventListener('mousedown', handleOutsideClick);
  }, [filterPanelOpen]);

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

  // Nhãn "Rẻ nhất" / "Nhanh nhất": mỗi nhãn đúng 1 vé, xét trên MỌI hãng khớp bộ lọc (không theo tab đang mở) — trước
  // đây mọi vé cùng giá / cùng thời gian bay thấp nhất trong tab đều có nhãn (vd 10 hạng vé của 1 chuyến cùng "Nhanh nhất").
  // Bằng nhau → lấy vé đứng trước theo thứ tự sắp xếp hiện tại. Vé thắng ở tab khác → tab này không có nhãn.
  const { cheapestId, fastestId } = useMemo(() => {
    const candidates = applyFlightFilters(allFlights, initialFilters, initialSort, passengers);
    if (candidates.length < 2) return { cheapestId: null, fastestId: null };
    return {
      cheapestId: firstMinimumId(candidates, (flight) => (flight.price > 0 ? flight.price : null)),
      fastestId: firstMinimumId(candidates, (flight) => {
        const minutes = flightTotalMinutes(flight);
        return minutes < Number.MAX_SAFE_INTEGER ? minutes : null;
      }),
    };
  }, [allFlights, initialFilters, initialSort, passengers]);

  const filtersActive = hasActiveFilters(initialFilters, initialSort);
  const currentFilters: FlightFilters = initialFilters || {};
  const panelState: PanelFilterState = { filters: currentFilters, sort: initialSort || null };

  // Lấy các chip từ quickChips nhưng chia nhóm rõ ràng cho Popover Bộ lọc (bỏ "Chỉ VN / Chỉ VJ" vì đã có Tab hãng bay ở trên)
  const allQuickChips = useMemo(() => quickChips(allFlights, panelState), [allFlights, panelState]);
  const stopChip = allQuickChips.find((c) => c.key === 'non_stop');
  const timeChips = allQuickChips.filter((c) => c.key.startsWith('time_'));

  // Danh sách các thẻ chip bộ lọc thực sự đang bật (hiển thị kèm dấu × ngay dưới thanh công cụ)
  const activeFilterTags = useMemo(() => {
    const tags: { key: string; label: string; onRemove: () => void }[] = [];

    if (currentFilters.non_stop) {
      tags.push({
        key: 'non_stop',
        label: 'Bay thẳng',
        onRemove: () => onChangeFilters?.({ ...panelState, filters: withoutFilterKeys(currentFilters, ['non_stop']) }),
      });
    }

    if (currentFilters.start_hour != null || currentFilters.end_hour != null) {
      const matchedWindow = TIME_WINDOWS.find(
        (w) => w.start === currentFilters.start_hour && w.end === currentFilters.end_hour
      );
      const timeLabel = matchedWindow
        ? `Khung giờ: ${matchedWindow.label} (${matchedWindow.start}h–${matchedWindow.end}h)`
        : `Giờ bay: ${currentFilters.start_hour ?? 0}h–${currentFilters.end_hour ?? 23}h`;
      tags.push({
        key: 'time_window',
        label: timeLabel,
        onRemove: () =>
          onChangeFilters?.({ ...panelState, filters: withoutFilterKeys(currentFilters, ['start_hour', 'end_hour']) }),
      });
    }

    if (currentFilters.max_price != null) {
      const formattedMax = new Intl.NumberFormat('vi-VN').format(currentFilters.max_price);
      tags.push({
        key: 'max_price',
        label: `≤ ${formattedMax} ₫/người`,
        onRemove: () => onChangeFilters?.({ ...panelState, filters: withoutFilterKeys(currentFilters, ['max_price']) }),
      });
    }

    if (currentFilters.preferred_airlines?.length) {
      tags.push({
        key: 'preferred_airlines',
        label: `Hãng: ${currentFilters.preferred_airlines.join(', ')}`,
        onRemove: () =>
          onChangeFilters?.({ ...panelState, filters: withoutFilterKeys(currentFilters, ['preferred_airlines']) }),
      });
    }

    if (currentFilters.excluded_airlines?.length) {
      tags.push({
        key: 'excluded_airlines',
        label: `Loại trừ: ${currentFilters.excluded_airlines.join(', ')}`,
        onRemove: () =>
          onChangeFilters?.({ ...panelState, filters: withoutFilterKeys(currentFilters, ['excluded_airlines']) }),
      });
    }

    if (currentFilters.travel_class) {
      tags.push({
        key: 'travel_class',
        label: `Hạng: ${currentFilters.travel_class}`,
        onRemove: () =>
          onChangeFilters?.({ ...panelState, filters: withoutFilterKeys(currentFilters, ['travel_class']) }),
      });
    }

    return tags;
  }, [currentFilters, onChangeFilters, panelState]);

  const activeFilterCount = activeFilterTags.length;

  const promoStrip = promos.length ? (
    <div className="border-border bg-secondary/70 mb-2.5 rounded-xl border">
      <button
        type="button"
        onClick={() => setPromosOpen(!promosOpen)}
        className="text-secondary-foreground flex w-full items-center justify-between px-3.5 py-1.5 text-[13px] font-medium"
      >
        <span className="flex items-center gap-2">
          <BadgePercent size={15} /> Có {promos.length} ưu đãi cho chặng này
        </span>
        {promosOpen ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
      </button>
      {promosOpen && (
        <div className="px-2.5 pb-1.5">
          <PromoCards promos={promos} compact />
        </div>
      )}
    </div>
  ) : null;

  const hasFilterOptions = Boolean(stopChip || timeChips.length > 0);

  const otaToolbar =
    allFlights.length > 1 || filtersActive ? (
      <div className="mb-3 space-y-2">
        {/* Thanh công cụ chính: Trái = Custom Dropdown Sắp xếp, Phải = Nút mở Popover Bộ lọc */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CustomSelect<FlightSort | ''>
            value={initialSort || ''}
            onChange={(val) => {
              const nextSort = (val || null) as FlightSort | null;
              onChangeFilters?.({ ...panelState, sort: nextSort });
            }}
            options={[{ value: '', label: 'Mặc định' }, ...SORT_OPTIONS]}
            icon={<ArrowUpDown size={13.5} />}
            prefix="Sắp xếp:"
            ariaLabel="Sắp xếp chuyến bay"
            rounded="xl"
            menuMinWidth="min-w-[190px]"
          />

          <div className="relative" ref={filterPopoverRef}>
            <button
              type="button"
              onClick={() => setFilterPanelOpen((prev) => !prev)}
              aria-expanded={filterPanelOpen}
              className={`focus-visible:border-primary/60 focus-visible:ring-primary/20 inline-flex items-center gap-2 rounded-xl border px-3 py-1.5 text-[13px] font-medium shadow-2xs transition-colors focus-visible:ring-2 focus-visible:outline-none ${
                filterPanelOpen || activeFilterCount > 0
                  ? 'border-primary/60 bg-primary/8 text-primary font-semibold'
                  : 'border-border/80 bg-card text-foreground hover:border-foreground/25 hover:bg-muted/40'
              }`}
            >
              <SlidersHorizontal size={13.5} />
              <span>Bộ lọc</span>
              {activeFilterCount > 0 && (
                <span className="bg-primary text-primary-foreground flex size-4.5 items-center justify-center rounded-full text-[11px] font-bold tabular-nums">
                  {activeFilterCount}
                </span>
              )}
              <ChevronDown size={13.5} className={`transition-transform duration-150 ${filterPanelOpen ? 'rotate-180' : ''}`} />
            </button>

            {filterPanelOpen && (
              <div className="border-border/70 bg-popover text-popover-foreground absolute right-0 z-30 mt-1.5 w-72 space-y-3.5 rounded-2xl border p-4 shadow-lg">
                <div className="flex items-center justify-between">
                  <span className="text-foreground text-[13px] font-semibold">Lọc chuyến bay</span>
                  {activeFilterCount > 0 && (
                    <button
                      type="button"
                      onClick={() => onChangeFilters?.({ filters: {}, sort: initialSort || null })}
                      className="text-primary text-[12px] font-medium hover:underline"
                    >
                      Đặt lại
                    </button>
                  )}
                </div>

                {!hasFilterOptions ? (
                  <p className="text-muted-foreground text-[12px]">
                    Các chuyến bay hiện tại có cùng số điểm dừng và khung giờ.
                  </p>
                ) : (
                  <>
                    {stopChip && (
                      <div className="space-y-1.5">
                        <p className="text-muted-foreground text-[11.5px] font-semibold tracking-wider uppercase">
                          Điểm dừng
                        </p>
                        <div className="flex flex-wrap gap-1.5">
                          <button
                            type="button"
                            onClick={() => onChangeFilters?.(stopChip.toggle(panelState))}
                            className={`rounded-lg border px-3 py-1.5 text-[12.5px] font-medium transition-colors ${
                              stopChip.active
                                ? 'border-primary bg-primary text-primary-foreground'
                                : 'border-border bg-card text-foreground hover:bg-muted'
                            }`}
                          >
                            {stopChip.label}
                          </button>
                        </div>
                      </div>
                    )}

                    {timeChips.length > 0 && (
                      <div className="space-y-1.5">
                        <p className="text-muted-foreground text-[11.5px] font-semibold tracking-wider uppercase">
                          Khung giờ cất cánh
                        </p>
                        <div className="grid grid-cols-3 gap-1.5">
                          {timeChips.map((chip) => {
                            const win = TIME_WINDOWS.find((w) => `time_${w.key}` === chip.key);
                            return (
                              <button
                                key={chip.key}
                                type="button"
                                onClick={() => onChangeFilters?.(chip.toggle(panelState))}
                                className={`flex flex-col items-center rounded-lg border px-2 py-1.5 text-center transition-colors ${
                                  chip.active
                                    ? 'border-primary bg-primary text-primary-foreground'
                                    : 'border-border bg-card text-foreground hover:bg-muted'
                                }`}
                              >
                                <span className="text-[12.5px] font-semibold">{chip.label}</span>
                                {win && (
                                  <span
                                    className={`text-[10.5px] tabular-nums ${
                                      chip.active ? 'text-primary-foreground/80' : 'text-muted-foreground'
                                    }`}
                                  >
                                    {win.start}h–{win.end}h
                                  </span>
                                )}
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    )}
                  </>
                )}
              </div>
            )}
          </div>
        </div>

        {/* Dải chip nhỏ có dấu × chỉ xuất hiện khi thực sự có bộ lọc hoặc sắp xếp đang áp dụng */}
        {(activeFilterTags.length > 0 || initialSort) && (
          <div className="flex flex-wrap items-center gap-1.5">
            {initialSort && (
              <span className="border-border bg-card text-foreground inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[12px] font-medium">
                <span>Sắp xếp: {SORT_LABELS[initialSort] ?? initialSort}</span>
                <button
                  type="button"
                  onClick={() => onChangeFilters?.({ ...panelState, sort: null })}
                  className="text-muted-foreground hover:text-foreground rounded-full p-0.5"
                  aria-label="Bỏ sắp xếp"
                >
                  <X size={12} />
                </button>
              </span>
            )}
            {activeFilterTags.map((tag) => (
              <span
                key={tag.key}
                className="border-primary/30 bg-secondary text-secondary-foreground inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[12px] font-medium"
              >
                <span>{tag.label}</span>
                <button
                  type="button"
                  onClick={tag.onRemove}
                  className="text-secondary-foreground/70 hover:text-secondary-foreground rounded-full p-0.5"
                  aria-label={`Bỏ lọc ${tag.label}`}
                >
                  <X size={12} />
                </button>
              </span>
            ))}
            {onClearFilters && (
              <button
                type="button"
                onClick={onClearFilters}
                className="text-muted-foreground hover:text-primary ml-1 text-[12px] font-medium underline underline-offset-2"
              >
                Xóa lọc
              </button>
            )}
          </div>
        )}
      </div>
    ) : null;

  const toggleFlightSelection = (flightId: string) => {
    setSelectedFlights((prev) => {
      if (prev.includes(flightId)) {
        return prev.filter((id) => id !== flightId);
      }
      if (prev.length >= 3) {
        notify.warning('Chỉ được chọn tối đa 3 chuyến bay cùng lúc để so sánh', {
          id: 'max-compare-limit',
          description: 'Bỏ chọn 1 chuyến bay hiện tại nếu bạn muốn chọn chuyến khác.',
        });
        return prev;
      }
      return [...prev, flightId];
    });
  };

  const handleSingleSave = async (flight: FlightOffer) => {
    const flightNumber = flight.itineraries?.[0]?.flightNumber;
    if (!flightNumber) return;
    try {
      await chatAPI.saveFlight(conversationId, searchId, flightNumber);
      setSavedFlightNumbers((prev) => (prev.includes(flightNumber) ? prev : [...prev, flightNumber]));
      notify.success(`Đã lưu chuyến bay ${flightNumber}`, {
        id: `save-flight-${flightNumber}`,
        action: onOpenSavedFlights
          ? {
              label: 'Xem vé đã lưu',
              onClick: onOpenSavedFlights,
            }
          : undefined,
      });
    } catch (error) {
      console.error('Lỗi khi lưu vé:', error);
      notify.error('Không thể lưu chuyến bay', {
        id: 'save-flight-error',
        description: 'Vui lòng thử lại sau ít phút.',
      });
    }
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
      const newlySaved: string[] = [];
      await Promise.all(
        selectedFlights.map(async (id) => {
          const flight = allFlights.find((f) => (f.id || (f as any).offerId) === id);
          if (flight) {
            const firstItinerary = flight.itineraries?.[0];
            const flightNumber = firstItinerary?.flightNumber;

            if (flightNumber) {
              await chatAPI.saveFlight(conversationId, searchId, flightNumber);
              newlySaved.push(flightNumber);
            }
          }
        })
      );

      setSavedFlightNumbers((prev) => [...new Set([...prev, ...newlySaved])]);
      const titleText =
        newlySaved.length === 1
          ? `Đã lưu chuyến bay ${newlySaved[0]}`
          : `Đã lưu ${selectedFlights.length} chuyến bay vào danh sách yêu thích`;
      notify.success(titleText, {
        id: 'save-selected-flights',
        action: onOpenSavedFlights
          ? {
              label: 'Xem vé đã lưu',
              onClick: onOpenSavedFlights,
            }
          : undefined,
      });
      setSelectedFlights([]);
    } catch (error) {
      console.error('Lỗi khi lưu vé:', error);
      notify.error('Không thể lưu các chuyến bay đã chọn', {
        id: 'save-selected-flights-error',
        description: 'Vui lòng thử lại sau ít phút.',
      });
    }
  };

  if (loading) {
    return (
      <div className="space-y-3.5 py-2">
        {Array.from({ length: 4 }).map((_, idx) => (
          <div key={idx} className="border-border bg-card h-40 animate-pulse rounded-2xl border p-5" />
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
        {otaToolbar}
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
      {otaToolbar}
      {displayedFlights.map((flight, idx) => {
        const flightId = flight.id || `flight-${idx}`;
        const isSelected = selectedFlights.includes(flightId);
        const fNum = flight.itineraries?.[0]?.flightNumber || '';
        const isCheapest = cheapestId != null && flight.id === cheapestId;
        const isFastest = fastestId != null && flight.id === fastestId;

        return (
          <FlightOfferCard
            key={flightId}
            flight={flight}
            passengers={passengers}
            onAskAI={onAskAI}
            selected={isSelected}
            onToggleSelect={() => toggleFlightSelection(flightId)}
            isCheapest={isCheapest}
            isFastest={isFastest}
            isSaved={ Boolean(fNum && savedFlightNumbers.includes(fNum)) }
            onToggleSave={() => handleSingleSave(flight)}
          />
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