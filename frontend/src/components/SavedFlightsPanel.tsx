'use client';
/** Panel các chuyến bay đã lưu của hội thoại. */

import { useEffect, useState } from 'react';
import { X, Heart } from 'lucide-react';
import { FlightOffer } from '@/types/FlightOffer';
import { chatAPI } from '@/services/chatAPI';
import { useAuth, AUTH_RESET_EVENT } from '@/context/AuthContext';
import { notify } from '@/lib/notify';
import FlightOfferCard from './FlightOfferCard';

type Props = {
  isOpen: boolean;
  onClose: () => void;
  conversationId: string;
  onAskAI: (prompt: string) => void;
};

/** Tải và hiển thị vé đã lưu; xoá danh sách khi đăng xuất hoặc đổi hội thoại. */
export default function SavedFlightsPanel({ isOpen, onClose, conversationId, onAskAI }: Props) {
  const { user, sessionEpoch } = useAuth();
  const [flights, setFlights] = useState<FlightOffer[]>([]);
  const [isLoading, setIsLoading] = useState(false);

  // Xóa ngay danh sách vé đã lưu khi đăng xuất hoặc khi đổi conversationId
  useEffect(() => {
    setFlights([]);
  }, [user?.id, sessionEpoch, conversationId]);

  useEffect(() => {
    const handleAuthReset = () => {
      setFlights([]);
      setIsLoading(false);
    };
    window.addEventListener(AUTH_RESET_EVENT, handleAuthReset);
    return () => window.removeEventListener(AUTH_RESET_EVENT, handleAuthReset);
  }, []);

  useEffect(() => {
    if (!isOpen) return;
    if (!conversationId) {
      setFlights([]);
      setIsLoading(false);
      return;
    }

    const fetchSavedFlights = async () => {
      setIsLoading(true);
      try {
        const data = await chatAPI.getSavedFlights(conversationId);
        setFlights(data.flights || []);
      } catch (error) {
        console.error('Lỗi khi lấy giỏ hàng:', error);
        setFlights([]);
      } finally {
        setIsLoading(false);
      }
    };
    fetchSavedFlights();
  }, [isOpen, conversationId, user?.id, sessionEpoch]);

  const handleRemoveFlight = (indexToRemove: number, flight: FlightOffer) => {
    setFlights((prev) => prev.filter((_, idx) => idx !== indexToRemove));
    const fNum = flight.itineraries?.[0]?.flightNumber;
    notify.info(fNum ? `Đã bỏ lưu chuyến bay ${fNum}` : 'Đã bỏ lưu chuyến bay', {
      id: `unsave-flight-${fNum || indexToRemove}`,
    });
    // Thử gọi API xóa nếu backend có hỗ trợ DELETE /flights/saved, nếu chưa có vẫn cập nhật mượt trên phiên hiện tại
    if (conversationId && fNum && typeof (chatAPI as any).removeSavedFlight === 'function') {
      (chatAPI as any).removeSavedFlight(conversationId, fNum).catch(() => {});
    }
  };

  if (!isOpen) return null;

  return (
    <div className="bg-foreground/30 absolute inset-0 z-50 flex justify-end backdrop-blur-[1px] transition-all duration-300">
      {/* Nền bấm để đóng */}
      <div className="absolute inset-0 cursor-pointer" onClick={onClose} />

      {/* Panel nội dung: mở rộng tối thiểu max-w-[580px] trên desktop để thẻ vé hiển thị thoải mái như panel chính */}
      <div className="border-border/70 bg-background relative flex h-full w-full max-w-[580px] flex-col border-l shadow-xl sm:w-[580px]">
        {/* Header */}
        <div className="border-border/60 bg-card flex items-center justify-between border-b px-6 py-4">
          <div className="text-primary flex items-center gap-2.5">
            <Heart size={20} className="fill-primary" />
            <h2 className="text-foreground text-lg font-semibold tracking-tight">Vé đã lưu</h2>
            <span className="bg-primary/10 text-primary ml-0.5 rounded-full border-0 px-2.5 py-0.5 text-[12.5px] font-semibold tabular-nums">
              {flights.length}
            </span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="border-border/70 bg-card text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:ring-primary/20 rounded-full border p-1.5 transition-colors focus-visible:ring-2 focus-visible:outline-none"
            aria-label="Đóng"
          >
            <X size={18} />
          </button>
        </div>

        {/* Nội dung danh sách */}
        <div className="scrollbar-hide flex-1 overflow-y-auto p-5 sm:p-6">
          {isLoading ? (
            <div className="space-y-4">
              {Array.from({ length: 3 }).map((_, idx) => (
                <div key={idx} className="border-border bg-card h-40 animate-pulse rounded-2xl border p-5" />
              ))}
            </div>
          ) : flights.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center text-center">
              <Heart size={40} className="text-muted-foreground/30 mb-3" />
              <p className="text-foreground text-[14px] font-medium">Chưa có chuyến bay nào được lưu.</p>
              <p className="text-muted-foreground mt-1 max-w-xs text-[13px]">
                Bạn có thể bấm biểu tượng trái tim hoặc chọn vé từ danh sách tìm kiếm để lưu lại đối chiếu.
              </p>
            </div>
          ) : (
            <div className="flex flex-col gap-4">
              {flights.map((flight, idx) => (
                <div key={flight.id || idx} className="relative">
                  <FlightOfferCard
                    flight={flight}
                    showTripContextHeader
                    onRemoveSaved={() => handleRemoveFlight(idx, flight)}
                    onAskAI={(prompt) => {
                      onAskAI(prompt);
                      onClose(); // Đóng giỏ hàng khi user bấm hỏi AI
                    }}
                  />
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}