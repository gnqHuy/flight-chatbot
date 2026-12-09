'use client';
/** Trang admin Tổng quan: chỉ số KPI, biểu đồ theo thời gian, phân bố intent / hãng / lỗi. */

import { Suspense, useCallback, useEffect, useMemo, useState } from 'react';
import { useRouter } from 'next/navigation';
import type { EChartsOption } from 'echarts';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ComposedChart,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { adminAPI } from '@/services/adminAPI';
import type { Overview } from '@/types/Admin';
import ChartCard from '@/components/admin/ChartCard';
import EChart from '@/components/admin/EChart';
import FilterBar from '@/components/admin/FilterBar';
import KpiCard from '@/components/admin/KpiCard';
import { useAdminFilters } from '@/components/admin/useAdminFilters';
import {
  ACCENT,
  ACCENT_SOFT,
  AIRLINE_COLORS,
  AIRLINE_NAMES,
  BAD,
  GOOD,
  INTENT_LABELS,
  MUTED,
  NODE_LABELS,
  WARN,
  fmtDate,
  fmtInt,
  fmtMs,
  fmtPct,
  fmtUsd,
} from '@/components/admin/format';

const LATENCY_TARGET_MS = 8000;
const INTENT_COLORS = [
  'var(--chart-1)',
  'var(--chart-2)',
  'var(--chart-3)',
  'var(--chart-4)',
  'var(--chart-5)',
  'var(--muted-foreground)',
];
const DOW = ['T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'CN'];
type Row = Record<string, number | string>;

const axis = { fontSize: 11, fill: 'var(--muted-foreground)' };
const grid = <CartesianGrid stroke="var(--border)" strokeOpacity={0.6} vertical={false} />;
const tooltipStyle = {
  backgroundColor: 'var(--card)',
  borderColor: 'var(--border)',
  color: 'var(--card-foreground)',
  borderRadius: '12px',
  fontSize: '12px',
};

/** Điền đủ các ngày trong khoảng (backend chỉ trả ngày có dữ liệu). */
function shiftDay(iso: string, n: number) {
  const d = new Date(`${iso}T00:00:00`);
  d.setDate(d.getDate() + n);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

/** Danh sách ngày YYYY-MM-DD trong khoảng. */
function days(from: string, to: string) {
  const out: string[] = [];
  const d = new Date(`${from}T00:00:00`);
  const end = new Date(`${to}T00:00:00`);
  while (d <= end) {
    out.push(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`);
    d.setDate(d.getDate() + 1);
  }
  return out;
}

/** Tải số liệu thống kê theo bộ lọc và vẽ các thẻ KPI, biểu đồ. */
function Dashboard() {
  const { period } = useAdminFilters();
  const router = useRouter();
  const [ov, setOv] = useState<Overview>();
  const [d, setD] = useState<Record<string, unknown>>({});
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    try {
      const [overview, turns, latency, cost, errRate, feedback, intents, airlines, nodes, errors, mix, heat] =
        await Promise.all([
          adminAPI.overview(period),
          adminAPI.timeseries('turns', period),
          adminAPI.timeseries('latency', period),
          adminAPI.timeseries('cost', period),
          adminAPI.timeseries('error_rate', period),
          adminAPI.timeseries('feedback', period, 'week'),
          adminAPI.breakdown('intent', period),
          adminAPI.breakdown('airline', period),
          adminAPI.breakdown('node', period),
          adminAPI.breakdown('error', period),
          adminAPI.intentMix(period),
          adminAPI.heatmap(period),
        ]);
      setOv(overview);
      setD({ turns, latency, cost, errRate, feedback, intents, airlines, nodes, errors, mix, heat });
      setError('');
    } catch {
      setError('Không tải được số liệu. Kiểm tra backend đang chạy và tài khoản có quyền admin.');
    }
  }, [period]);

  useEffect(() => {
    load();
    const t = setInterval(load, 60_000); // tự làm mới mỗi 60 giây
    return () => clearInterval(t);
  }, [load]);

  const span = useMemo(() => (ov ? days(ov.period.from, ov.period.to) : []), [ov]);
  const goConversations = (q: Record<string, string>) =>
    router.push(`/admin/conversations?${new URLSearchParams({ ...(period as Record<string, string>), ...q })}`);

  // ── chuẩn bị dữ liệu ─────────────────────────────────────────────────────
  const turnsSeries = useMemo(() => {
    const t = d.turns as { points: Row[]; previous?: Row[] } | undefined;
    if (!t || !span.length) return [];
    const cur = new Map(t.points.map((p) => [String(p.bucket), Number(p.value)]));
    // Lùi theo giờ địa phương (không dùng toISOString: UTC+7 sẽ lệch 1 ngày)
    const prevDays = days(shiftDay(span[0], -span.length), shiftDay(span[0], -1));
    const prev = new Map((t.previous || []).map((p) => [String(p.bucket), Number(p.value)]));
    return span.map((day, i) => ({ day, value: cur.get(day) ?? 0, previous: prev.get(prevDays[i]) ?? 0 }));
  }, [d.turns, span]);

  const byDay = (key: string, fields: string[]) => {
    const t = d[key] as { points: Row[] } | undefined;
    const m = new Map((t?.points || []).map((p) => [String(p.bucket), p]));
    return span.map((day) => {
      const p = m.get(day);
      return Object.fromEntries([['day', day], ...fields.map((f) => [f, p ? Number(p[f]) : null])]);
    });
  };
  const latency = useMemo(() => byDay('latency', ['p50', 'p95']), [d.latency, span]); // eslint-disable-line react-hooks/exhaustive-deps
  const cost = useMemo(() => {
    let total = 0;
    return byDay('cost', ['value']).map((r) => ({ ...r, cumulative: (total += Number(r.value || 0)) }));
  }, [d.cost, span]); // eslint-disable-line react-hooks/exhaustive-deps
  const errRate = useMemo(() => byDay('errRate', ['value']), [d.errRate, span]); // eslint-disable-line react-hooks/exhaustive-deps

  const intents = ((d.intents as Row[]) || []).map((r): Row => ({ ...r, label: INTENT_LABELS[String(r.key)] || String(r.key) }));
  const airlines = ((d.airlines as Row[]) || []).map((r): Row => ({ ...r, label: AIRLINE_NAMES[String(r.key)] || String(r.key) }));
  const nodes = ((d.nodes as Row[]) || []).map((r): Row => ({ ...r, label: NODE_LABELS[String(r.key)] || String(r.key) }));
  const errors = (d.errors as Row[]) || [];

  const mix = useMemo(() => {
    const rows = new Map<string, Row>();
    const keys = new Set<string>();
    ((d.mix as Row[]) || []).forEach((p) => {
      const b = String(p.bucket);
      keys.add(String(p.intent));
      rows.set(b, { ...(rows.get(b) || { bucket: b }), [String(p.intent)]: Number(p.share) });
    });
    return { rows: [...rows.values()], keys: [...keys] };
  }, [d.mix]);

  const satisfaction = useMemo(
    () =>
      (((d.feedback as { points: Row[] })?.points) || []).map((p) => {
        const up = Number(p.up), down = Number(p.down), none = Number(p.none);
        const total = up + down + none || 1;
        return { bucket: p.bucket, up: up / total, down: down / total, none: none / total };
      }),
    [d.feedback],
  );

  const heatOption = useMemo<EChartsOption>(() => {
    const cells = ((d.heat as { dow: number; hour: number; value: number }[]) || []).map((c) => [c.hour, c.dow - 1, c.value]);
    const max = Math.max(1, ...cells.map((c) => Number(c[2])));
    return {
      grid: { left: 36, right: 12, top: 8, bottom: 56 },
      tooltip: {
        formatter: (p: unknown) => {
          const v = (p as { data: number[] }).data;
          return `${DOW[v[1]]}, ${v[0]}h–${v[0] + 1}h: <b>${v[2]}</b> lượt`;
        },
      },
      xAxis: { type: 'category', data: Array.from({ length: 24 }, (_, i) => `${i}h`), splitArea: { show: false },
               axisLabel: { fontSize: 10, interval: 2 }, axisTick: { show: false }, axisLine: { show: false } },
      yAxis: { type: 'category', data: DOW, inverse: true, axisLabel: { fontSize: 11 },
               axisTick: { show: false }, axisLine: { show: false } },
      visualMap: { min: 0, max, calculable: false, orient: 'horizontal', left: 'center', bottom: 4, itemHeight: 120,
                   textStyle: { fontSize: 10 } },
      series: [{ type: 'heatmap', data: cells, itemStyle: { borderWidth: 2, borderRadius: 3 } }],
    };
  }, [d.heat]);

  const k = ov?.kpis;
  const isLoading = !ov && !error;
  const noData = ov != null && (k?.turns.value ?? 0) === 0;

  return (
    <div className="mx-auto max-w-[1400px] space-y-6 p-4 sm:p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-foreground text-xl font-semibold tracking-tight">Tổng quan</h1>
          <p className="text-muted-foreground mt-0.5 text-[13px] tabular-nums">
            {ov ? `${fmtDate(ov.period.from)} – ${fmtDate(ov.period.to)} · so với ${ov.period.days} ngày liền trước` : 'Đang tải…'}
            {' · tự làm mới mỗi 60 giây'}
          </p>
        </div>
        <FilterBar />
      </header>

      {error && (
        <div className="border-destructive/30 bg-destructive/10 text-destructive flex items-center justify-between gap-3 rounded-xl border px-4 py-3 text-[13px]">
          <span>{error}</span>
          <button
            type="button"
            onClick={load}
            className="bg-destructive text-destructive-foreground rounded-lg px-3 py-1 text-[12px] font-semibold transition-opacity hover:opacity-90"
          >
            Thử lại
          </button>
        </div>
      )}

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-7">
        <KpiCard label="Lượt chat" kpi={k?.turns} format={fmtInt} higherIsBetter />
        <KpiCard label="Hội thoại" kpi={k?.conversations} format={fmtInt} higherIsBetter />
        <KpiCard label="Người dùng" kpi={k?.active_users} format={fmtInt} higherIsBetter />
        <KpiCard label="Trả lời được" kpi={k?.answered_rate} format={(v) => fmtPct(v)} higherIsBetter
                 hint="Lượt không lỗi và không rơi vào 'không tìm thấy' ÷ tổng lượt" />
        <KpiCard label="Độ trễ p95" kpi={k?.p95_latency_ms} format={fmtMs} higherIsBetter={false}
                 hint="95% lượt trả lời nhanh hơn con số này" />
        <KpiCard label="Chi phí" kpi={k?.cost_usd} format={fmtUsd} higherIsBetter={false} />
        <KpiCard label="Hài lòng" kpi={k?.satisfaction} format={(v) => fmtPct(v)} higherIsBetter
                 hint="👍 ÷ (👍 + 👎)" />
      </div>

      {noData && (
        <div className="border-border bg-card text-muted-foreground rounded-xl border px-4 py-3 text-[13px]">
          Chưa có lượt chat nào trong khoảng này. Số liệu chỉ được ghi từ ngày triển khai trang admin.
        </div>
      )}

      {isLoading ? (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          {Array.from({ length: 6 }).map((_, idx) => (
            <div key={idx} className="border-border bg-card flex flex-col rounded-2xl border p-4 shadow-sm">
              <div className="bg-muted h-4 w-48 animate-pulse rounded" />
              <div className="bg-muted mt-1.5 h-3 w-72 animate-pulse rounded" />
              <div className="bg-muted/60 mt-3 h-[260px] w-full animate-pulse rounded-xl" />
            </div>
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          <ChartCard title="Lượt chat theo ngày" subtitle="Nét đứt = kỳ trước cùng độ dài · bấm một ngày để xem hội thoại"
                     empty={noData}>
            <ResponsiveContainer>
              <LineChart data={turnsSeries} onClick={(e) => e?.activeLabel && goConversations({ from: String(e.activeLabel), to: String(e.activeLabel) })}>
                {grid}
                <XAxis dataKey="day" tickFormatter={fmtDate} tick={axis} tickLine={false} axisLine={false} minTickGap={16} />
                <YAxis tick={axis} tickLine={false} axisLine={false} allowDecimals={false} width={36} />
                <Tooltip contentStyle={tooltipStyle} labelFormatter={(l) => fmtDate(String(l))} formatter={(v, n) => [fmtInt(Number(v)), n === 'value' ? 'Kỳ này' : 'Kỳ trước']} />
                <Line dataKey="previous" stroke={MUTED} strokeDasharray="4 4" dot={false} strokeWidth={1.5} isAnimationActive={false} />
                <Line dataKey="value" stroke={ACCENT} strokeWidth={2} dot={false} activeDot={{ r: 4 }} isAnimationActive={false} />
              </LineChart>
            </ResponsiveContainer>
          </ChartCard>

          <ChartCard title="Khách hỏi gì nhiều nhất" subtitle="Số lượt theo ý định · bấm một thanh để xem hội thoại" empty={!intents.length}>
            <ResponsiveContainer>
              <BarChart data={intents} layout="vertical" margin={{ left: 8, right: 24 }}>
                <XAxis type="number" tick={axis} tickLine={false} axisLine={false} allowDecimals={false} />
                <YAxis type="category" dataKey="label" tick={axis} tickLine={false} axisLine={false} width={110} />
                <Tooltip contentStyle={tooltipStyle} formatter={(v) => [fmtInt(Number(v)), 'Lượt']} cursor={{ fill: 'var(--muted)' }} />
                <Bar dataKey="value" fill={ACCENT} radius={[0, 6, 6, 0]} cursor="pointer"
                     onClick={(row) => goConversations({ intent: String((row as unknown as Row).key) })} />
              </BarChart>
            </ResponsiveContainer>
          </ChartCard>

          <ChartCard title="Cơ cấu nhu cầu theo tuần" subtitle="Tỷ lệ từng ý định trong mỗi tuần (cộng lại 100%)" empty={!mix.rows.length}>
            <ResponsiveContainer>
              <BarChart data={mix.rows}>
                {grid}
                <XAxis dataKey="bucket" tickFormatter={(v) => `Tuần ${fmtDate(String(v))}`} tick={axis} tickLine={false} axisLine={false} />
                <YAxis tickFormatter={(v) => fmtPct(Number(v))} tick={axis} tickLine={false} axisLine={false} width={44} domain={[0, 1]} />
                <Tooltip contentStyle={tooltipStyle} formatter={(v, n) => [fmtPct(Number(v)), INTENT_LABELS[String(n)] || n]} labelFormatter={(l) => `Tuần ${fmtDate(String(l))}`} />
                <Legend formatter={(v) => INTENT_LABELS[String(v)] || v} wrapperStyle={{ fontSize: 12 }} />
                {mix.keys.map((key, i) => (
                  <Bar key={key} dataKey={key} stackId="mix" fill={INTENT_COLORS[i % INTENT_COLORS.length]} isAnimationActive={false} />
                ))}
              </BarChart>
            </ResponsiveContainer>
          </ChartCard>

          <ChartCard title="Câu hỏi theo hãng" subtitle="Số lượt có nhắc tới từng hãng (một lượt có thể nhắc nhiều hãng)" empty={!airlines.length}>
            <ResponsiveContainer>
              <PieChart>
                {/* % ghi ở chú thích dưới vòng, không đặt nhãn ngoài vòng: nhãn ngoài bị cắt ở mép trên khung biểu đồ */}
                <Pie data={airlines} dataKey="value" nameKey="label" innerRadius="55%" outerRadius="80%" paddingAngle={2}
                     isAnimationActive={false}>
                  {airlines.map((a) => <Cell key={String(a.key)} fill={AIRLINE_COLORS[String(a.key)] || MUTED} />)}
                </Pie>
                <Tooltip contentStyle={tooltipStyle} formatter={(v) => [fmtInt(Number(v)), 'Lượt']} />
                <Legend iconType="circle" wrapperStyle={{ fontSize: 12 }}
                        formatter={(name) => `${name} ${fmtPct(airlineShare(airlines, String(name)))}`} />
              </PieChart>
            </ResponsiveContainer>
          </ChartCard>

          <ChartCard title="Độ trễ trả lời" subtitle={`p50 = lượt thường gặp, p95 = lượt chậm · vạch cảnh báo = mục tiêu ${LATENCY_TARGET_MS / 1000} giây`} empty={noData}>
            <ResponsiveContainer>
              <LineChart data={latency}>
                {grid}
                <XAxis dataKey="day" tickFormatter={fmtDate} tick={axis} tickLine={false} axisLine={false} minTickGap={16} />
                <YAxis tickFormatter={(v) => `${+(Number(v) / 1000).toFixed(1)}s`} tick={axis} tickLine={false} axisLine={false} width={36} />
                <Tooltip contentStyle={tooltipStyle} labelFormatter={(l) => fmtDate(String(l))} formatter={(v, n) => [fmtMs(Number(v)), String(n).toUpperCase()]} />
                <ReferenceLine y={LATENCY_TARGET_MS} stroke={BAD} strokeDasharray="4 4" />
                <Line dataKey="p50" stroke={ACCENT_SOFT} strokeWidth={2} dot={false} connectNulls isAnimationActive={false} />
                <Line dataKey="p95" stroke={ACCENT} strokeWidth={2} dot={false} connectNulls isAnimationActive={false} />
                <Legend formatter={(v) => String(v).toUpperCase()} wrapperStyle={{ fontSize: 12 }} />
              </LineChart>
            </ResponsiveContainer>
          </ChartCard>

          <ChartCard title="Node nào tốn thời gian nhất" subtitle="Thời gian trung bình mỗi lần chạy node" empty={!nodes.length}>
            <ResponsiveContainer>
              <BarChart data={nodes} layout="vertical" margin={{ left: 8, right: 24 }}>
                <XAxis type="number" tickFormatter={(v) => fmtMs(Number(v))} tick={axis} tickLine={false} axisLine={false} />
                <YAxis type="category" dataKey="label" tick={axis} tickLine={false} axisLine={false} width={120} />
                <Tooltip contentStyle={tooltipStyle} formatter={(v) => [fmtMs(Number(v)), 'Trung bình']} cursor={{ fill: 'var(--muted)' }} />
                <Bar dataKey="value" fill={ACCENT} radius={[0, 6, 6, 0]} isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </ChartCard>

          <ChartCard title="Chi phí OpenAI" subtitle="Cột = chi phí từng ngày · đường = cộng dồn trong kỳ (trục phải)" empty={noData}>
            <ResponsiveContainer>
              <ComposedChart data={cost}>
                {grid}
                <XAxis dataKey="day" tickFormatter={fmtDate} tick={axis} tickLine={false} axisLine={false} minTickGap={16} />
                <YAxis yAxisId="d" tickFormatter={(v) => `$${Number(v).toFixed(2)}`} tick={axis} tickLine={false} axisLine={false} width={48} />
                <YAxis yAxisId="c" orientation="right" tickFormatter={(v) => `$${Number(v).toFixed(2)}`} tick={axis} tickLine={false} axisLine={false} width={48} />
                <Tooltip contentStyle={tooltipStyle} labelFormatter={(l) => fmtDate(String(l))} formatter={(v, n) => [fmtUsd(Number(v)), n === 'value' ? 'Trong ngày' : 'Cộng dồn']} />
                <Bar yAxisId="d" dataKey="value" fill={ACCENT_SOFT} radius={[4, 4, 0, 0]} isAnimationActive={false} />
                <Line yAxisId="c" dataKey="cumulative" stroke={ACCENT} strokeWidth={2} dot={false} isAnimationActive={false} />
              </ComposedChart>
            </ResponsiveContainer>
          </ChartCard>

          <ChartCard title="Tỷ lệ lỗi theo ngày" subtitle="Lượt có lỗi ÷ tổng lượt · bấm một ngày để xem hội thoại lỗi" empty={noData}>
            <ResponsiveContainer>
              <LineChart data={errRate} onClick={(e) => e?.activeLabel && goConversations({ from: String(e.activeLabel), to: String(e.activeLabel), outcome: 'error' })}>
                {grid}
                <XAxis dataKey="day" tickFormatter={fmtDate} tick={axis} tickLine={false} axisLine={false} minTickGap={16} />
                <YAxis tickFormatter={(v) => fmtPct(Number(v))} tick={axis} tickLine={false} axisLine={false} width={44} />
                <Tooltip contentStyle={tooltipStyle} labelFormatter={(l) => fmtDate(String(l))} formatter={(v) => [fmtPct(Number(v), 1), 'Tỷ lệ lỗi']} />
                <Line dataKey="value" stroke={BAD} strokeWidth={2} dot={false} connectNulls isAnimationActive={false} />
              </LineChart>
            </ResponsiveContainer>
          </ChartCard>

          <ChartCard title="Loại lỗi gặp nhiều nhất" subtitle="Bấm một thanh để xem các hội thoại có lỗi" empty={!errors.length}>
            <ResponsiveContainer>
              <BarChart data={errors} layout="vertical" margin={{ left: 8, right: 24 }}>
                <XAxis type="number" tick={axis} tickLine={false} axisLine={false} allowDecimals={false} />
                <YAxis type="category" dataKey="key" tick={axis} tickLine={false} axisLine={false} width={150} />
                <Tooltip contentStyle={tooltipStyle} formatter={(v) => [fmtInt(Number(v)), 'Lượt']} cursor={{ fill: 'var(--muted)' }} />
                <Bar dataKey="value" fill={BAD} radius={[0, 6, 6, 0]} cursor="pointer" onClick={() => goConversations({ outcome: 'error' })} />
              </BarChart>
            </ResponsiveContainer>
          </ChartCard>

          <ChartCard title="Khách hài lòng không" subtitle="Tỷ lệ 👍 / 👎 / không đánh giá theo tuần (cộng lại 100%)" empty={!satisfaction.length}>
            <ResponsiveContainer>
              <BarChart data={satisfaction}>
                {grid}
                <XAxis dataKey="bucket" tickFormatter={(v) => `Tuần ${fmtDate(String(v))}`} tick={axis} tickLine={false} axisLine={false} />
                <YAxis tickFormatter={(v) => fmtPct(Number(v))} tick={axis} tickLine={false} axisLine={false} width={44} domain={[0, 1]} />
                <Tooltip contentStyle={tooltipStyle} formatter={(v, n) => [fmtPct(Number(v)), { up: '👍', down: '👎', none: 'Không đánh giá' }[String(n)] || n]} />
                <Legend formatter={(v) => ({ up: '👍 Hữu ích', down: '👎 Chưa tốt', none: 'Không đánh giá' })[String(v)] || v} wrapperStyle={{ fontSize: 12 }} />
                <Bar dataKey="up" stackId="f" fill={GOOD} isAnimationActive={false} />
                <Bar dataKey="down" stackId="f" fill={BAD} isAnimationActive={false} />
                <Bar dataKey="none" stackId="f" fill="var(--border)" isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </ChartCard>

          <ChartCard title="Giờ cao điểm" subtitle="Số lượt theo giờ × thứ (giờ Việt Nam) · ô càng đậm càng đông" height={300}
                     className="xl:col-span-2" empty={!((d.heat as unknown[]) || []).length}>
            <EChart option={heatOption} />
          </ChartCard>
        </div>
      )}
      <p className="text-muted-foreground pb-4 text-[11px]">
        Màu biểu đồ tự động đồng bộ từ hệ biến <code className="font-mono">--chart-1</code> đến <code className="font-mono">--chart-5</code> và <code className="font-mono">--destructive</code> theo chế độ giao diện.
      </p>
    </div>
  );
}

/** Bọc trang trong Suspense vì đọc tham số URL. */
export default function AdminOverviewPage() {
  return (
    <Suspense>
      <Dashboard />
    </Suspense>
  );
}

/** Tỷ lệ lượt của 1 hãng (theo nhãn) trên tổng — chú thích biểu đồ "Câu hỏi theo hãng". */
function airlineShare(rows: { label?: unknown; value?: unknown }[], label: string): number {
  const total = rows.reduce((sum, row) => sum + Number(row.value || 0), 0);
  const row = rows.find((item) => String(item.label) === label);
  return total > 0 && row ? Number(row.value || 0) / total : 0;
}
