'use client';
/** Trang admin Pipeline: trạng thái worker, form xếp hàng lần chạy, lịch sử chạy, báo cáo kho tri thức. */

import { useCallback, useState } from 'react';
import Link from 'next/link';
import { RefreshCw } from 'lucide-react';
import { adminAPI, errorText } from '@/services/adminAPI';
import type { RunConflict, RunSummary } from '@/types/Admin';
import Notice, { RunConflictNotice } from '@/components/admin/Notice';
import { AdminButton } from '@/components/admin/Modal';
import KbReportTable from '@/components/admin/pipeline/KbReportTable';
import RunForm from '@/components/admin/pipeline/RunForm';
import RunsTable from '@/components/admin/pipeline/RunsTable';
import WorkerCard from '@/components/admin/pipeline/WorkerCard';
import { useAsync, usePolling } from '@/components/admin/useAsync';
import { ACTIVE_RUN_STATUSES, workerLaunchText } from '@/components/admin/format';
import { notify } from '@/lib/notify';

// có run đang chờ / đang chạy → cập nhật tiến độ nhanh; rảnh → chỉ để biết worker còn sống (nhịp 10 s)
const POLL_ACTIVE_MS = 3000;
const POLL_IDLE_MS = 15000;
const HISTORY_LIMIT = 30;

/** Ghép thẻ worker, form chạy, bảng lịch sử và bảng báo cáo; tự làm mới khi có lần chạy. */
export default function PipelinePage() {
  const worker = useAsync(adminAPI.workerStatus);
  const loadRuns = useCallback(() => adminAPI.runs({ limit: HISTORY_LIMIT }), []);
  const runs = useAsync(loadRuns);
  const report = useAsync(adminAPI.kbReport);
  const settings = useAsync(adminAPI.pipelineSettings);
  const [conflict, setConflict] = useState<RunConflict | null>(null);
  const [notice, setNotice] = useState<{ text: React.ReactNode; tone: 'error' | 'success' } | null>(null);
  const [cancelling, setCancelling] = useState(false);

  // run mới nhất còn đang chờ / chạy (bảng xếp mới nhất trước)
  const activeRun = runs.data?.find((run) => ACTIVE_RUN_STATUSES.includes(run.status));
  const refresh = useCallback(() => {
    worker.reload();
    runs.reload();
  }, [worker, runs]);
  usePolling(refresh, activeRun ? POLL_ACTIVE_MS : POLL_IDLE_MS, true);

  const cancel = async (run: RunSummary) => {
    const what = run.status === 'queued' ? 'Bỏ lần chạy đang chờ' : 'Huỷ lần chạy đang chạy (dừng sau lô hiện tại, phần đã xong được giữ)';
    if (!window.confirm(`${what}?`)) return;
    setCancelling(true);
    try {
      await adminAPI.cancelRun(run.id);
      notify.info(`Đã gửi yêu cầu dừng lượt chạy ${run.id.slice(0, 8)}`);
      refresh();
    } catch (e) {
      const err = errorText(e);
      setNotice({ text: err, tone: 'error' });
      notify.error('Không thể huỷ lượt chạy pipeline', { description: err });
    } finally {
      setCancelling(false);
    }
  };

  const queued = (run: RunSummary) => {
    setConflict(null);
    notify.success(`Đã xếp hàng pipeline (${run.id.slice(0, 8)})`);
    setNotice({
      tone: 'success',
      text: (
        <>
          Đã xếp hàng{' '}
          <Link href={`/admin/pipeline/runs/${run.id}`} className="font-mono font-semibold underline">
            {run.id.slice(0, 8)}
          </Link>
          . {workerLaunchText(run.worker)}
        </>
      ),
    });
    refresh();
  };

  return (
    <div className="mx-auto max-w-[1200px] space-y-5 p-4 sm:p-6">
      <header>
        <h1 className="text-foreground text-xl font-semibold tracking-tight">Pipeline kho tri thức</h1>
        <p className="text-muted-foreground mt-0.5 text-[13px]">
          Xếp hàng chạy nền — worker (tiến trình riêng) lấy ra chạy, mỗi lúc 1 lần. Log & tiến độ cập nhật trực tiếp.
        </p>
      </header>

      <RunConflictNotice conflict={conflict} onClose={() => setConflict(null)} />
      <Notice text={notice?.text} tone={notice?.tone} onClose={() => setNotice(null)} />

      <WorkerCard worker={worker.data} error={worker.error} activeRun={activeRun} onCancel={cancel} cancelling={cancelling} />

      <RunForm
        kbRerunEnabled={settings.data?.kb_rerun_enabled ?? false}
        onQueued={queued}
        onConflict={setConflict}
        onError={(text) => setNotice({ text, tone: 'error' })}
      />

      <section className="space-y-2">
        <h2 className="text-foreground text-[14px] font-semibold">Lịch sử chạy</h2>
        <RunsTable runs={runs.data} loading={runs.loading} error={runs.error} />
      </section>

      <section className="space-y-2">
        <div className="flex items-center justify-between">
          <h2 className="text-foreground text-[14px] font-semibold">Tổng quan kho tri thức</h2>
          <AdminButton onClick={() => report.reload()} disabled={report.loading}>
            <RefreshCw size={13} className={report.loading ? 'animate-spin' : ''} /> Tải lại
          </AdminButton>
        </div>
        <KbReportTable report={report.data} loading={report.loading} error={report.error} />
      </section>
    </div>
  );
}
