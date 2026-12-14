'use client';
/** Thẻ khuyến mãi dùng chung: dải ưu đãi panel vé, tin nhắn chat, xem trước ở trang admin. */

import { useState, type ReactNode } from 'react';
import { CalendarDays, Check, Copy, ExternalLink, MapPin, PlaneTakeoff } from 'lucide-react';
import { notify } from '@/lib/notify';

/**
 * MỘT kiểu thẻ cho mọi khuyến mãi (trước 09/12/2026: có mã → voucher răng cưa, không mã → thẻ thường; 2 kiểu đặt cạnh
 * nhau trông lệch, voucher lại không có link tới trang hãng dù DB có URL). Bố cục từ trên xuống:
 *   [hãng] tên chương trình (≤ 2 dòng)
 *   mức giảm (màu hãng, ≤ 2 dòng — VJ hay ghi cả câu dài "giảm 20%, tối đa 300.000đ cho mỗi lượt …")
 *   thời gian đặt vé / bay / chặng (thiếu dữ liệu thì bỏ dòng, không hiện "…" / "?")
 *   chân thẻ: mã (bấm để sao chép) bên trái, "Chi tiết ↗" bên phải — luôn nằm đáy thẻ để các thẻ cạnh nhau thẳng hàng.
 * Nhận dữ liệu thuần (không phụ thuộc type admin) để khung chat truyền vào được.
 * compact (dải ưu đãi đầu panel vé, 14/12/2026): thấp hơn ~30% — tên / mức giảm 1 dòng, ngày + chặng gộp 1 dòng, đệm
 * nhỏ hơn; chữ bị cắt xem đủ khi rê chuột (title). Thẻ đầy đủ vẫn dùng trong tin nhắn chat và trang admin.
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
const COPIED_RESET_MS = 1500;
// quá nhiều chặng làm thẻ cao lệch các thẻ bên cạnh → chỉ ghi vài chặng đầu + "+N"
const MAX_ROUTES_SHOWN = 3;

/** Thẻ khuyến mãi (xem docstring đầu file). */
export default function PromoCard({ promo, compact = false }: { promo: PromoCardData; compact?: boolean }) {
  const accent = AIRLINE_ACCENT[promo.airline] || DEFAULT_ACCENT;
  const booking = dateRange(promo.bookingStart, promo.bookingEnd);
  const travel = dateRange(promo.travelStart, promo.travelEnd);
  const routes = routeText(promo.routes);
  const lineClamp = compact ? 'line-clamp-1' : 'line-clamp-2';
  return (
    <div
      className={`border-border bg-card flex h-full flex-col rounded-xl border border-l-[3px] shadow-2xs ${
        compact ? 'px-3 py-2' : 'px-3.5 py-3'
      }`}
      style={{ borderLeftColor: accent }}
    >
      <div className="flex items-start gap-2">
        <span
          className="text-primary-foreground mt-0.5 shrink-0 rounded px-1.5 py-px text-[10px] font-bold tracking-wide"
          style={{ background: accent }}
        >
          {promo.airline}
        </span>
        <p
          className={`text-foreground ${lineClamp} leading-snug font-semibold ${compact ? 'text-[13px]' : 'text-[13.5px]'}`}
          title={promo.name}
        >
          {promo.name || 'Chưa có tên'}
        </p>
      </div>

      {promo.discount && (
        <p
          className={`${lineClamp} leading-snug font-bold first-letter:uppercase ${
            compact ? 'mt-1 text-[12.5px]' : 'mt-1.5 text-[13px]'
          }`}
          style={{ color: accent }}
          title={promo.discount}
        >
          {promo.discount}
        </p>
      )}

      {compact ? (
        <CompactInfo booking={booking} travel={travel} routes={routes} />
      ) : (
        <div className="text-muted-foreground mt-2 space-y-0.5 text-[11.5px] tabular-nums">
          {booking && <InfoLine icon={<CalendarDays size={12} />} text={`Đặt vé ${booking}`} />}
          {travel && <InfoLine icon={<PlaneTakeoff size={12} />} text={`Bay ${travel}`} />}
          {routes && <InfoLine icon={<MapPin size={12} />} text={routes} />}
          {promo.conditions && <p className="text-muted-foreground/85 line-clamp-2 pt-0.5">{promo.conditions}</p>}
        </div>
      )}

      {(promo.code || promo.url) && (
        <div className={`mt-auto flex items-center justify-between gap-2 ${compact ? 'pt-1.5' : 'pt-2.5'}`}>
          {promo.code ? <CodeChip code={promo.code} accent={accent} /> : <span />}
          {promo.url && (
            <a
              href={promo.url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex shrink-0 items-center gap-1 text-[12px] font-medium hover:underline"
              style={{ color: accent }}
            >
              Chi tiết <ExternalLink size={12} />
            </a>
          )}
        </div>
      )}
    </div>
  );
}

/** Thẻ gọn: ngày đặt vé (hoặc ngày bay) + chặng trên 1 dòng; rê chuột xem đủ. */
function CompactInfo({ booking, travel, routes }: { booking: string | null; travel: string | null; routes: string | null }) {
  const when = booking ? `Đặt vé ${booking}` : travel ? `Bay ${travel}` : null;
  const parts = [when, routes].filter((part): part is string => Boolean(part));
  if (!parts.length) return null;
  const full = [booking && `Đặt vé ${booking}`, travel && `Bay ${travel}`, routes].filter(Boolean).join(' · ');
  return (
    <div className="text-muted-foreground mt-1 text-[11.5px] tabular-nums" title={full}>
      <InfoLine icon={<CalendarDays size={12} />} text={parts.join(' · ')} />
    </div>
  );
}

/** Một dòng thông tin có icon (ngày đặt vé, ngày bay, chặng). */
function InfoLine({ icon, text }: { icon: ReactNode; text: string }) {
  return (
    <p className="flex items-center gap-1.5">
      <span className="shrink-0">{icon}</span>
      <span className="truncate">{text}</span>
    </p>
  );
}

/** Mã khuyến mãi: bấm để sao chép. */
function CodeChip({ code, accent }: { code: string; accent: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      notify.success(`Đã sao chép mã ${code}`, { id: `copy-promo-${code}` });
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
    <button
      type="button"
      onClick={copy}
      title="Sao chép mã"
      className="hover:bg-muted inline-flex min-w-0 items-center gap-1.5 rounded-md border border-dashed px-2 py-0.5 font-mono text-[12px] font-bold tracking-wider transition-colors"
      style={{ borderColor: accent, color: accent }}
    >
      <span className="truncate">{code}</span>
      {copied ? <Check size={12} className="shrink-0" /> : <Copy size={12} className="shrink-0" />}
    </button>
  );
}

/** Ngày dạng dd/mm/yyyy. */
function day(iso?: string | null): string | null {
  if (!iso) return null;
  const [year, month, date] = iso.slice(0, 10).split('-');
  return `${date}/${month}/${year}`;
}

/** "10/12/2026 – 15/02/2027" / "đến 15/02/2027" / "từ 10/12/2026"; không có ngày nào → null. */
function dateRange(start?: string | null, end?: string | null): string | null {
  const from = day(start);
  const to = day(end);
  if (from && to) return `${from} – ${to}`;
  if (to) return `đến ${to}`;
  if (from) return `từ ${from}`;
  return null;
}

/** "HAN → DAD, đến CXR +2": thiếu điểm đi → "đến X", thiếu điểm đến → "từ X"; không chặng nào → null. */
function routeText(routes?: { from: string | null; to: string | null }[]): string | null {
  const parts = (routes || [])
    .map((route) => {
      if (route.from && route.to) return `${route.from} → ${route.to}`;
      if (route.to) return `đến ${route.to}`;
      if (route.from) return `từ ${route.from}`;
      return null;
    })
    .filter((part): part is string => Boolean(part));
  if (parts.length === 0) return null;
  const extra = parts.length > MAX_ROUTES_SHOWN ? ` +${parts.length - MAX_ROUTES_SHOWN}` : '';
  return `Chặng ${parts.slice(0, MAX_ROUTES_SHOWN).join(', ')}${extra}`;
}
