'use client';

import { useState } from 'react';
import ChatWindow from './ChatWindow';
import FlightListContainer from './FlightListContainer';
import { X, Ticket, Heart } from 'lucide-react'; // Bổ sung import icon
import SavedFlightsPanel from './SavedFlightsPanel';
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
import { AIRLINE_TABS, AirlineTab } from './FlightListContainer';

const TAB_IDS = AIRLINE_TABS.map((tab) => tab.id as string);

/** Bộ lọc panel → active_filters gửi backend (travel_class là thông số tìm vé, không phải bộ lọc panel). */
function toActiveFilters(filters: FlightFilters | null, sort: FlightSort | null): ActiveFilters {
  const panelOnly: FlightFilters = { ...(filters || {}) };
  delete panelOnly.travel_class;
  return { ...panelOnly, ...(sort ? { sort_preference: sort } : {}) };
}


type Props = {
  conversationId: string;
};

export default function ChatLayout({ conversationId }: Props) {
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
      {/* NÚT MỞ DANH SÁCH VÉ (Chỉ hiện khi Workspace đang đóng và đã có vé) */}
      {!isWorkspaceOpen && currentSearchId && (
        <button
          type="button"
          onClick={() => setIsWorkspaceOpen(true)}
          className="border-border bg-card text-foreground hover:border-primary/40 hover:bg-muted focus-visible:ring-ring absolute top-4 right-16 z-20 flex items-center gap-2 rounded-full border px-3.5 py-2 text-[13px] font-medium shadow-sm transition-colors focus-visible:ring-2 focus-visible:outline-none sm:top-5 sm:right-20"
        >
          <Ticket size={16} className="text-primary" />
          <span className="hidden sm:inline">Danh sách vé</span>
        </button>
      )}

      <div
        className={`absolute top-4 z-20 flex items-center gap-2.5 sm:top-5 ${
          isWorkspaceOpen ? 'right-16 sm:right-20' : 'right-4 sm:right-6'
        }`}
      >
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
          isWorkspaceOpen ? 'border-border z-10 w-full border-r lg:w-[50%]' : 'mx-auto w-full'
        }`}
      >
        <ChatWindow
          isWorkspaceOpen={isWorkspaceOpen}
          conversationId={conversationId}
          onActionDetected={handleActionDetected}
          externalInputTrigger={externalTrigger}
          activeFilters={currentSearchId ? toActiveFilters(activeFilters, activeSort) : null}
        />
      </div>

      {/* KHUNG WORKSPACE - DANH SÁCH VÉ (Bên phải; trên mobile mở dạng lớp phủ toàn khung, trên desktop chia 50%) */}
      <div
        className={`bg-muted/50 flex h-full flex-col transition-all duration-300 ease-out ${
          isWorkspaceOpen
            ? 'fixed inset-0 z-30 w-full translate-x-0 opacity-100 lg:static lg:z-auto lg:w-[50%]'
            : 'pointer-events-none w-0 translate-x-full overflow-hidden opacity-0'
        }`}
      >
        {isWorkspaceOpen && currentSearchId && (
          <div className="flex h-full w-full flex-col p-4 sm:p-6">
            {/* Header & Nút Đóng (X) */}
            <div className="mb-3 shrink-0">
              <div className="mb-3 flex items-center justify-between gap-2">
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

              {/* Tabs Hãng Bay */}
              <div className="border-border flex space-x-1 border-b">
                {AIRLINE_TABS.map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setActiveTab(tab.id)}
                    className={`focus-visible:ring-ring rounded-t-xl px-4 py-2 text-[13px] font-semibold transition-colors focus-visible:ring-2 focus-visible:outline-none sm:px-5 sm:py-2.5 sm:text-sm ${
                      activeTab === tab.id
                        ? 'border-primary bg-card text-primary border-b-2 shadow-2xs'
                        : 'text-muted-foreground hover:bg-muted hover:text-foreground'
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto pr-1">
              <FlightListContainer
                conversationId={conversationId}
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
              />
            </div>
          </div>
        )}
      </div>

      <SavedFlightsPanel
        isOpen={isCartOpen}
        onClose={() => setIsCartOpen(false)}
        conversationId={conversationId}
        onAskAI={handlePromptClick}
      />
    </div>
  );
}