'use client';
/** Thẻ KPI trên trang Tổng quan admin. */

import { Line, LineChart, ResponsiveContainer } from 'recharts';
import type { Kpi } from '@/types/Admin';
import { ACCENT } from './format';

type Props = {
  label: string;
  kpi?: Kpi;
  format: (v: number | null | undefined) => string;
  /** true = tăng là tốt (xanh), false = tăng là xấu (đỏ) */
  higherIsBetter: boolean;
  hint?: string;
};

/** Con số của kỳ đang chọn + ▲/▼ so với kỳ trước cùng độ dài + sparkline ≤ 14 ngày. */
export default function KpiCard({ label, kpi, format, higherIsBetter, hint }: Props) {
  const value = kpi?.value ?? null;
  const prev = kpi?.previous ?? null;
  const delta = value != null && prev != null && prev !== 0 ? (value - prev) / Math.abs(prev) : null;
  const good = delta == null || delta === 0 ? null : delta > 0 === higherIsBetter;
  const spark = (kpi?.sparkline || []).map((v, i) => ({ i, v }));

  return (
    <div
      className="border-border bg-card text-card-foreground hover:border-primary/30 flex min-w-0 flex-col justify-between rounded-2xl border p-4 shadow-sm transition-colors"
      title={hint}
    >
      <span className="text-muted-foreground truncate text-[11px] font-semibold tracking-wider uppercase">{label}</span>
      <span className="text-foreground mt-1.5 text-[26px] leading-tight font-semibold tracking-tight tabular-nums">
        {kpi ? format(value) : <span className="bg-muted inline-block h-7 w-24 animate-pulse rounded-md" />}
      </span>
      {/* Nhãn KHÔNG xuống dòng: kỳ trước không có dữ liệu (chọn 30 / 90 ngày) → chữ "so kỳ trước: —" trong thẻ hẹp
          từng gãy 3 dòng, tràn ngược lên đè con số (hàng cao cố định, căn đáy). Nhãn % KHÔNG bị cắt (từng hiện "▲ 11…"
          khi 7 thẻ chung 1 hàng) — thiếu chỗ thì sparkline co lại / ẩn. Rê chuột: giá trị kỳ trước để biết % so với gì. */}
      <div className="mt-2 flex h-7 min-w-0 items-end justify-between gap-2">
        {kpi ? (
          <span
            title={
              delta == null
                ? 'Khoảng thời gian liền trước (cùng độ dài) chưa có dữ liệu — hệ thống chưa chạy đủ lâu — nên chưa tính được % thay đổi'
                : `So với kỳ trước cùng độ dài (liền trước khoảng đang chọn): ${format(prev)} → ${format(value)}`
            }
            className={`shrink-0 cursor-help rounded-md px-1.5 py-0.5 text-[11.5px] font-semibold whitespace-nowrap tabular-nums ${
              good == null
                ? 'bg-muted text-muted-foreground'
                : good
                  ? 'bg-primary/10 text-primary'
                  : 'bg-destructive/10 text-destructive'
            }`}
          >
            {delta == null ? 'chưa có kỳ trước' : `${delta > 0 ? '▲' : delta < 0 ? '▼' : '='} ${Math.abs(delta * 100).toFixed(0)}%`}
          </span>
        ) : (
          <span className="bg-muted inline-block h-4 w-16 animate-pulse rounded" />
        )}
        {spark.length > 1 && (
          <div className="h-7 max-w-20 min-w-0 flex-1">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={spark}>
                <Line type="monotone" dataKey="v" stroke={ACCENT} strokeWidth={1.75} dot={false} isAnimationActive={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}
      </div>
    </div>
  );
}
