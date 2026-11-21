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
    <div className="flex bg-gray-100 h-screen w-full overflow-hidden text-gray-800 relative">
      
      {/* NÚT MỞ (Chỉ hiện khi Workspace đang đóng và đã có vé) */}
      {/* {!isWorkspaceOpen && currentSearchId && (
        <button
          onClick={() => setIsWorkspaceOpen(true)}
          className="absolute top-[50%] right- -translate-y-1/2 -rotate-90 z-20 flex items-center gap-2 rounded-full bg-blue-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg transition-all hover:-translate-x-0.5 hover:bg-blue-500 hover:shadow-blue-500/30 animate-in fade-in zoom-in duration-300"
        >
          <Ticket size={18} />
          <span>Xem danh sách vé</span>
        </button>
      )} */}

      <div className={`absolute top-5 z-20 flex items-center gap-3${
          isWorkspaceOpen ? ' right-20' : ' right-6'
        }`}>
        {/* NÚT MỞ GIỎ HÀNG (LUÔN HIỆN) */}
        <button
          onClick={() => setIsCartOpen(true)}
          title="Xem vé đã lưu"
          className="flex h-10 w-10 items-center justify-center rounded-full bg-white text-rose-500 shadow-md transition-all hover:-translate-y-0.5 hover:bg-rose-50 hover:shadow-lg"
        >
          <Heart size={20} strokeWidth={2.5} />
        </button>
      </div>

      {/* KHUNG CHAT (Bên trái) */}
      <div
        className={`relative h-full transition-all duration-500 ease-in-out ${
          isWorkspaceOpen ? 'z-10 w-[50%] border-r border-surface-border shadow-lg' : 'mx-auto w-full'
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

      {/* KHUNG WORKSPACE - DANH SÁCH VÉ (Bên phải) */}
      <div
        className={`flex h-full flex-col bg-surface-muted transition-all duration-500 ease-in-out ${
          isWorkspaceOpen
            ? 'w-[50%] translate-x-0 opacity-100'
            : 'w-0 translate-x-full overflow-hidden opacity-0'
        }`}
      >
        {isWorkspaceOpen && currentSearchId && (
          <div className="animate-in fade-in flex h-full w-full flex-col p-6 duration-500">
            
            {/* Header & Nút Đóng (X) */}
            <div className="mb-2 shrink-0">
              <div className="mb-4 flex items-center justify-between">
                <h2 className="text-2xl font-bold tracking-tight text-slate-800">
                  Danh sách chuyến bay
                </h2>
                
                {/* NÚT ĐÓNG (X) */}
                <button
                  onClick={() => setIsWorkspaceOpen(false)}
                  className="rounded-full bg-slate-200 p-2 text-slate-500 transition-colors hover:bg-slate-300 hover:text-slate-800"
                  title="Đóng danh sách vé"
                >
                  <X size={20} strokeWidth={2.5} />
                </button>
              </div>

              {/* Tabs Hãng Bay */}
              <div className="flex space-x-1 border-b border-surface-border">
                {AIRLINE_TABS.map((tab) => (
                  <button
                    key={tab.id}
                    onClick={() => setActiveTab(tab.id)}
                    className={`rounded-t-xl px-5 py-2.5 text-sm font-semibold transition-all ${
                      activeTab === tab.id
                        ? 'border-b-2 border-primary bg-white text-primary shadow-[0_-4px_6px_-1px_rgba(0,0,0,0.05)]'
                        : 'text-slate-500 hover:bg-slate-100 hover:text-slate-700'
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="scrollbar-thin scrollbar-thumb-gray-300 flex-1 overflow-y-auto pr-2">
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