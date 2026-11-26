import { ReactNode } from 'react';

/** Khung cho một biểu đồ: tiêu đề nói KẾT LUẬN cần đọc, dòng phụ nói cách đọc. */
export default function ChartCard({
  title,
  subtitle,
  children,
  height = 260,
  empty,
  className = '',
}: {
  title: string;
  subtitle?: string;
  children: ReactNode;
  height?: number;
  empty?: boolean;
  className?: string;
}) {
  return (
    <section className={`border-border bg-card text-card-foreground flex min-w-0 flex-col rounded-2xl border p-4 shadow-sm ${className}`}>
      <h3 className="text-card-foreground text-[14px] font-semibold">{title}</h3>
      {subtitle && <p className="text-muted-foreground mt-0.5 text-[12px]">{subtitle}</p>}
      <div className="mt-3 min-w-0" style={{ height }}>
        {empty ? (
          <div className="bg-muted text-muted-foreground flex h-full items-center justify-center rounded-xl text-[13px]">
            Chưa có dữ liệu trong khoảng thời gian này
          </div>
        ) : (
          children
        )}
      </div>
    </section>
  );
}
