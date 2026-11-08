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
    <section className={`flex min-w-0 flex-col rounded-2xl border border-slate-200 bg-white p-4 shadow-sm ${className}`}>
      <h3 className="text-[14px] font-semibold text-slate-800">{title}</h3>
      {subtitle && <p className="mt-0.5 text-[12px] text-slate-500">{subtitle}</p>}
      <div className="mt-3 min-w-0" style={{ height }}>
        {empty ? (
          <div className="flex h-full items-center justify-center rounded-xl bg-slate-50 text-[13px] text-slate-400">
            Chưa có dữ liệu trong khoảng thời gian này
          </div>
        ) : (
          children
        )}
      </div>
    </section>
  );
}
