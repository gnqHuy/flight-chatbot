import React from 'react';
import type { Components } from 'react-markdown';

/**
 * Component bảng GFM dùng chung cho react-markdown (bong bóng chat MessageItem + MarkdownRenderer của admin).
 *
 * - Bảng bọc trong div `overflow-x-auto` (+ class `md-table-scroll` ở globals.css hiện lại thanh cuộn mảnh — app ẩn
 *   mọi thanh cuộn, màn hình hẹp không thấy được là bảng còn cột bên phải): bảng rộng cuộn ngang, không vỡ khung.
 * - Viền mảnh giữa ô, header nền nhạt, padding ô; cột số căn phải do plugin rehypeNumericColumns (style text-align).
 * - Màu chữ / nền ghi TƯỜNG MINH, không kế thừa: globals.css đổi màu chữ body khi hệ điều hành ở dark mode nhưng bong
 *   bóng chat luôn nền sáng → kế thừa màu body thì chữ sáng trên nền sáng.
 *
 * tone "user": bong bóng của khách (nền primary, chữ trắng).
 */
export type TableTone = 'bot' | 'user';

const STYLES: Record<TableTone, Record<'wrapper' | 'thead' | 'th' | 'td', string>> = {
  bot: {
    wrapper: 'border-border bg-card',
    thead: 'bg-muted',
    th: 'border-border text-foreground',
    td: 'border-border text-card-foreground',
  },
  user: {
    wrapper: 'border-primary-foreground/30 bg-primary-foreground/10',
    thead: 'bg-primary-foreground/15',
    th: 'border-primary-foreground/30 text-primary-foreground',
    td: 'border-primary-foreground/20 text-primary-foreground',
  },
};

/** Ghép các class hợp lệ. */
function joinClasses(...classes: (string | undefined | false)[]): string {
  return classes.filter(Boolean).join(' ');
}

/** Component bảng Markdown theo kiểu bot / người dùng. */
export function tableComponents(tone: TableTone = 'bot'): Components {
  const style = STYLES[tone];
  return {
    table: ({ node, className, ...props }) => (
      <div className={joinClasses('md-table-scroll my-3 w-full overflow-x-auto rounded-xl border shadow-2xs', style.wrapper)}>
        <table
          className={joinClasses('w-full border-collapse text-left text-[13.5px] leading-snug tabular-nums', className)}
          {...props}
        />
      </div>
    ),
    thead: ({ node, className, ...props }) => (
      <thead className={joinClasses('text-[12.5px] tracking-wide', style.thead, className)} {...props} />
    ),
    // ô cuối mỗi hàng không có viền phải (khung ngoài đã có viền); hàng cuối không có viền dưới
    tr: ({ node, className, ...props }) => (
      <tr
        className={joinClasses(
          'transition-colors [&:last-child>td]:border-b-0',
          tone === 'bot' ? 'hover:bg-muted/35' : '',
          className,
        )}
        {...props}
      />
    ),
    th: ({ node, className, ...props }) => (
      <th
        className={joinClasses(
          'border-r border-b px-3.5 py-2.5 font-semibold whitespace-nowrap last:border-r-0',
          style.th,
          className,
        )}
        {...props}
      />
    ),
    td: ({ node, className, ...props }) => (
      <td
        className={joinClasses('border-r border-b px-3.5 py-2 align-top last:border-r-0', style.td, className)}
        {...props}
      />
    ),
  };
}
