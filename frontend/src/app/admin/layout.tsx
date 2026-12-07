'use client';
/** Khung trang admin: thanh điều hướng các tab, chưa đăng nhập thì về /login (chặn quyền thật ở backend). */

import { ReactNode, useEffect } from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import {
  ArrowLeft,
  BadgePercent,
  Database,
  FlaskConical,
  LayoutDashboard,
  MessagesSquare,
  Plane,
  ShieldAlert,
  ThumbsDown,
  Users,
  Workflow,
} from 'lucide-react';
import { useAuth } from '@/context/AuthContext';

const NAV = [
  { href: '/admin', label: 'Tổng quan', icon: LayoutDashboard, exact: true },
  { href: '/admin/conversations', label: 'Hội thoại & Trace', icon: MessagesSquare },
  { href: '/admin/users', label: 'Người dùng', icon: Users },
  { href: '/admin/airlines', label: 'Hãng bay', icon: Plane },
  { href: '/admin/pipeline', label: 'Pipeline', icon: Workflow },
  { href: '/admin/kb', label: 'URL & hàng chờ', icon: Database },
  { href: '/admin/promotions', label: 'Khuyến mãi', icon: BadgePercent },
  // { href: '/admin/playground', label: 'Thử truy vấn', icon: FlaskConical },
  { href: '/admin/feedback', label: 'Feedback', icon: ThumbsDown },
];

/**
 * Khung trang admin. Chặn ở giao diện chỉ để trải nghiệm tốt hơn — chặn THẬT là backend
 * (mọi API /admin/* trả 403 nếu không phải admin).
 */
export default function AdminLayout({ children }: { children: ReactNode }) {
  const { user, isLoading } = useAuth();
  const router = useRouter();
  const pathname = usePathname() || '';

  useEffect(() => {
    if (!isLoading && !user) router.replace('/login');
  }, [isLoading, user, router]);

  if (isLoading || !user) {
    return (
      <div className="bg-background flex h-full items-center justify-center">
        <div className="border-primary h-8 w-8 animate-spin rounded-full border-b-2" />
      </div>
    );
  }

  if (user.role !== 'admin') {
    return (
      <div className="bg-background flex h-full flex-col items-center justify-center gap-3 text-center">
        <ShieldAlert size={36} className="text-muted-foreground" />
        <h1 className="text-foreground text-lg font-semibold">Bạn không có quyền vào trang quản trị</h1>
        <Link href="/" className="text-primary text-sm font-medium hover:underline">
          Quay lại trang chat
        </Link>
      </div>
    );
  }

  return (
    <div className="bg-background text-foreground flex h-full">
      <aside className="border-sidebar-border bg-sidebar text-sidebar-foreground flex w-60 shrink-0 flex-col border-r">
        <div className="border-sidebar-border border-b px-5 pt-5 pb-4">
          <p className="text-sidebar-foreground text-[17px] font-semibold tracking-tight">FlyChat · Quản trị</p>
        </div>
        <nav className="flex flex-1 flex-col gap-1 px-3 py-3">
          {NAV.map(({ href, label, icon: Icon, exact }) => {
            const active = exact ? pathname === href : pathname.startsWith(href);
            return (
              <Link
                key={href}
                href={href}
                aria-current={active ? 'page' : undefined}
                className={`flex items-center gap-3 rounded-xl px-3 py-2 text-[14px] transition-colors ${
                  active
                    ? 'bg-sidebar-primary text-sidebar-primary-foreground ring-sidebar-ring/40 font-semibold shadow-sm ring-1'
                    : 'text-sidebar-foreground/80 hover:bg-sidebar-accent hover:text-sidebar-accent-foreground font-medium'
                }`}
              >
                <Icon size={17} className="shrink-0" />
                {label}
              </Link>
            );
          })}
        </nav>
        <div className="border-sidebar-border border-t p-3">
          <Link
            href="/"
            className="text-sidebar-foreground/80 hover:bg-sidebar-accent hover:text-sidebar-accent-foreground flex items-center gap-2 rounded-xl px-3 py-2 text-[13px] font-medium transition-colors"
          >
            <ArrowLeft size={15} /> Về trang chat
          </Link>
          <p className="text-sidebar-foreground/60 truncate px-3 pt-1 text-[11px]">{user.email}</p>
        </div>
      </aside>
      <div className="bg-background h-full min-w-0 flex-1 overflow-y-auto">
        {children}
      </div>
    </div>
  );
}
