import { ChevronLeft, ChevronRight } from 'lucide-react';
import { fmtInt } from './format';

/** Chân bảng: tổng số dòng + nút trang trước / sau. */
export default function Pager({
  page,
  size,
  total,
  onPage,
  unit = 'dòng',
}: {
  page: number;
  size: number;
  total: number | undefined;
  onPage: (page: number) => void;
  unit?: string;
}) {
  const pages = total ? Math.max(1, Math.ceil(total / size)) : 1;
  return (
    <div className="flex items-center justify-between border-t border-slate-100 px-4 py-2.5 text-[12px] text-slate-500">
      <span>{total == null ? 'Đang tải…' : `${fmtInt(total)} ${unit}`}</span>
      <div className="flex items-center gap-2">
        <button
          disabled={page <= 1}
          onClick={() => onPage(page - 1)}
          className="rounded-lg border border-slate-200 p-1 disabled:opacity-40"
          aria-label="Trang trước"
        >
          <ChevronLeft size={14} />
        </button>
        <span className="tabular-nums">
          Trang {page}/{pages}
        </span>
        <button
          disabled={page >= pages}
          onClick={() => onPage(page + 1)}
          className="rounded-lg border border-slate-200 p-1 disabled:opacity-40"
          aria-label="Trang sau"
        >
          <ChevronRight size={14} />
        </button>
      </div>
    </div>
  );
}
