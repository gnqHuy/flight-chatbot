import PromoCard, { PromoCardData } from '@/components/PromoCard';
import type { PromoCardItem } from '@/types/ChatMessage';

/** PromoCardItem (backend) → dữ liệu của PromoCard (component dùng chung với trang admin). */
export function toCardData(item: PromoCardItem): PromoCardData {
  return {
    airline: item.airline,
    name: item.name,
    code: item.code,
    discount: item.discount_text,
    bookingEnd: item.booking_end,
    travelStart: item.travel_start,
    travelEnd: item.travel_end,
    routes: item.routes,
    url: item.url,
  };
}

/** Nhiều khuyến mãi → cuộn ngang (tin nhắn, dải ưu đãi panel vé); các thẻ cao bằng nhau (items-stretch + thẻ h-full).
 *  compact: thẻ gọn cho dải ưu đãi đầu panel vé (PromoCard). */
export default function PromoCards({ promos, compact = false }: { promos: PromoCardItem[]; compact?: boolean }) {
  return (
    <div className="flex max-w-full snap-x items-stretch gap-2.5 overflow-x-auto pb-1.5">
      {promos.map((promo, index) => (
        <div key={promo.id ?? `${promo.name}-${index}`} className="w-72 max-w-[85%] shrink-0 snap-start">
          <PromoCard promo={toCardData(promo)} compact={compact} />
        </div>
      ))}
    </div>
  );
}
