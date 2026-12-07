/** Nhãn trạng thái và nhãn tag dùng chung cho bảng admin. */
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
  if (!value) return <span className="text-muted-foreground text-[12px]">{empty}</span>;
  const style = styles[value] || { label: value, cls: 'bg-muted text-muted-foreground' };
  return (
    <span className={`inline-block rounded-full border-0 px-2.5 py-0.5 text-[11px] font-medium whitespace-nowrap ${style.cls}`}>
      {style.label}
    </span>
  );
}

/** Nhãn nhỏ cố định (vd "Đã khoá", "Đã sửa tay", "Đã ẩn"). */
export function Tag({ children, tone = 'slate' }: { children: React.ReactNode; tone?: 'slate' | 'amber' | 'violet' | 'red' }) {
  const tones = {
    slate: 'bg-muted/80 text-muted-foreground',
    amber: 'bg-accent/10 text-accent',
    violet: 'bg-primary/10 text-primary',
    red: 'bg-destructive/10 text-destructive',
  };
  return (
    <span className={`inline-block rounded-md border-0 px-1.5 py-0.5 text-[10.5px] font-medium whitespace-nowrap ${tones[tone]}`}>
      {children}
    </span>
  );
}
