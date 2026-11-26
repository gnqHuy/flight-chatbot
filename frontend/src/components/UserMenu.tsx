'use client';

import { useAuth } from '@/context/AuthContext';
import Link from 'next/link';
import { LogOut, Shield } from 'lucide-react';

type UserMenuProps = {
  collapsed?: boolean;
};

export default function UserMenu({ collapsed = false }: UserMenuProps) {
  const { user, logout, isLoading } = useAuth();

  if (isLoading) return <div className="bg-muted h-10 w-20 animate-pulse rounded-xl" />;

  if (collapsed) {
    return (
      <div
        className="hover:bg-muted flex cursor-pointer justify-center rounded-xl p-1.5 transition-colors"
        title={user?.full_name}
      >
        <div className="bg-primary text-primary-foreground flex h-9 w-9 items-center justify-center rounded-full text-[11px] font-bold uppercase shadow-2xs">
          {user?.full_name?.[0] || 'U'}
        </div>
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
    <div className="flex items-center gap-2.5">
      <div className="bg-primary text-primary-foreground flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-[12px] font-bold uppercase shadow-2xs">
        {user.full_name ? user.full_name[0] : 'U'}
      </div>
      <div className="min-w-0 flex-1 overflow-hidden">
        <p className="text-foreground truncate text-[13px] font-semibold">{user.full_name || 'Người dùng'}</p>
        <p className="text-muted-foreground truncate text-[11px]">{user.email}</p>
      </div>
      {user.role === 'admin' && (
        <Link
          href="/admin"
          title="Trang quản trị"
          className="border-border bg-card text-muted-foreground hover:border-primary/30 hover:bg-secondary hover:text-primary flex items-center rounded-xl border p-2 shadow-2xs transition-colors"
        >
          <Shield size={14} />
        </Link>
      )}
      <button
        type="button"
        onClick={logout}
        title="Đăng xuất"
        className="border-border bg-card text-muted-foreground hover:border-destructive/30 hover:bg-destructive/10 hover:text-destructive flex items-center gap-1.5 rounded-xl border px-2.5 py-2 text-[12px] font-medium shadow-2xs transition-colors"
      >
        <LogOut size={14} />
        <span className="hidden sm:inline">Thoát</span>
      </button>
    </div>
  );
}