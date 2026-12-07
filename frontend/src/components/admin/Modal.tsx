'use client';
/** Hộp thoại / ngăn kéo và nút dùng chung cho trang admin. */

import { ReactNode, useEffect } from 'react';
import { X } from 'lucide-react';

type Props = {
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
  /** nút ở chân (vd Huỷ / Xác nhận) */
  footer?: ReactNode;
  /** center: hộp giữa màn hình; right: ngăn kéo bên phải (form dài) */
  variant?: 'center' | 'right';
  width?: string;
};

/** Hộp thoại / ngăn kéo dùng chung cho trang admin. Esc hoặc bấm nền tối để đóng. */
export default function Modal({ open, title, onClose, children, footer, variant = 'center', width }: Props) {
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => event.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;
  const isDrawer = variant === 'right';
  return (
    <div
      className={`bg-foreground/30 fixed inset-0 z-50 flex backdrop-blur-[1px] ${isDrawer ? 'justify-end' : 'items-center justify-center p-4'}`}
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-label={title}
        onClick={(event) => event.stopPropagation()}
        className={`border-border bg-card text-card-foreground flex flex-col border shadow-xl ${
          isDrawer ? `h-full ${width || 'w-[min(960px,100vw)]'}` : `max-h-[90vh] rounded-2xl ${width || 'w-[min(560px,100%)]'}`
        }`}
      >
        <header className="border-border flex items-center justify-between border-b px-5 py-3.5">
          <h2 className="text-foreground text-[15px] font-semibold">{title}</h2>
          <button
            onClick={onClose}
            className="text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:ring-ring rounded-lg p-1 transition-colors focus-visible:ring-2 focus-visible:outline-none"
            aria-label="Đóng"
          >
            <X size={17} />
          </button>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">{children}</div>
        {footer && <footer className="border-border flex justify-end gap-2 border-t px-5 py-3">{footer}</footer>}
      </div>
    </div>
  );
}

/** Nút dùng trong trang admin: primary (đỏ rượu), danger (cảnh báo), ghost (viền). */
export function AdminButton({
  variant = 'ghost',
  className = '',
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & { variant?: 'primary' | 'danger' | 'ghost' }) {
  const variants = {
    primary: 'bg-primary text-primary-foreground hover:bg-accent border-transparent',
    danger: 'bg-destructive text-destructive-foreground hover:opacity-90 border-transparent',
    ghost: 'bg-card text-foreground hover:bg-muted border-border',
  };
  return (
    <button
      {...props}
      className={`focus-visible:ring-ring inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-[13px] font-medium shadow-2xs transition-colors focus-visible:ring-2 focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-50 ${variants[variant]} ${className}`}
    />
  );
}
