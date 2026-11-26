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
    <div className="border-border/60 text-muted-foreground flex items-center justify-between border-t px-4 py-2.5 text-[12px] tabular-nums">
      <span>{total == null ? 'Đang tải…' : `${fmtInt(total)} ${unit}`}</span>
      <div className="flex items-center gap-2">
        <button
          disabled={page <= 1}
          onClick={() => onPage(page - 1)}
          className="border-border bg-card text-foreground hover:bg-muted focus-visible:ring-ring rounded-lg border p-1 transition-colors focus-visible:ring-2 focus-visible:outline-none disabled:opacity-40"
          aria-label="Trang trước"
        >
          <ChevronLeft size={14} />
        </button>
        <span className="tabular-nums">
          Trang <b className="text-foreground">{page}</b>/{pages}
        </span>
        <button
          disabled={page >= pages}
          onClick={() => onPage(page + 1)}
          className="border-border bg-card text-foreground hover:bg-muted focus-visible:ring-ring rounded-lg border p-1 transition-colors focus-visible:ring-2 focus-visible:outline-none disabled:opacity-40"
          aria-label="Trang sau"
        >
          <ChevronRight size={14} />
        </button>
      </div>
    </div>
  );
}
