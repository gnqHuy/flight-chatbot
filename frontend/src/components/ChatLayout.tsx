'use client';
/** Bố cục trang chat: cửa sổ chat, panel danh sách vé và panel vé đã lưu, đồng bộ bộ lọc với backend. */

import { useState, useEffect, useCallback, useRef } from 'react';
import { useRouter } from 'next/navigation';
import ChatWindow from './ChatWindow';
import FlightListContainer, { AIRLINE_TABS, AirlineTab, TripSummaryInfo } from './FlightListContainer';
import { X, Ticket, Heart, Plane, CalendarDays, Users } from 'lucide-react';
import SavedFlightsPanel from './SavedFlightsPanel';
import { useAuth, AUTH_RESET_EVENT, NEW_CHAT_EVENT } from '@/context/AuthContext';
import {
  ActiveFilters,
  ApplyFiltersPayload,
  FlightFilters,
  FlightListPayload,
  FlightSort,
  PromoCardItem,
  ShowPromoCardPayload,
} from '@/types/ChatMessage';
import { PanelFilterState } from '@/utils/quickFilters';

const TAB_IDS = AIRLINE_TABS.map((tab) => tab.id as string);

/** Bộ lọc panel → active_filters gửi backend (travel_class là thông số tìm vé, không phải bộ lọc panel). */
function toActiveFilters(filters: FlightFilters | null, sort: FlightSort | null): ActiveFilters {
  const panelOnly: FlightFilters = { ...(filters || {}) };
  delete panelOnly.travel_class;
  return { ...panelOnly, ...(sort ? { sort_preference: sort } : {}) };
}


type Props = {
  conversationId?: string;
};

/** Giữ hội thoại đang mở, trạng thái panel vé và bộ lọc; nối ChatWindow với FlightListContainer. */
export default function ChatLayout({ conversationId = '' }: Props) {
  const router = useRouter();
  const { user, sessionEpoch } = useAuth();

  // activeConversationId có thể đến từ URL (/chat/[id]) hoặc được khởi tạo tự động khi khách gõ tin nhắn đầu tiên tại /chat
  const [activeConversationId, setActiveConversationId] = useState<string>(conversationId);
  const lastInPlaceCreatedIdRef = useRef<string | null>(null);
  const [isWorkspaceOpen, setIsWorkspaceOpen] = useState(false);
  const [currentSearchId, setCurrentSearchId] = useState<string | null>(null);

  const [activeTab, setActiveTab] = useState<AirlineTab>('VN');
  const [externalTrigger, setExternalTrigger] = useState<string>('');
  // bộ lọc / sắp xếp chatbot gửi trong action apply_filters (áp phía client lên danh sách vé của search_id)
  const [activeFilters, setActiveFilters] = useState<FlightFilters | null>(null);
  const [activeSort, setActiveSort] = useState<FlightSort | null>(null);
  // tổng số khách của lượt tìm (payload flight_list / apply_filters) — lọc max_price theo giá/người, thẻ hiện giá/người
  const [passengers, setPassengers] = useState(1);

  const [isCartOpen, setIsCartOpen] = useState(false);
  // dải ưu đãi đầu panel vé (SHOW_PROMO_CARD placement="flight_panel" của lượt tìm vé)
  const [panelPromos, setPanelPromos] = useState<PromoCardItem[]>([]);
  const [tripSummary, setTripSummary] = useState<TripSummaryInfo | null>(null);

  /** Dọn sạch toàn bộ state panel chuyến bay, bộ lọc, ưu đãi và giỏ vé đã lưu. */
  const resetWorkspaceState = useCallback(() => {
    setIsWorkspaceOpen(false);
    setCurrentSearchId(null);
    setActiveFilters(null);
    setActiveSort(null);
    setPassengers(1);
    setPanelPromos([]);
    setTripSummary(null);
    setIsCartOpen(false);
    setExternalTrigger('');
  }, []);

  // Khi chuyển sang một conversationId khác trên URL (hoặc về /chat rỗng), đồng bộ và dọn panel cũ
  // (Nếu chỉ là URL vừa được router.replace từ /chat sang /chat/[new_id] của chính hội thoại vừa tạo thì giữ nguyên panel đang mở)
  useEffect(() => {
    setActiveConversationId(conversationId);
    if (conversationId && lastInPlaceCreatedIdRef.current === conversationId) {
      lastInPlaceCreatedIdRef.current = null;
      return;
    }
    resetWorkspaceState();
  }, [conversationId, resetWorkspaceState]);

  // Khi đăng xuất / đổi tài khoản / bấm "Cuộc trò chuyện mới" → xóa sạch mọi state của phiên cũ
  useEffect(() => {
    const handleResetToNewChat = () => {
      lastInPlaceCreatedIdRef.current = null;
      setActiveConversationId('');
      resetWorkspaceState();
    };
    window.addEventListener(AUTH_RESET_EVENT, handleResetToNewChat);
    window.addEventListener(NEW_CHAT_EVENT, handleResetToNewChat);
    return () => {
      window.removeEventListener(AUTH_RESET_EVENT, handleResetToNewChat);
      window.removeEventListener(NEW_CHAT_EVENT, handleResetToNewChat);
    };
  }, [resetWorkspaceState]);

  // Khi sessionEpoch hoặc user?.id thay đổi (ví dụ vừa logout), nếu chưa có tìm kiếm mới thì dọn sạch workspace
  useEffect(() => {
    if (sessionEpoch > 0) {
      resetWorkspaceState();
      if (!conversationId) {
        setActiveConversationId('');
      }
    }
  }, [sessionEpoch, user?.id, conversationId, resetWorkspaceState]);

  const handleInvalidConversation = useCallback(() => {
    setActiveConversationId('');
    resetWorkspaceState();
    router.replace('/chat');
  }, [resetWorkspaceState, router]);

  /** Lọc đúng 1 hãng (chip "Chỉ VJ" / chatbot "chỉ Vietjet") → chuyển sang tab hãng đó để thấy ngay kết quả. */
  const showAirlineTabOf = (filters: FlightFilters | null | undefined) => {
    const only = filters?.preferred_airlines;
    if (only?.length === 1 && TAB_IDS.includes(only[0])) setActiveTab(only[0] as AirlineTab);
  };

  const applyPanelFilters = (filters: FlightFilters | null | undefined, sort: FlightSort | null | undefined) => {
    setActiveFilters(filters && Object.keys(filters).length ? filters : null);
    setActiveSort(sort || null);
    showAirlineTabOf(filters);
  };

  const handleActionDetected = (action: any) => {
    if (!action) return;
    const type = String(action.type).toLowerCase();

    if (type === 'flight_list') {
      const payload = action.payload as FlightListPayload | undefined;
      if (payload?.search_id) {
        setCurrentSearchId(payload.search_id);
        // danh sách vé mới: bộ lọc = bộ lọc đang có trong state lúc tìm (không có → bỏ lọc cũ); ưu đãi cũ bỏ
        applyPanelFilters(payload.filters, payload.sort);
        setPassengers(payload.passengers || 1);
        setPanelPromos([]);
        setIsWorkspaceOpen(true);
      }
    }

    if (type === 'apply_filters') {
      const payload = action.payload as ApplyFiltersPayload | undefined;
      if (payload?.search_id) {
        setCurrentSearchId(payload.search_id);
        applyPanelFilters(payload.filters, payload.sort);
        if (payload.passengers) setPassengers(payload.passengers);   // tin nhắn cũ không có → giữ số của flight_list
        setIsWorkspaceOpen(true);
      }
    }

    if (type === 'show_promo_card') {
      const payload = action.payload as ShowPromoCardPayload | undefined;
      if (payload?.placement === 'flight_panel') setPanelPromos(payload.promos || []);
    }
  };

  /** Chip lọc nhanh trên panel — lọc client-side; tin nhắn sau sẽ gửi bộ lọc này cho backend (active_filters). */
  const handlePanelFilters = (state: PanelFilterState) => applyPanelFilters(state.filters, state.sort);

  const handlePromptClick = (promptText: string) => {
    setExternalTrigger(`${promptText} `);
  };

  const handleCompareComplete = (botResponse: any) => {
    console.log('Đã so sánh xong, response từ Backend:', botResponse);
  };

  return (
    <div className="bg-background text-foreground relative flex h-screen w-full overflow-hidden">
      <div
        className={`absolute top-4 z-20 flex items-center gap-2.5 sm:top-5 ${
          isWorkspaceOpen ? 'right-16 sm:right-20' : 'right-4 sm:right-6'
        }`}
      >
        {/* NÚT MỞ DANH SÁCH VÉ (Chỉ hiện khi Workspace đang đóng và đã có vé) */}
        {!isWorkspaceOpen && currentSearchId && (
          <button
            type="button"
            onClick={() => setIsWorkspaceOpen(true)}
            title="Danh sách vé"
            aria-label="Danh sách vé"
            className="border-border bg-card text-primary hover:border-primary/40 hover:bg-muted focus-visible:ring-ring flex h-9 w-9 items-center justify-center rounded-full border shadow-sm transition-colors focus-visible:ring-2 focus-visible:outline-none sm:h-10 sm:w-10"
          >
            <Ticket size={18} strokeWidth={2.2} />
          </button>
        )}

        {/* NÚT MỞ GIỎ HÀNG (LUÔN HIỆN) */}
        <button
          type="button"
          onClick={() => setIsCartOpen(true)}
          title="Xem vé đã lưu"
          aria-label="Xem vé đã lưu"
          className="border-border bg-card text-primary hover:border-primary/40 hover:bg-muted focus-visible:ring-ring flex h-9 w-9 items-center justify-center rounded-full border shadow-sm transition-colors focus-visible:ring-2 focus-visible:outline-none sm:h-10 sm:w-10"
        >
          <Heart size={18} strokeWidth={2.2} />
        </button>
      </div>

      {/* KHUNG CHAT (Bên trái) */}
      <div
        className={`relative h-full min-w-0 transition-all duration-300 ease-out ${
          isWorkspaceOpen ? 'border-border z-10 w-full flex-1 border-r lg:w-[50%]' : 'mx-auto w-full'
        }`}
      >
        <ChatWindow
          key={`${sessionEpoch}-${user?.id || 'guest'}`}
          isWorkspaceOpen={isWorkspaceOpen}
          conversationId={activeConversationId}
          onConversationCreated={(newId) => {
            lastInPlaceCreatedIdRef.current = newId;
            setActiveConversationId(newId);
          }}
          onInvalidConversation={handleInvalidConversation}
          onActionDetected={handleActionDetected}
          externalInputTrigger={externalTrigger}
          activeFilters={currentSearchId ? toActiveFilters(activeFilters, activeSort) : null}
        />
      </div>

      {/* KHUNG WORKSPACE - DANH SÁCH VÉ (Bên phải; nới rộng ~48% / min-w-[560px] trên desktop rộng để thẻ vé có khoảng thở ngang) */}
      <div
        className={`bg-muted/40 flex h-full flex-col transition-all duration-300 ease-out ${
          isWorkspaceOpen
            ? 'fixed inset-0 z-30 w-full translate-x-0 opacity-100 lg:static lg:z-auto lg:w-[50%] xl:w-[48%] xl:min-w-[560px]'
            : 'pointer-events-none w-0 translate-x-full overflow-hidden opacity-0'
        }`}
      >
        {isWorkspaceOpen && currentSearchId && (
          <div className="flex h-full w-full flex-col p-4 sm:p-6">
            {/* Header, Trip Context Header & Tabs Hãng Bay */}
            <div className="mb-3.5 shrink-0">
              <div className="mb-2.5 flex items-center justify-between gap-2">
                <h2 className="text-foreground text-lg font-semibold tracking-tight sm:text-xl">
                  Danh sách chuyến bay
                </h2>

                {/* NÚT ĐÓNG (X) */}
                <button
                  type="button"
                  onClick={() => setIsWorkspaceOpen(false)}
                  className="border-border bg-card text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:ring-ring rounded-full border p-2 transition-colors focus-visible:ring-2 focus-visible:outline-none"
                  title="Đóng danh sách vé"
                  aria-label="Đóng danh sách vé"
                >
                  <X size={18} strokeWidth={2.2} />
                </button>
              </div>

              {/* Thanh thông tin chung (Trip Context Header) dùng màu nhấn thứ 2 Deep Teal */}
              {tripSummary && tripSummary.originIata && tripSummary.destIata && (
                <div className="border-teal-border/60 bg-teal-soft/70 text-foreground mb-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5 rounded-xl border px-3.5 py-2.5 text-[12.5px]">
                  <div className="flex items-center gap-2 font-semibold">
                    <Plane size={14} className="text-teal shrink-0" />
                    <span>
                      {tripSummary.originCity
                        ? `${tripSummary.originCity} (${tripSummary.originIata})`
                        : tripSummary.originIata}{' '}
                      →{' '}
                      {tripSummary.destCity
                        ? `${tripSummary.destCity} (${tripSummary.destIata})`
                        : tripSummary.destIata}
                    </span>
                  </div>

                  <div className="text-muted-foreground flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] tabular-nums">
                    {tripSummary.departureDateText && (
                      <span className="text-foreground/85 inline-flex items-center gap-1 font-medium">
                        <CalendarDays size={13} className="text-teal shrink-0" />
                        <span>{tripSummary.departureDateText}</span>
                        {tripSummary.returnDateText && <span> · Về: {tripSummary.returnDateText}</span>}
                      </span>
                    )}
                    {passengers > 0 && (
                      <span className="inline-flex items-center gap-1">
                        <Users size={13} className="text-teal shrink-0" />
                        <span>{passengers} khách</span>
                      </span>
                    )}
                    <span className="bg-teal-soft text-teal rounded-full border-0 px-2.5 py-0.5 text-[11.5px] font-semibold">
                      {tripSummary.totalFlights} chuyến
                    </span>
                  </div>
                </div>
              )}

              {/* Tabs Hãng Bay (bỏ shadow thừa trên active tab underline) */}
              <div className="border-border/70 flex space-x-1.5 border-b">
                {AIRLINE_TABS.map((tab) => {
                  const count = tripSummary?.countByAirline?.[tab.id];
                  return (
                    <button
                      key={tab.id}
                      type="button"
                      onClick={() => setActiveTab(tab.id)}
                      className={`focus-visible:ring-primary/20 inline-flex items-center gap-2 rounded-t-xl px-4 py-2 text-[13px] font-semibold shadow-none transition-colors focus-visible:ring-2 focus-visible:outline-none sm:px-5 sm:py-2.5 sm:text-sm ${
                        activeTab === tab.id
                          ? 'border-primary bg-card text-primary border-b-2'
                          : 'text-muted-foreground hover:bg-muted/60 hover:text-foreground'
                      }`}
                    >
                      <span>{tab.label}</span>
                      {count != null && (
                        <span
                          className={`rounded-full border-0 px-1.5 py-0.5 text-[11px] tabular-nums shadow-none ${
                            activeTab === tab.id
                              ? 'bg-primary/10 text-primary font-bold'
                              : 'bg-muted/80 text-muted-foreground font-medium'
                          }`}
                        >
                          {count}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto pr-1">
              <FlightListContainer
                key={`${sessionEpoch}-${currentSearchId}`}
                conversationId={activeConversationId}
                searchId={currentSearchId}
                activeTab={activeTab}
                initialFilters={activeFilters}
                initialSort={activeSort}
                passengers={passengers}
                onClearFilters={() => applyPanelFilters(null, null)}
                onChangeFilters={handlePanelFilters}
                promos={panelPromos}
                onAskAI={handlePromptClick}
                onCompareComplete={handleCompareComplete}
                onTripSummaryChange={setTripSummary}
                onOpenSavedFlights={() => setIsCartOpen(true)}
              />
            </div>
          </div>
        )}
      </div>

      <SavedFlightsPanel
        key={`${sessionEpoch}-${user?.id || 'guest'}-${activeConversationId}`}
        isOpen={isCartOpen}
        onClose={() => setIsCartOpen(false)}
        conversationId={activeConversationId}
        onAskAI={handlePromptClick}
      />
    </div>
  );
}