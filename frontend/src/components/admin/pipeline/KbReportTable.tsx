import type { KbReport } from '@/types/Admin';
import { CATEGORY_LABELS, STAGING_STATUS_STYLE, fmtInt } from '../format';

const NOT_FETCHED = 'chưa tải';
// thứ tự cột theo luồng pipeline; trạng thái lạ (nếu có) xếp cuối
const STATUS_ORDER = [NOT_FETCHED, 'FETCHED', 'EXTRACTED', 'FORMATTED', 'NEEDS_REVIEW', 'CHUNKED', 'INDEXED', 'SKIPPED', 'ERROR'];

/** Bảng category × trạng thái (cùng số liệu với lệnh `report` của CLI) — chỉ URL đang bật. */
export default function KbReportTable({ report, loading, error }: { report: KbReport | undefined; loading: boolean; error?: string }) {
  if (error) return <p className="rounded-2xl border border-red-200 bg-red-50 p-4 text-[13px] text-red-700">{error}</p>;
  if (!report) {
    return <div className={`h-40 rounded-2xl border border-slate-200 bg-white ${loading ? 'animate-pulse' : ''}`} />;
  }
  const counts = new Map<string, Map<string, number>>();
  for (const row of report.rows) {
    const status = row.status || NOT_FETCHED;
    const byStatus = counts.get(row.category) || new Map<string, number>();
    byStatus.set(status, (byStatus.get(status) || 0) + row.count);
    counts.set(row.category, byStatus);
  }
  const present = new Set(report.rows.map((row) => row.status || NOT_FETCHED));
  const statuses = [...STATUS_ORDER.filter((status) => present.has(status)), ...[...present].filter((s) => !STATUS_ORDER.includes(s))];
  const categories = [...counts.keys()].sort();
  const total = (byStatus: Map<string, number>) => [...byStatus.values()].reduce((sum, value) => sum + value, 0);

  return (
    <div className="space-y-2">
      <div className="overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm">
        <table className="w-full text-[12.5px]">
          <thead className="bg-slate-50 text-[11.5px] text-slate-500">
            <tr>
              <th className="px-3 py-2 text-left font-medium">Category</th>
              {statuses.map((status) => (
                <th key={status} className="px-3 py-2 text-right font-medium whitespace-nowrap">
                  {STAGING_STATUS_STYLE[status]?.label || status}
                </th>
              ))}
              <th className="px-3 py-2 text-right font-medium">Tổng</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {!categories.length && (
              <tr>
                <td colSpan={statuses.length + 2} className="px-4 py-8 text-center text-slate-400">
                  Chưa có URL nào đang bật
                </td>
              </tr>
            )}
            {categories.map((category) => {
              const byStatus = counts.get(category)!;
              return (
                <tr key={category}>
                  <td className="px-3 py-2 font-medium text-slate-700">{CATEGORY_LABELS[category] || category}</td>
                  {statuses.map((status) => (
                    <td key={status} className={`px-3 py-2 text-right tabular-nums ${byStatus.get(status) ? '' : 'text-slate-300'}`}>
                      {fmtInt(byStatus.get(status) || 0)}
                    </td>
                  ))}
                  <td className="px-3 py-2 text-right font-semibold tabular-nums">{fmtInt(total(byStatus))}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="text-[12px] text-slate-500">
        Chunk: {fmtInt(report.n_chunks)} (đã nạp Qdrant {fmtInt(report.n_indexed)}) · Token LLM đã dùng: {fmtInt(report.tokens)} ·
        Cần xem lại: {fmtInt(report.needs_review.length)} · Lỗi: {fmtInt(report.errors.length)}
      </p>
    </div>
  );
}
