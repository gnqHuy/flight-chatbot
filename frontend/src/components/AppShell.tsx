'use client';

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
    return <div className="h-screen w-full overflow-hidden bg-slate-50">{children}</div>;
  }
  return (
    <div className="flex h-screen w-full overflow-hidden bg-gray-100">
      <div className="flex shrink-0">
        <ChatSidebar />
      </div>
      <main className="h-full w-full flex-1 overflow-hidden">{children}</main>
    </div>
  );
}
