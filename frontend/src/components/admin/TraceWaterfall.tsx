import type { NodeSpan } from '@/types/Admin';
import { ACCENT, BAD, NODE_LABELS, fmtMs } from './format';

/** Gantt: mỗi node một hàng, thanh ngang từ lúc bắt đầu tới lúc kết thúc (tính từ đầu lượt). Node lỗi tô đỏ. */
export default function TraceWaterfall({ spans, total }: { spans: NodeSpan[]; total: number }) {
  if (!spans.length) {
    return (
      <div className="border-border bg-muted/50 text-muted-foreground rounded-xl border px-3.5 py-3 text-[12px]">
        Không có dữ liệu node span cho lượt này.
      </div>
    );
  }
  const end = Math.max(total, ...spans.map((s) => s.end_ms), 1);
  return (
    <div className="border-border bg-card space-y-2 rounded-xl border p-3">
      {spans.map((s, i) => {
        const left = (s.start_ms / end) * 100;
        const width = Math.max(((s.end_ms - s.start_ms) / end) * 100, 1);
        return (
          <div key={`${s.node}-${i}`} className="grid grid-cols-[125px_1fr_68px] items-center gap-2.5 text-[12px]">
            <span className="text-foreground truncate font-medium" title={s.node}>
              {NODE_LABELS[s.node] || s.node}
            </span>
            <div className="bg-muted relative h-3.5 overflow-hidden rounded-md">
              <div
                className="absolute top-0 h-full rounded-md transition-all"
                style={{ left: `${left}%`, width: `${width}%`, background: s.error ? BAD : ACCENT }}
                title={s.error || `${s.start_ms}–${s.end_ms} ms`}
              />
            </div>
            <span
              className={`text-right font-mono text-[11.5px] font-medium tabular-nums ${
                s.error ? 'text-destructive font-semibold' : 'text-muted-foreground'
              }`}
            >
              {fmtMs(s.end_ms - s.start_ms)}
            </span>
          </div>
        );
      })}
      <div className="border-border/60 text-muted-foreground grid grid-cols-[125px_1fr_68px] gap-2.5 border-t pt-1.5 text-[11px] tabular-nums">
        <span />
        <div className="flex justify-between">
          <span>0 ms</span>
          <span>{fmtMs(end)}</span>
        </div>
        <span />
      </div>
    </div>
  );
}
