'use client';
/** Layout của /chat và /chat/[id]: giữ một ChatLayout khi đổi hội thoại. */

import { ReactNode } from 'react';
import { useParams } from 'next/navigation';
import ChatLayout from '@/components/ChatLayout';

/**
 * Layout dùng chung cho cả `/chat` và `/chat/[id]`.
 * Giữ nguyên instance của `ChatLayout` và `ChatWindow` khi URL chuyển từ `/chat` sang `/chat/[new_id]`
 * để không làm unmount khung chat hay ngắt ngang luồng gửi/streaming tin nhắn đầu tiên.
 */
export default function ChatRouteLayout({ children }: { children: ReactNode }) {
  const params = useParams();
  const rawId = params?.id;
  const conversationId =
    typeof rawId === 'string' && rawId !== 'undefined' && rawId !== 'null' ? rawId : '';

  return (
    <>
      <ChatLayout conversationId={conversationId} />
      {children}
    </>
  );
}
