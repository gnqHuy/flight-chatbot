/** Bảng báo cáo trạng thái kho tri thức theo loại trang. */
import type { KbReport } from '@/types/Admin';
import { CATEGORY_LABELS, STAGING_STATUS_STYLE, fmtInt } from '../format';

const NOT_FETCHED = 'chưa tải';
// thứ tự cột theo luồng pipeline; trạng thái lạ (nếu có) xếp cuối
const STATUS_ORDER = [NOT_FETCHED, 'FETCHED', 'EXTRACTED', 'FORMATTED', 'NEEDS_REVIEW', 'CHUNKED', 'INDEXED', 'SKIPPED', 'ERROR'];

/** Bảng category × trạng thái (số liệu từ GET /admin/pipeline/report) — chỉ URL đang bật. */
export default function KbReportTable({ report, loading, error }: { report: KbReport | undefined; loading: boolean; error?: string }) {
  if (error) return <p className="border-destructive/30 bg-destructive/10 text-destructive rounded-2xl border p-4 text-[13px]">{error}</p>;
  if (!report) {
    return <div className={`border-border bg-card h-40 rounded-2xl border ${loading ? 'animate-pulse' : ''}`} />;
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
      <div className="border-border bg-card overflow-x-auto rounded-2xl border shadow-sm">
        <table className="w-full text-[12.5px]">
          <thead className="border-border bg-muted/60 text-muted-foreground border-b text-[11.5px] uppercase tracking-wider">
            <tr>
              <th className="px-3.5 py-2.5 text-left font-semibold">Category</th>
              {statuses.map((status) => (
                <th key={status} className="px-3.5 py-2.5 text-right font-semibold whitespace-nowrap">
                  {STAGING_STATUS_STYLE[status]?.label || status}
                </th>
              ))}
              <th className="px-3.5 py-2.5 text-right font-semibold">Tổng</th>
            </tr>
          </thead>
          <tbody className="divide-border/50 divide-y">
            {!categories.length && (
              <tr>
                <td colSpan={statuses.length + 2} className="text-muted-foreground px-4 py-8 text-center">
                  Chưa có URL nào đang bật
                </td>
              </tr>
            )}
            {categories.map((category) => {
              const byStatus = counts.get(category)!;
              return (
                <tr key={category} className="hover:bg-muted/40 transition-colors">
                  <td className="text-foreground px-3.5 py-2.5 font-medium">{CATEGORY_LABELS[category] || category}</td>
                  {statuses.map((status) => (
                    <td
                      key={status}
                      className={`px-3.5 py-2.5 text-right font-mono tabular-nums ${
                        byStatus.get(status) ? 'text-foreground' : 'text-muted-foreground/40'
                      }`}
                    >
                      {fmtInt(byStatus.get(status) || 0)}
                    </td>
                  ))}
                  <td className="text-foreground px-3.5 py-2.5 text-right font-mono font-semibold tabular-nums">
                    {fmtInt(total(byStatus))}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="text-muted-foreground text-[12px] tabular-nums">
        Chunk: <b className="text-foreground">{fmtInt(report.n_chunks)}</b> (đã nạp Qdrant{' '}
        <b className="text-foreground">{fmtInt(report.n_indexed)}</b>) · Token LLM đã dùng:{' '}
        <b className="text-foreground">{fmtInt(report.tokens)}</b> · Cần xem lại:{' '}
        <b className="text-foreground">{fmtInt(report.needs_review.length)}</b> · Lỗi:{' '}
        <b className="text-foreground">{fmtInt(report.errors.length)}</b>
      </p>
    </div>
  );
}
