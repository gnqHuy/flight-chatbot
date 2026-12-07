'use client';
/** Khung giao diện chung: sidebar hội thoại cho trang chat, bỏ sidebar ở trang admin / đăng nhập. */

import { ReactNode } from 'react';
import { usePathname } from 'next/navigation';
import ChatSidebar from '@/components/ChatSidebar';

/**
 * Chọn khung trang theo đường dẫn: trang chat có ChatSidebar; /admin và /login dùng khung riêng.
 * Tách ra component để ChatSidebar được gỡ hẳn khỏi cây (không gọi hook có điều kiện).
 */
export default function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname() || '';
  if (pathname.startsWith('/admin') || pathname === '/login') {
    return <div className="bg-background text-foreground h-screen w-full overflow-hidden">{children}</div>;
  }
  return (
    <div className="bg-background text-foreground flex h-screen w-full overflow-hidden">
      <div className="flex shrink-0">
        <ChatSidebar />
      </div>
      <main className="h-full min-w-0 flex-1 overflow-hidden">{children}</main>
    </div>
  );
}
