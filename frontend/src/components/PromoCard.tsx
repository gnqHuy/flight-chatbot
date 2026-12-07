'use client';
/** Thẻ khuyến mãi: dạng voucher khi có mã, dạng thẻ thường khi không có mã. */

import { useState } from 'react';
import { CalendarDays, Check, Copy, ExternalLink, PlaneTakeoff } from 'lucide-react';
import { notify } from '@/lib/notify';

/**
 * Thẻ khuyến mãi — dùng ở trang admin (xem trước khi sửa) và sau này ở khung chat.
 * Có mã → kiểu voucher (2 mép răng cưa, đường xé nét đứt) + nút Copy mã.
 * Không mã → thẻ thường + nút "Xem trên website hãng".
 * Nhận dữ liệu thuần (không phụ thuộc type admin) để khung chat truyền vào được.
 */
export type PromoCardData = {
  airline: string;
  name: string;
  code?: string | null;
  discount?: string | null;
  bookingStart?: string | null;
  bookingEnd?: string | null;
  travelStart?: string | null;
  travelEnd?: string | null;
  routes?: { from: string | null; to: string | null }[];
  conditions?: string | null;
  url?: string | null;
};

const AIRLINE_ACCENT: Record<string, string> = {
  VN: 'var(--chart-2)',
  VJ: 'var(--chart-1)',
  QH: 'var(--chart-4)',
};
const DEFAULT_ACCENT = 'var(--primary)';
// khuyết bán nguyệt bán kính 6px, cách nhau 16px dọc 2 mép trái / phải → mép răng cưa của voucher
const SCALLOPED_EDGES =
  'radial-gradient(circle at 0 8px, transparent 6px, #000 6.5px) left / 51% 16px repeat-y, ' +
  'radial-gradient(circle at 100% 8px, transparent 6px, #000 6.5px) right / 51% 16px repeat-y';
const COPIED_RESET_MS = 1500;

/** Ngày dạng dd/mm/yyyy. */
const day = (iso?: string | null) => {
  if (!iso) return null;
  const [year, month, date] = iso.slice(0, 10).split('-');
  return `${date}/${month}/${year}`;
};
/** Khoảng ngày "từ – đến", thiếu đầu nào thì "…". */
const range = (start?: string | null, end?: string | null) =>
  start || end ? `${day(start) || '…'} – ${day(end) || '…'}` : null;

/** Chọn dạng voucher hay thẻ thường theo việc có mã khuyến mãi. */
export default function PromoCard({ promo }: { promo: PromoCardData }) {
  const accent = AIRLINE_ACCENT[promo.airline] || DEFAULT_ACCENT;
  return promo.code ? <Voucher promo={promo} accent={accent} /> : <PlainCard promo={promo} accent={accent} />;
}

/** Thẻ voucher có nút sao chép mã. */
function Voucher({ promo, accent }: { promo: PromoCardData; accent: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(promo.code || '');
      setCopied(true);
      notify.success(`Đã sao chép mã ${promo.code}`, { id: `copy-promo-${promo.code}` });
      window.setTimeout(() => setCopied(false), COPIED_RESET_MS);
    } catch {
      // trình duyệt chặn clipboard (http không bảo mật…) → người dùng tự bôi đen mã
      notify.warning('Không thể tự động sao chép mã', {
        id: 'copy-promo-warn',
        description: 'Vui lòng bôi đen mã ưu đãi để sao chép thủ công.',
      });
    }
  };
  return (
    <div className="flex max-w-md overflow-hidden rounded-xl drop-shadow-sm" style={{ WebkitMask: SCALLOPED_EDGES, mask: SCALLOPED_EDGES }}>
      <div className="text-primary-foreground flex w-24 shrink-0 flex-col items-center justify-center gap-1 px-2 py-4" style={{ background: accent }}>
        <span className="text-[11px] font-semibold tracking-widest opacity-80">{promo.airline}</span>
        <span className="text-center text-[15px] leading-tight font-bold">{promo.discount || 'Ưu đãi'}</span>
      </div>
      <div className="border-border bg-card min-w-0 flex-1 border-l-2 border-dashed px-4 py-3">
        <Body promo={promo} />
        <div className="mt-2 flex items-center gap-2">
          <code className="rounded-md border border-dashed px-2 py-1 font-mono text-[13px] font-bold tracking-wider" style={{ borderColor: accent, color: accent }}>
            {promo.code}
          </code>
          <button
            type="button"
            onClick={copy}
            className="text-primary-foreground inline-flex items-center gap-1 rounded-md px-2 py-1 text-[12px] font-medium"
            style={{ background: accent }}
          >
            {copied ? <Check size={13} /> : <Copy size={13} />} {copied ? 'Đã chép' : 'Copy'}
          </button>
        </div>
      </div>
    </div>
  );
}

/** Thẻ khuyến mãi không có mã. */
function PlainCard({ promo, accent }: { promo: PromoCardData; accent: string }) {
  return (
    <div className="border-border bg-card max-w-md rounded-xl border p-4 shadow-2xs" style={{ borderTop: `3px solid ${accent}` }}>
      <div className="mb-1 flex items-center gap-2">
        <span className="text-primary-foreground rounded px-1.5 py-0.5 text-[10.5px] font-bold" style={{ background: accent }}>
          {promo.airline}
        </span>
        {promo.discount && (
          <span className="text-[14px] font-bold" style={{ color: accent }}>
            {promo.discount}
          </span>
        )}
      </div>
      <Body promo={promo} />
      {promo.url && (
        <a
          href={promo.url}
          target="_blank"
          rel="noreferrer"
          className="hover:bg-muted mt-2 inline-flex items-center gap-1 rounded-md border px-2.5 py-1 text-[12px] font-medium transition-colors"
          style={{ borderColor: accent, color: accent }}
        >
          Xem trên website hãng <ExternalLink size={12} />
        </a>
      )}
    </div>
  );
}

/** Thời gian đặt vé, thời gian bay, chặng áp dụng và link chi tiết. */
function Body({ promo }: { promo: PromoCardData }) {
  const booking = range(promo.bookingStart, promo.bookingEnd);
  const travel = range(promo.travelStart, promo.travelEnd);
  const routes = (promo.routes || []).map((route) => `${route.from || '?'}→${route.to || '?'}`).join(', ');
  return (
    <div className="space-y-1">
      <p className="text-foreground text-[14px] leading-snug font-semibold">{promo.name || 'Chưa có tên'}</p>
      <div className="text-muted-foreground space-y-0.5 text-[12px] tabular-nums">
        {booking && (
          <p className="flex items-center gap-1">
            <CalendarDays size={12} /> Đặt vé: {booking}
          </p>
        )}
        {travel && (
          <p className="flex items-center gap-1">
            <PlaneTakeoff size={12} /> Bay: {travel}
          </p>
        )}
        {routes && <p>Chặng: {routes}</p>}
        {promo.conditions && <p className="text-muted-foreground/85 line-clamp-2">{promo.conditions}</p>}
      </div>
    </div>
  );
}
