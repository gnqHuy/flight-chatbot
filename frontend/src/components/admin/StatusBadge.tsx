type Style = { label: string; cls: string };

type Props = {
  value: string | null | undefined;
  /** giá trị → nhãn + class màu (vd RUN_STATUS_STYLE, STAGING_STATUS_STYLE trong format.ts) */
  styles: Record<string, Style>;
  /** hiện khi value rỗng */
  empty?: string;
};

/** Nhãn trạng thái bo tròn, màu theo bảng `styles`; giá trị lạ → nhãn xám ghi nguyên giá trị. */
export default function StatusBadge({ value, styles, empty = '—' }: Props) {
  if (!value) return <span className="text-[12px] text-slate-400">{empty}</span>;
  const style = styles[value] || { label: value, cls: 'bg-slate-50 text-slate-600 border-slate-200' };
  return (
    <span className={`inline-block rounded-full border px-2 py-0.5 text-[11px] font-medium whitespace-nowrap ${style.cls}`}>
      {style.label}
    </span>
  );
}

/** Nhãn nhỏ cố định (vd "Đã khoá", "Đã sửa tay", "Đã ẩn"). */
export function Tag({ children, tone = 'slate' }: { children: React.ReactNode; tone?: 'slate' | 'amber' | 'violet' | 'red' }) {
  const tones = {
    slate: 'bg-slate-100 text-slate-600 border-slate-200',
    amber: 'bg-amber-50 text-amber-700 border-amber-200',
    violet: 'bg-violet-50 text-violet-700 border-violet-200',
    red: 'bg-red-50 text-red-700 border-red-200',
  };
  return (
    <span className={`inline-block rounded-md border px-1.5 py-0.5 text-[10.5px] font-medium whitespace-nowrap ${tones[tone]}`}>
      {children}
    </span>
  );
}
