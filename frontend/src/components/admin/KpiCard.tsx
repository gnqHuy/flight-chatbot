'use client';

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
    <div className="flex min-w-0 flex-col rounded-2xl border border-slate-200 bg-white p-4 shadow-sm" title={hint}>
      <span className="truncate text-[12px] font-medium tracking-wide text-slate-500 uppercase">{label}</span>
      <span className="mt-1 text-[26px] leading-tight font-semibold text-slate-900 tabular-nums">
        {kpi ? format(value) : <span className="inline-block h-7 w-20 animate-pulse rounded bg-slate-100" />}
      </span>
      <div className="mt-1 flex h-8 items-end justify-between gap-2">
        <span
          className={`text-[12px] font-semibold tabular-nums ${
            good == null ? 'text-slate-400' : good ? 'text-emerald-600' : 'text-red-600'
          }`}
        >
          {delta == null ? 'so kỳ trước: —' : `${delta > 0 ? '▲' : delta < 0 ? '▼' : '='} ${Math.abs(delta * 100).toFixed(0)}%`}
        </span>
        {spark.length > 1 && (
          <div className="h-8 w-20 shrink-0">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={spark}>
                <Line type="monotone" dataKey="v" stroke={ACCENT} strokeWidth={1.5} dot={false} isAnimationActive={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}
      </div>
    </div>
  );
}
