'use client';

import { useEffect, useState } from 'react';
import { X, Heart, Loader2 } from 'lucide-react';
import { FlightOffer } from '@/types/FlightOffer';
import { chatAPI } from '@/services/chatAPI';
import FlightOfferCard from './FlightOfferCard';

type Props = {
  isOpen: boolean;
  onClose: () => void;
  conversationId: string;
  onAskAI: (prompt: string) => void;
};

export default function SavedFlightsPanel({ isOpen, onClose, conversationId, onAskAI }: Props) {
  const [flights, setFlights] = useState<FlightOffer[]>([]);
  const [isLoading, setIsLoading] = useState(false);

  useEffect(() => {
    if (isOpen && conversationId) {
      const fetchSavedFlights = async () => {
        setIsLoading(true);
        try {
          const data = await chatAPI.getSavedFlights(conversationId);
          setFlights(data.flights || []);
        } catch (error) {
          console.error('Lỗi khi lấy giỏ hàng:', error);
        } finally {
          setIsLoading(false);
        }
      };
      fetchSavedFlights();
    }
  }, [isOpen, conversationId]);

  if (!isOpen) return null;

  return (
    <div className="bg-foreground/30 absolute inset-0 z-50 flex justify-end backdrop-blur-[1px] transition-all duration-300">
      {/* Nền bấm để đóng */}
      <div className="absolute inset-0 cursor-pointer" onClick={onClose} />

      {/* Panel nội dung */}
      <div className="border-border bg-background relative flex h-full w-full max-w-xl flex-col border-l shadow-xl">
        {/* Header */}
        <div className="border-border bg-card flex items-center justify-between border-b px-6 py-4">
          <div className="text-primary flex items-center gap-2">
            <Heart size={20} className="fill-primary" />
            <h2 className="text-foreground text-lg font-semibold">Vé đã lưu</h2>
            <span className="bg-secondary text-secondary-foreground ml-1 rounded-full px-2.5 py-0.5 text-[12.5px] font-semibold tabular-nums">
              {flights.length}
            </span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="border-border bg-card text-muted-foreground hover:bg-muted hover:text-foreground rounded-full border p-1.5 transition-colors"
            aria-label="Đóng"
          >
            <X size={18} />
          </button>
        </div>

        {/* Nội dung danh sách */}
        <div className="scrollbar-hide flex-1 overflow-y-auto p-4 sm:p-6">
          {isLoading ? (
            <div className="space-y-3">
              {Array.from({ length: 3 }).map((_, idx) => (
                <div key={idx} className="border-border bg-card h-36 animate-pulse rounded-2xl border p-5" />
              ))}
            </div>
          ) : flights.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center text-center">
              <Heart size={40} className="text-muted-foreground/30 mb-3" />
              <p className="text-foreground text-[14px] font-medium">Chưa có chuyến bay nào được lưu.</p>
              <p className="text-muted-foreground mt-1 max-w-xs text-[13px]">
                Bạn có thể chọn và lưu các chuyến bay ưng ý từ danh sách tìm kiếm.
              </p>
            </div>
          ) : (
            <div className="flex flex-col gap-3.5">
              {flights.map((flight, idx) => (
                <div key={flight.id || idx} className="relative">
                  <FlightOfferCard
                    flight={flight}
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