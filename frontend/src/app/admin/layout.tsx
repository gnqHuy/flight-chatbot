'use client';
/** Khung trang admin: thanh điều hướng các tab, chưa đăng nhập thì về /login (chặn quyền thật ở backend). */

import { ReactNode, useEffect, useState } from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import {
  ArrowLeft,
  BadgePercent,
  Database,
  FlaskConical,
  LayoutDashboard,
  Menu,
  MessagesSquare,
  PanelLeft,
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

// nhớ lựa chọn thu gọn / mở sidebar giữa các lần mở trang admin
const SIDEBAR_COLLAPSED_KEY = 'admin.sidebarCollapsed';
// màn hình hẹp hơn mức này (giống sidebar trang chat — ChatSidebar) → tự thu gọn để nhường chỗ nội dung
const NARROW_SCREEN_QUERY = '(max-width: 767px)';

/** Trạng thái thu gọn sidebar: theo lựa chọn đã lưu, màn hình hẹp thì tự thu gọn. */
function useSidebarCollapsed(): [boolean, () => void] {
  const [collapsed, setCollapsed] = useState(false);

  useEffect(() => {
    const narrow = window.matchMedia(NARROW_SCREEN_QUERY);
    const apply = () => setCollapsed(narrow.matches || localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === '1');
    // khung hình sau, không setState ngay trong effect (lint react-hooks/set-state-in-effect)
    const frame = requestAnimationFrame(apply);
    narrow.addEventListener('change', apply);
    return () => {
      cancelAnimationFrame(frame);
      narrow.removeEventListener('change', apply);
    };
  }, []);

  const toggle = () =>
    setCollapsed((current) => {
      localStorage.setItem(SIDEBAR_COLLAPSED_KEY, current ? '0' : '1');
      return !current;
    });
  return [collapsed, toggle];
}

/**
 * Khung trang admin. Chặn ở giao diện chỉ để trải nghiệm tốt hơn — chặn THẬT là backend
 * (mọi API /admin/* trả 403 nếu không phải admin).
 */
export default function AdminLayout({ children }: { children: ReactNode }) {
  const { user, isLoading } = useAuth();
  const router = useRouter();
  const pathname = usePathname() || '';
  const [collapsed, toggleSidebar] = useSidebarCollapsed();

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
      <aside
        className={`border-sidebar-border bg-sidebar text-sidebar-foreground flex shrink-0 flex-col overflow-hidden border-r transition-[width] duration-300 ease-out ${
          collapsed ? 'w-16' : 'w-60'
        }`}
      >
        <div
          className={`border-sidebar-border flex items-center border-b pt-4 pb-3 ${
            collapsed ? 'justify-center px-2' : 'justify-between pr-3 pl-5'
          }`}
        >
          <p
            className={`text-sidebar-foreground overflow-hidden text-[17px] font-semibold tracking-tight whitespace-nowrap transition-all duration-300 ease-out ${
              collapsed ? 'max-w-0 opacity-0' : 'max-w-48 opacity-100'
            }`}
          >
            FlyChat · Quản trị
          </p>
          <button
            type="button"
            onClick={toggleSidebar}
            className="text-sidebar-foreground/80 hover:bg-sidebar-accent hover:text-sidebar-accent-foreground focus-visible:ring-sidebar-ring shrink-0 rounded-lg p-2 transition-colors focus-visible:ring-2 focus-visible:outline-none"
            title={collapsed ? 'Mở menu' : 'Thu gọn menu'}
            aria-label={collapsed ? 'Mở menu' : 'Thu gọn menu'}
            aria-expanded={!collapsed}
          >
            {collapsed ? <Menu size={18} /> : <PanelLeft size={18} />}
          </button>
        </div>
        <nav className={`flex flex-1 flex-col gap-1 py-3 ${collapsed ? 'px-2' : 'px-3'}`}>
          {NAV.map(({ href, label, icon: Icon, exact }) => {
            const active = exact ? pathname === href : pathname.startsWith(href);
            return (
              <Link
                key={href}
                href={href}
                aria-current={active ? 'page' : undefined}
                aria-label={collapsed ? label : undefined}
                title={collapsed ? label : undefined}
                className={`flex items-center rounded-xl py-2 text-[14px] transition-colors ${
                  collapsed ? 'justify-center px-0' : 'gap-3 px-3'
                } ${
                  active
                    ? 'bg-sidebar-primary text-sidebar-primary-foreground ring-sidebar-ring/40 font-semibold shadow-sm ring-1'
                    : 'text-sidebar-foreground/80 hover:bg-sidebar-accent hover:text-sidebar-accent-foreground font-medium'
                }`}
              >
                <Icon size={17} className="shrink-0" />
                {!collapsed && <span className="truncate">{label}</span>}
              </Link>
            );
          })}
        </nav>
        <div className={`border-sidebar-border border-t ${collapsed ? 'p-2' : 'p-3'}`}>
          <Link
            href="/"
            title={collapsed ? 'Về trang chat' : undefined}
            aria-label={collapsed ? 'Về trang chat' : undefined}
            className={`text-sidebar-foreground/80 hover:bg-sidebar-accent hover:text-sidebar-accent-foreground flex items-center rounded-xl py-2 text-[13px] font-medium transition-colors ${
              collapsed ? 'justify-center px-0' : 'gap-2 px-3'
            }`}
          >
            <ArrowLeft size={15} className="shrink-0" />
            {!collapsed && 'Về trang chat'}
          </Link>
          {!collapsed && <p className="text-sidebar-foreground/60 truncate px-3 pt-1 text-[11px]">{user.email}</p>}
        </div>
      </aside>
      <div className="bg-background h-full min-w-0 flex-1 overflow-y-auto">
        {children}
      </div>
    </div>
  );
}
