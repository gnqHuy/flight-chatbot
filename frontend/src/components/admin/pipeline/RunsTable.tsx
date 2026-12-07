/** Bảng lịch sử các lần chạy pipeline. */
import Link from 'next/link';
import type { RunRow } from '@/types/Admin';
import StatusBadge from '../StatusBadge';
import TableState from '../TableState';
import { RUN_STATUS_STYLE, STAGE_LABELS, fmtDateTime, fmtDuration, fmtInt } from '../format';

const COLUMNS = 7;

/** Lịch sử các lần chạy (mới nhất trước). Bấm vào dòng → trang chi tiết run. */
export default function RunsTable({ runs, loading, error }: { runs: RunRow[] | undefined; loading: boolean; error?: string }) {
  return (
    <div className="border-border bg-card overflow-x-auto rounded-2xl border shadow-sm">
      <table className="w-full text-left text-[13px]">
        <thead className="border-border bg-muted/60 text-muted-foreground border-b text-[11.5px] uppercase tracking-wider">
          <tr>
            <th className="px-4 py-2.5 font-semibold">Trạng thái</th>
            <th className="px-4 py-2.5 font-semibold">Nội dung</th>
            <th className="px-4 py-2.5 font-semibold">Bắt đầu</th>
            <th className="px-4 py-2.5 font-semibold">Kết thúc</th>
            <th className="px-4 py-2.5 font-semibold">Thời lượng</th>
            <th className="px-4 py-2.5 text-right font-semibold">Token LLM</th>
            <th className="px-4 py-2.5 font-semibold">Người chạy</th>
          </tr>
        </thead>
        <tbody className="divide-border/50 divide-y">
          <TableState colSpan={COLUMNS} loading={loading} error={error} rows={runs?.length} emptyText="Chưa có lần chạy nào" />
          {runs?.map((run) => (
            <tr key={run.id} className="hover:bg-muted/50 transition-colors">
              <td className="px-4 py-2.5">
                <Link href={`/admin/pipeline/runs/${run.id}`} className="flex items-center gap-2">
                  <StatusBadge value={run.status} styles={RUN_STATUS_STYLE} />
                  <span className="text-muted-foreground font-mono text-[11px]">{run.id.slice(0, 8)}</span>
                </Link>
              </td>
              <td className="text-foreground max-w-[320px] truncate px-4 py-2.5">{describeRun(run)}</td>
              <td className="text-muted-foreground px-4 py-2.5 whitespace-nowrap tabular-nums">{fmtDateTime(run.started_at)}</td>
              <td className="text-muted-foreground px-4 py-2.5 whitespace-nowrap tabular-nums">{fmtDateTime(run.finished_at)}</td>
              <td className="text-muted-foreground px-4 py-2.5 whitespace-nowrap tabular-nums">
                {run.status === 'queued' ? '—' : fmtDuration(run.started_at, run.finished_at)}
              </td>
              <td className="text-foreground px-4 py-2.5 text-right font-mono text-[12.5px] tabular-nums">{fmtInt(run.llm_tokens_used)}</td>
              <td className="text-muted-foreground px-4 py-2.5">
                {run.requester_email || (run.params?.source === 'cli' || !run.params ? 'CLI (terminal)' : '—')}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** "Chunk → Nạp Qdrant · VN · 1 URL" */
export function describeRun(run: Pick<RunRow, 'params' | 'pipeline_type'>): string {
  const params = run.params;
  if (!params) return run.pipeline_type === 'promo' ? 'Đồng bộ khuyến mãi' : run.pipeline_type;
  const parts = [params.kind === 'promo' ? 'Đồng bộ khuyến mãi' : params.stages.map((stage) => STAGE_LABELS[stage] || stage).join(' → ')];
  if (params.airlines?.length) parts.push(params.airlines.join(', '));
  if (params.categories?.length) parts.push(params.categories.join(', '));
  if (params.url_ids?.length) parts.push(`${params.url_ids.length} URL`);
  if (params.force) parts.push('force');
  return parts.join(' · ');
}
