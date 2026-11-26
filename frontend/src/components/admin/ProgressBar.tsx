import type { RunProgress } from '@/types/Admin';
import { STAGE_LABELS, fmtInt } from './format';

/** Tiến độ bước đang chạy (pipeline_runs.progress). Chưa biết tổng → vạch chạy qua lại. */
export default function ProgressBar({ progress }: { progress: RunProgress | null | undefined }) {
  if (!progress) return <p className="text-muted-foreground text-[12px]">Chưa có tiến độ</p>;
  const { stage, done, total } = progress;
  const percent = total ? Math.min(100, Math.round((done / total) * 100)) : null;
  return (
    <div className="space-y-1">
      <div className="text-foreground flex justify-between text-[12px]">
        <span className="font-medium">{STAGE_LABELS[stage] || stage}</span>
        <span className="text-muted-foreground font-mono tabular-nums">
          {total ? `${fmtInt(done)}/${fmtInt(total)} (${percent}%)` : `${fmtInt(done)} / ?`}
        </span>
      </div>
      <div className="bg-muted h-2 overflow-hidden rounded-full">
        {percent != null ? (
          <div className="bg-primary h-full rounded-full transition-[width] duration-500" style={{ width: `${percent}%` }} />
        ) : (
          <div className="bg-primary/60 h-full w-1/3 animate-pulse rounded-full" />
        )}
      </div>
    </div>
  );
}
