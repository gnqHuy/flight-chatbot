'use client';
/** Menu tài khoản ở cuối sidebar: tên, link trang admin, đăng xuất. */

import { useAuth } from '@/context/AuthContext';
import Link from 'next/link';
import { LogOut, Shield } from 'lucide-react';

type UserMenuProps = {
  collapsed?: boolean;
};

/** Thông tin người dùng (dạng đầy đủ hoặc thu gọn) và nút đăng xuất. */
export default function UserMenu({ collapsed = false }: UserMenuProps) {
  const { user, logout, isLoading } = useAuth();

  if (isLoading) return <div className="bg-muted h-10 w-full animate-pulse rounded-xl" />;

  if (collapsed) {
    if (!user) {
      return (
        <Link
          href="/login"
          title="Đăng nhập"
          aria-label="Đăng nhập"
          className="hover:bg-muted flex justify-center rounded-xl p-1.5 transition-colors"
        >
          <div className="border-border bg-secondary text-secondary-foreground flex h-9 w-9 items-center justify-center rounded-full border text-[11px] font-bold uppercase shadow-2xs">
            G
          </div>
        </Link>
      );
    }

    return (
      <div className="flex flex-col items-center gap-1.5">
        <div
          className="hover:bg-muted flex justify-center rounded-xl p-1 transition-colors"
          title={`${user.full_name || 'Người dùng'} (${user.email})`}
        >
          <div className="bg-primary text-primary-foreground flex h-9 w-9 items-center justify-center rounded-full text-[11px] font-bold uppercase shadow-2xs">
            {user.full_name?.[0] || 'U'}
          </div>
        </div>
        <button
          type="button"
          onClick={logout}
          title="Đăng xuất"
          aria-label="Đăng xuất"
          className="border-border/70 bg-card text-muted-foreground hover:border-destructive/30 hover:bg-destructive/10 hover:text-destructive focus-visible:ring-ring flex size-8 items-center justify-center rounded-lg border shadow-2xs transition-colors focus-visible:ring-2 focus-visible:outline-none"
        >
          <LogOut size={13.5} />
        </button>
      </div>
    );
  }

  if (!user) {
    return (
      <Link
        href="/login"
        className="bg-primary text-primary-foreground hover:bg-accent flex w-full justify-center rounded-xl px-4 py-2.5 text-sm font-medium shadow-2xs transition-colors"
      >
        Đăng nhập
      </Link>
    );
  }

  return (
    <div className="flex items-center gap-2">
      <div className="bg-primary text-primary-foreground flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-[11.5px] font-bold uppercase shadow-2xs">
        {user.full_name ? user.full_name[0] : 'U'}
      </div>
      <div className="min-w-0 flex-1 overflow-hidden">
        <p className="text-foreground truncate text-[13px] font-semibold" title={user.full_name || 'Người dùng'}>
          {user.full_name || 'Người dùng'}
        </p>
        <p className="text-muted-foreground truncate text-[11px]" title={user.email}>
          {user.email}
        </p>
      </div>
      {user.role === 'admin' && (
        <Link
          href="/admin"
          title="Trang quản trị"
          aria-label="Trang quản trị"
          className="border-border bg-card text-muted-foreground hover:border-primary/30 hover:bg-secondary hover:text-primary focus-visible:ring-ring flex size-8 shrink-0 items-center justify-center rounded-lg border shadow-2xs transition-colors focus-visible:ring-2 focus-visible:outline-none"
        >
          <Shield size={14} />
        </Link>
      )}
      <button
        type="button"
        onClick={logout}
        title="Đăng xuất"
        aria-label="Đăng xuất"
        className="border-border bg-card text-muted-foreground hover:border-destructive/30 hover:bg-destructive/10 hover:text-destructive focus-visible:ring-ring flex size-8 shrink-0 items-center justify-center rounded-lg border shadow-2xs transition-colors focus-visible:ring-2 focus-visible:outline-none"
      >
        <LogOut size={14} />
      </button>
    </div>
  );
}