import Link from 'next/link';
import type { KbUrlRow } from '@/types/Admin';
import StatusBadge, { Tag } from '../StatusBadge';
import TableState from '../TableState';
import { CATEGORY_LABELS, STAGING_STATUS_STYLE, fmtDateTime, fmtInt, reviewReasonLabel } from '../format';

const COLUMNS = 7;

/** Bảng URL kho tri thức (tab Tất cả URL + nhóm trong Cần xem lại). Bấm URL → trang chi tiết. */
export default function UrlTable({
  rows,
  loading,
  error,
  emptyText,
  footer,
}: {
  rows: KbUrlRow[] | undefined;
  loading: boolean;
  error?: string;
  emptyText?: string;
  footer?: React.ReactNode;
}) {
  return (
    <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
      <div className="overflow-x-auto">
        <table className="w-full text-left text-[13px]">
          <thead className="bg-slate-50 text-[12px] text-slate-500">
            <tr>
              <th className="px-4 py-2.5 font-medium">URL</th>
              <th className="px-4 py-2.5 font-medium">Hãng</th>
              <th className="px-4 py-2.5 font-medium">Category</th>
              <th className="px-4 py-2.5 font-medium">Trạng thái</th>
              <th className="px-4 py-2.5 text-right font-medium">Ký tự</th>
              <th className="px-4 py-2.5 text-right font-medium">Chunk</th>
              <th className="px-4 py-2.5 font-medium">Cập nhật</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            <TableState colSpan={COLUMNS} loading={loading} error={error} rows={rows?.length} emptyText={emptyText} />
            {rows?.map((row) => (
              <tr key={row.id} className={row.is_active ? 'hover:bg-slate-50' : 'bg-slate-50 text-slate-400'}>
                <td className="max-w-[460px] px-4 py-2.5">
                  <Link href={`/admin/kb/urls/${row.id}`} className="block truncate font-medium text-primary hover:underline" title={row.url}>
                    {row.title || row.url}
                  </Link>
                  <p className="truncate text-[11.5px] text-slate-400" title={row.url}>
                    {row.url}
                  </p>
                </td>
                <td className="px-4 py-2.5">{row.airline}</td>
                <td className="px-4 py-2.5 whitespace-nowrap">{CATEGORY_LABELS[row.category] || row.category}</td>
                <td className="px-4 py-2.5">
                  <div className="flex flex-wrap items-center gap-1">
                    <StatusBadge value={row.status} styles={STAGING_STATUS_STYLE} empty="Chưa tải" />
                    {row.skip_reason && <Tag>{reviewReasonLabel(row.skip_reason)}</Tag>}
                    {row.status === 'ERROR' && row.error_stage && <Tag tone="red">{row.error_stage}</Tag>}
                    {row.locked && <Tag tone="violet">Đã khoá</Tag>}
                    {!row.is_active && <Tag>Đã tắt</Tag>}
                  </div>
                </td>
                <td className="px-4 py-2.5 text-right tabular-nums">{fmtInt(row.text_len)}</td>
                <td className="px-4 py-2.5 text-right tabular-nums">{fmtInt(row.n_chunks)}</td>
                <td className="px-4 py-2.5 whitespace-nowrap text-slate-500">{fmtDateTime(row.updated_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {footer}
    </div>
  );
}
