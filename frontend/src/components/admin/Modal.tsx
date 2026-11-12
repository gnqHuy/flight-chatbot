'use client';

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
      className={`fixed inset-0 z-50 flex bg-slate-900/30 ${isDrawer ? 'justify-end' : 'items-center justify-center p-4'}`}
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-label={title}
        onClick={(event) => event.stopPropagation()}
        className={`flex flex-col bg-white shadow-xl ${
          isDrawer ? `h-full ${width || 'w-[min(960px,100vw)]'}` : `max-h-[90vh] rounded-2xl ${width || 'w-[min(560px,100%)]'}`
        }`}
      >
        <header className="flex items-center justify-between border-b border-slate-100 px-5 py-3">
          <h2 className="text-[15px] font-semibold text-slate-900">{title}</h2>
          <button onClick={onClose} className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700" aria-label="Đóng">
            <X size={17} />
          </button>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">{children}</div>
        {footer && <footer className="flex justify-end gap-2 border-t border-slate-100 px-5 py-3">{footer}</footer>}
      </div>
    </div>
  );
}

/** Nút dùng trong trang admin: primary (xanh), danger (đỏ), ghost (viền). */
export function AdminButton({
  variant = 'ghost',
  className = '',
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & { variant?: 'primary' | 'danger' | 'ghost' }) {
  const variants = {
    primary: 'bg-primary text-white hover:bg-primary/90 border-transparent',
    danger: 'bg-red-600 text-white hover:bg-red-700 border-transparent',
    ghost: 'bg-white text-slate-700 hover:bg-slate-50 border-slate-200',
  };
  return (
    <button
      {...props}
      className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-[13px] font-medium shadow-sm transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${variants[variant]} ${className}`}
    />
  );
}
