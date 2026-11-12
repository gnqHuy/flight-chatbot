import type { RunProgress } from '@/types/Admin';
import { STAGE_LABELS, fmtInt } from './format';

/** Tiến độ bước đang chạy (pipeline_runs.progress). Chưa biết tổng → vạch chạy qua lại. */
export default function ProgressBar({ progress }: { progress: RunProgress | null | undefined }) {
  if (!progress) return <p className="text-[12px] text-slate-400">Chưa có tiến độ</p>;
  const { stage, done, total } = progress;
  const percent = total ? Math.min(100, Math.round((done / total) * 100)) : null;
  return (
    <div className="space-y-1">
      <div className="flex justify-between text-[12px] text-slate-600">
        <span className="font-medium">{STAGE_LABELS[stage] || stage}</span>
        <span className="tabular-nums">
          {total ? `${fmtInt(done)}/${fmtInt(total)} (${percent}%)` : `${fmtInt(done)} / ?`}
        </span>
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-slate-100">
        {percent != null ? (
          <div className="h-full rounded-full bg-primary transition-[width] duration-500" style={{ width: `${percent}%` }} />
        ) : (
          <div className="h-full w-1/3 animate-pulse rounded-full bg-primary/60" />
        )}
      </div>
    </div>
  );
}
