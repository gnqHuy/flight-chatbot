import { AlertTriangle } from 'lucide-react';

type Props = {
  colSpan: number;
  loading: boolean;
  error?: string;
  /** số dòng đã có — 0 (và không lỗi / không đang tải) → hiện emptyText */
  rows: number | undefined;
  emptyText?: string;
};

/**
 * Dòng trạng thái trong <tbody>: đang tải / lỗi / rỗng. Có dữ liệu → không hiện gì.
 * Dùng chung cho mọi bảng admin để 3 trạng thái hiện cùng một kiểu.
 */
export default function TableState({ colSpan, loading, error, rows, emptyText = 'Không có dữ liệu' }: Props) {
  if (error) {
    return (
      <tr>
        <td colSpan={colSpan} className="px-4 py-8 text-center text-[13px] text-red-600">
          <AlertTriangle size={15} className="mr-1.5 inline -translate-y-px" />
          {error}
        </td>
      </tr>
    );
  }
  if (loading && !rows) {
    return (
      <tr>
        <td colSpan={colSpan} className="px-4 py-8">
          <div className="mx-auto h-4 w-48 animate-pulse rounded bg-slate-100" />
        </td>
      </tr>
    );
  }
  if (!loading && !rows) {
    return (
      <tr>
        <td colSpan={colSpan} className="px-4 py-10 text-center text-[13px] text-slate-400">
          {emptyText}
        </td>
      </tr>
    );
  }
  return null;
}
