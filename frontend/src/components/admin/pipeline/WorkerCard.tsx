'use client';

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
    <section className="grid gap-4 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm md:grid-cols-[260px_1fr]">
      <div className="space-y-1 md:border-r md:border-slate-100 md:pr-4">
        <p className="text-[12px] font-medium tracking-wide text-slate-500 uppercase">Worker</p>
        {error ? (
          <p className="text-[13px] text-red-600">{error}</p>
        ) : !worker ? (
          <div className="h-5 w-32 animate-pulse rounded bg-slate-100" />
        ) : (
          <>
            <p className={`flex items-center gap-2 text-[15px] font-semibold ${worker.alive ? 'text-emerald-700' : 'text-red-600'}`}>
              {worker.alive ? <Activity size={16} /> : <CircleOff size={16} />}
              {worker.alive ? 'Đang chạy' : 'Không hoạt động'}
            </p>
            <p className="text-[12px] text-slate-500">Nhịp gần nhất: {fmtDateTime(worker.last_heartbeat)}</p>
            {worker.worker_id && <p className="truncate font-mono text-[11px] text-slate-400">{worker.worker_id}</p>}
            {!worker.alive && (
              <p className="pt-1 text-[12px] text-slate-500">
                Bật bằng: <code className="rounded bg-slate-100 px-1">python -m app.services.data_pipeline worker</code>
              </p>
            )}
          </>
        )}
      </div>

      <div className="min-w-0 space-y-2">
        <p className="text-[12px] font-medium tracking-wide text-slate-500 uppercase">Lần chạy hiện tại</p>
        {!activeRun ? (
          <p className="text-[13px] text-slate-400">Không có lần chạy nào đang chờ / đang chạy</p>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge value={activeRun.status} styles={RUN_STATUS_STYLE} />
              <Link href={`/admin/pipeline/runs/${activeRun.id}`} className="font-mono text-[12px] text-primary hover:underline">
                {activeRun.id.slice(0, 8)}
              </Link>
              <span className="text-[12px] text-slate-500">
                {activeRun.params?.kind === 'promo' ? 'Đồng bộ khuyến mãi' : activeRun.params?.stages.join(' → ')} ·{' '}
                {fmtDuration(activeRun.started_at)}
              </span>
              {activeRun.cancel_requested && <span className="text-[12px] text-amber-700">đã yêu cầu huỷ — chờ xong lô hiện tại…</span>}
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
              <p className="text-[12px] text-slate-500">Đang chờ worker lấy ra chạy…</p>
            )}
          </>
        )}
      </div>
    </section>
  );
}
