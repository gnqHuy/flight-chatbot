'use client';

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
import { ADMIN_PREVIEW, PREVIEW_USER } from '@/services/adminPreview';

const NAV = [
  { href: '/admin', label: 'Tổng quan', icon: LayoutDashboard, exact: true },
  { href: '/admin/conversations', label: 'Hội thoại & Trace', icon: MessagesSquare },
  { href: '/admin/users', label: 'Người dùng', icon: Users },
  { href: '/admin/airlines', label: 'Hãng bay', icon: Plane },
  { href: '/admin/pipeline', label: 'Pipeline', icon: Workflow },
  { href: '/admin/kb', label: 'URL & hàng chờ', icon: Database },
  { href: '/admin/promotions', label: 'Khuyến mãi', icon: BadgePercent },
  { href: '/admin/playground', label: 'Thử truy vấn', icon: FlaskConical },
  { href: '/admin/feedback', label: 'Feedback', icon: ThumbsDown },
];

/**
 * Khung trang admin. Chặn ở giao diện chỉ để trải nghiệm tốt hơn — chặn THẬT là backend
 * (mọi API /admin/* trả 403 nếu không phải admin).
 */
export default function AdminLayout({ children }: { children: ReactNode }) {
  const auth = useAuth();
  // Xem trước: bỏ qua đăng nhập + kiểm tra quyền, dùng user giả (xem services/adminPreview.ts)
  const user = ADMIN_PREVIEW ? { ...PREVIEW_USER, ...auth.user, role: 'admin' as const } : auth.user;
  const isLoading = ADMIN_PREVIEW ? false : auth.isLoading;
  const router = useRouter();
  const pathname = usePathname() || '';

  useEffect(() => {
    if (!isLoading && !user) router.replace('/login');
  }, [isLoading, user, router]);

  if (isLoading || !user) {
    return (
      <div className="flex h-full items-center justify-center">
        <div className="h-8 w-8 animate-spin rounded-full border-b-2 border-primary" />
      </div>
    );
  }

  if (user.role !== 'admin') {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 text-center">
        <ShieldAlert size={36} className="text-slate-400" />
        <h1 className="text-lg font-semibold text-slate-800">Bạn không có quyền vào trang quản trị</h1>
        <Link href="/" className="text-sm font-medium text-primary hover:underline">
          Quay lại trang chat
        </Link>
      </div>
    );
  }

  return (
    <div className="flex h-full">
      <aside className="flex w-60 shrink-0 flex-col border-r border-slate-200 bg-white">
        <div className="px-5 pt-5 pb-4">
          <p className="text-[11px] font-semibold tracking-widest text-slate-400 uppercase">Flight Chatbot</p>
          <p className="text-[17px] font-semibold text-slate-900">Quản trị</p>
        </div>
        <nav className="flex flex-1 flex-col gap-1 px-3">
          {NAV.map(({ href, label, icon: Icon, exact }) => {
            const active = exact ? pathname === href : pathname.startsWith(href);
            return (
              <Link
                key={href}
                href={href}
                className={`flex items-center gap-3 rounded-xl px-3 py-2 text-[14px] font-medium transition-colors ${
                  active ? 'bg-primary/10 text-primary' : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                }`}
              >
                <Icon size={17} />
                {label}
              </Link>
            );
          })}
        </nav>
        <div className="border-t border-slate-100 p-3">
          <Link
            href="/"
            className="flex items-center gap-2 rounded-xl px-3 py-2 text-[13px] font-medium text-slate-500 hover:bg-slate-100"
          >
            <ArrowLeft size={15} /> Về trang chat
          </Link>
          <p className="truncate px-3 pt-1 text-[11px] text-slate-400">{user.email}</p>
        </div>
      </aside>
      <div className="h-full min-w-0 flex-1 overflow-y-auto">
        {ADMIN_PREVIEW && (
          <div className="sticky top-0 z-20 border-b border-amber-200 bg-amber-50 px-6 py-1.5 text-xs text-amber-800">
            Chế độ xem trước — dữ liệu mẫu, không gọi backend. Tắt bằng cách xóa NEXT_PUBLIC_ADMIN_PREVIEW trong .env.local.
          </div>
        )}
        {children}
      </div>
    </div>
  );
}
