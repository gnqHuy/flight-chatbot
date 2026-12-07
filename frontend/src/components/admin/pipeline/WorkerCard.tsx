'use client';
/** Thẻ trạng thái worker pipeline và lần chạy hiện tại. */

import Link from 'next/link';
import { Activity, CircleOff, XCircle } from 'lucide-react';
import type { RunSummary, WorkerStatus } from '@/types/Admin';
import ProgressBar from '../ProgressBar';
import StatusBadge from '../StatusBadge';
import { AdminButton } from '../Modal';
import { RUN_STATUS_STYLE, fmtDateTime, fmtDuration } from '../format';

type Props = {
  worker: WorkerStatus | undefined;
  /** run đang chạy / đang chờ (lấy từ lịch sử — worker chỉ biết run nó đang chạy) */
  activeRun: RunSummary | undefined;
  error?: string;
  onCancel: (run: RunSummary) => void;
  cancelling: boolean;
};

/** Worker còn sống không + run đang chạy (tiến độ, nút Huỷ). */
export default function WorkerCard({ worker, activeRun, error, onCancel, cancelling }: Props) {
  return (
    <section className="border-border bg-card grid gap-4 rounded-2xl border p-4 shadow-sm md:grid-cols-[260px_1fr]">
      <div className=" md:border-border/60 space-y-1 md:border-r md:pr-4">
        <p className="text-muted-foreground text-[11.5px] font-semibold tracking-wider uppercase">Worker</p>
        {error ? (
          <p className="text-destructive text-[13px]">{error}</p>
        ) : !worker ? (
          <div className="bg-muted h-5 w-32 animate-pulse rounded" />
        ) : (
          <>
            <p className={`flex items-center gap-2 text-[15px] font-semibold ${worker.alive ? 'text-primary' : 'text-destructive'}`}>
              {worker.alive ? <Activity size={16} /> : <CircleOff size={16} />}
              {worker.alive ? 'Đang chạy' : 'Không hoạt động'}
            </p>
            <p className="text-muted-foreground text-[12px] tabular-nums">Nhịp gần nhất: {fmtDateTime(worker.last_heartbeat)}</p>
            {worker.worker_id && <p className="text-muted-foreground/70 truncate font-mono text-[11px]">{worker.worker_id}</p>}
            {!worker.alive && (
              <p className="text-muted-foreground pt-1 text-[12px]">
                Bật bằng: <code className="bg-muted text-foreground rounded px-1 font-mono">python -m app.services.data_pipeline worker</code>
              </p>
            )}
          </>
        )}
      </div>

      <div className="min-w-0 space-y-2">
        <p className="text-muted-foreground text-[11.5px] font-semibold tracking-wider uppercase">Lần chạy hiện tại</p>
        {!activeRun ? (
          <p className="text-muted-foreground text-[13px]">Không có lần chạy nào đang chờ / đang chạy</p>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge value={activeRun.status} styles={RUN_STATUS_STYLE} />
              <Link href={`/admin/pipeline/runs/${activeRun.id}`} className="text-primary font-mono text-[12px] hover:underline">
                {activeRun.id.slice(0, 8)}
              </Link>
              <span className="text-muted-foreground text-[12px] tabular-nums">
                {activeRun.params?.kind === 'promo' ? 'Đồng bộ khuyến mãi' : activeRun.params?.stages.join(' → ')} ·{' '}
                {fmtDuration(activeRun.started_at)}
              </span>
              {activeRun.cancel_requested && (
                <span className="text-accent text-[12px] font-medium">đã yêu cầu huỷ — chờ xong lô hiện tại…</span>
              )}
              <AdminButton
                variant="danger"
                className="ml-auto"
                disabled={cancelling || activeRun.cancel_requested}
                onClick={() => onCancel(activeRun)}
              >
                <XCircle size={14} /> Huỷ
              </AdminButton>
            </div>
            {activeRun.status === 'running' ? (
              <ProgressBar progress={activeRun.progress} />
            ) : (
              <p className="text-muted-foreground text-[12px]">Đang chờ worker lấy ra chạy…</p>
            )}
          </>
        )}
      </div>
    </section>
  );
}
