/** Bảng URL kho tri thức trên trang admin. */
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
    <div className="border-border bg-card overflow-hidden rounded-2xl border shadow-sm">
      <div className="overflow-x-auto">
        <table className="w-full text-left text-[13px]">
          <thead className="border-border bg-muted/60 text-muted-foreground border-b text-[11.5px] uppercase tracking-wider">
            <tr>
              <th className="px-4 py-2.5 font-semibold">URL</th>
              <th className="px-4 py-2.5 font-semibold">Hãng</th>
              <th className="px-4 py-2.5 font-semibold">Category</th>
              <th className="px-4 py-2.5 font-semibold">Trạng thái</th>
              <th className="px-4 py-2.5 text-right font-semibold">Ký tự</th>
              <th className="px-4 py-2.5 text-right font-semibold">Chunk</th>
              <th className="px-4 py-2.5 font-semibold">Cập nhật</th>
            </tr>
          </thead>
          <tbody className="divide-border/50 divide-y">
            <TableState colSpan={COLUMNS} loading={loading} error={error} rows={rows?.length} emptyText={emptyText} />
            {rows?.map((row) => (
              <tr
                key={row.id}
                className={`transition-colors ${row.is_active ? 'hover:bg-muted/50' : 'bg-muted/40 text-muted-foreground'}`}
              >
                <td className="max-w-[460px] px-4 py-2.5">
                  <Link href={`/admin/kb/urls/${row.id}`} className="text-primary block truncate font-medium hover:underline" title={row.url}>
                    {row.title || row.url}
                  </Link>
                  <p className="text-muted-foreground truncate text-[11.5px]" title={row.url}>
                    {row.url}
                  </p>
                </td>
                <td className="text-foreground px-4 py-2.5 font-medium">{row.airline}</td>
                <td className="text-foreground/90 px-4 py-2.5 whitespace-nowrap">{CATEGORY_LABELS[row.category] || row.category}</td>
                <td className="px-4 py-2.5">
                  <div className="flex flex-wrap items-center gap-1">
                    <StatusBadge value={row.status} styles={STAGING_STATUS_STYLE} empty="Chưa tải" />
                    {row.skip_reason && <Tag>{reviewReasonLabel(row.skip_reason)}</Tag>}
                    {row.status === 'ERROR' && row.error_stage && <Tag tone="red">{row.error_stage}</Tag>}
                    {row.locked && <Tag tone="violet">Đã khoá</Tag>}
                    {!row.is_active && <Tag>Đã tắt</Tag>}
                  </div>
                </td>
                <td className="text-foreground px-4 py-2.5 text-right font-mono text-[12.5px] tabular-nums">{fmtInt(row.text_len)}</td>
                <td className="text-foreground px-4 py-2.5 text-right font-mono text-[12.5px] tabular-nums">{fmtInt(row.n_chunks)}</td>
                <td className="text-muted-foreground px-4 py-2.5 whitespace-nowrap tabular-nums">{fmtDateTime(row.updated_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {footer}
    </div>
  );
}
