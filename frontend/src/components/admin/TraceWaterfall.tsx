import type { NodeSpan } from '@/types/Admin';
import { ACCENT, BAD, NODE_LABELS, fmtMs } from './format';

/** Gantt: mỗi node một hàng, thanh ngang từ lúc bắt đầu tới lúc kết thúc (tính từ đầu lượt). Node lỗi tô đỏ. */
export default function TraceWaterfall({ spans, total }: { spans: NodeSpan[]; total: number }) {
  const end = Math.max(total, ...spans.map((s) => s.end_ms), 1);
  return (
    <div className="space-y-1.5">
      {spans.map((s, i) => {
        const left = (s.start_ms / end) * 100;
        const width = Math.max(((s.end_ms - s.start_ms) / end) * 100, 0.6);
        return (
          <div key={`${s.node}-${i}`} className="grid grid-cols-[130px_1fr_64px] items-center gap-2 text-[12px]">
            <span className="truncate text-slate-600" title={s.node}>{NODE_LABELS[s.node] || s.node}</span>
            <div className="relative h-4 rounded bg-slate-100">
              <div
                className="absolute top-0 h-4 rounded"
                style={{ left: `${left}%`, width: `${width}%`, background: s.error ? BAD : ACCENT }}
                title={s.error || `${s.start_ms}–${s.end_ms} ms`}
              />
            </div>
            <span className={`text-right tabular-nums ${s.error ? 'text-red-600' : 'text-slate-500'}`}>
              {fmtMs(s.end_ms - s.start_ms)}
            </span>
          </div>
        );
      })}
      <div className="grid grid-cols-[130px_1fr_64px] gap-2 text-[11px] text-slate-400">
        <span />
        <div className="flex justify-between"><span>0</span><span>{fmtMs(end)}</span></div>
        <span />
      </div>
    </div>
  );
}
