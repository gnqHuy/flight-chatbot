'use client';

import React from 'react';
import FeedbackBar from './FeedbackBar';
import { Role } from '@/types/enums/Role';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Bot, User } from 'lucide-react';
import { tableComponents } from '@/components/ui/markdownTable';
import rehypeNumericColumns from '@/utils/rehypeNumericColumns';

export interface MessageItemProps {
  role: Role;
  text: string;
  timestamp?: string;
  isTyping?: boolean;
  /** Có đủ 3 trường này thì hiện nút 👍/👎 dưới câu trả lời của bot */
  messageId?: string;
  conversationId?: string;
  feedback?: number | null;
}

const MessageItem: React.FC<MessageItemProps> = ({ role, text, timestamp, isTyping, messageId, conversationId, feedback }) => {
  const isUser = String(role).toLowerCase() === 'user';

  const displayText = text.replace(/<!--[\s\S]*?-->/g, '').trim();

  if (!displayText && !isTyping) return null;

  return (
    <div className={`mb-5 flex w-full ${isUser ? 'flex-row-reverse' : 'flex-row'}`}>
      
      {/* Avatar */}
      <div 
        className={`relative flex h-9 w-9 shrink-0 items-center justify-center rounded-full shadow-sm ${
          isUser ? 'ml-3 text-black bg-white' : 'mr-3 text-white bg-primary'
        }`}
      >
        {isUser ? <User size={20} strokeWidth={2.5} /> : <Bot size={20} strokeWidth={2.5} />}
      </div>

      {/* min-w-0 (cột) + max-w-full (bong bóng): không cho nội dung rộng (bảng, link dài) kéo giãn bong bóng quá cột
          chat — phần tử flex mặc định min-width:auto = bề rộng tối thiểu của nội dung; bảng tự cuộn ngang bên trong */}
      <div className={`flex min-w-0 max-w-[85%] sm:max-w-[75%] flex-col ${isUser ? 'items-end' : 'items-start'}`}>
        <div
          className={`max-w-full rounded-2xl px-5 py-3 shadow-sm overflow-hidden ${
            isUser
              ? 'rounded-tr-sm bg-primary text-white'
              : 'rounded-tl-sm border border-surface-border bg-surface-muted text-slate-800'
          }`}
        >
          {isTyping ? (
            <div className="flex items-center gap-1.5 py-1">
              <span className="h-2 w-2 animate-bounce rounded-full bg-slate-400 [animation-delay:-0.3s]"></span>
              <span className="h-2 w-2 animate-bounce rounded-full bg-slate-400 [animation-delay:-0.15s]"></span>
              <span className="h-2 w-2 animate-bounce rounded-full bg-slate-400"></span>
            </div>
          ) : (
            <div className={`text-[16px] leading-relaxed ${isUser ? 'text-white' : 'text-slate-800'}`}>
              <ReactMarkdown
                remarkPlugins={[remarkGfm]}
                rehypePlugins={[rehypeNumericColumns]}
                components={{
                  p: ({ node, ...props }) => <p className="mb-3 last:mb-0" {...props} />,
                  // Tailwind preflight đưa h3 / h4 về cỡ chữ thường, không đậm → "### Vietnam Airlines" (tiêu đề hãng)
                  // và "#### <chủ đề>" (mục con) trông như đoạn văn. h3: đậm, lớn hơn chữ thường, cách đoạn trên;
                  // h4: đậm, cỡ thường
                  h3: ({ node, ...props }) => (
                    <h3 className="mb-2 mt-4 text-[17px] font-bold leading-snug first:mt-0" {...props} />
                  ),
                  h4: ({ node, ...props }) => (
                    <h4 className="mb-1.5 mt-3 font-semibold leading-snug first:mt-0" {...props} />
                  ),
                  strong: ({ node, ...props }) => <strong className="font-semibold" {...props} />,
                  // link nguồn chính sách (final-v2: "([Vietnam Airlines](url))") → luôn mở tab mới; props trước để
                  // target / rel không bị ghi đè
                  a: ({ node, ...props }) => (
                    <a
                      {...props}
                      target="_blank"
                      rel="noopener noreferrer"
                      className={`break-all underline underline-offset-2 ${isUser ? 'text-blue-200 hover:text-white' : 'text-primary hover:text-primary-hover'}`}
                    />
                  ),
                  ul: ({ node, ...props }) => <ul className="mb-3 list-outside list-disc pl-5" {...props} />,
                  ol: ({ node, ...props }) => <ol className="mb-3 list-outside list-decimal pl-5" {...props} />,
                  li: ({ node, ...props }) => <li className="mb-1" {...props} />,
                  blockquote: ({ node, ...props }) => (
                    <blockquote
                      className={`my-2 border-l-4 pl-3 italic ${isUser ? 'border-blue-300' : 'border-slate-300 text-slate-600'}`}
                      {...props}
                    />
                  ),

                  // bảng GFM: viền mảnh, header nền nhạt, cuộn ngang khi hẹp, cột số căn phải (markdownTable.tsx)
                  ...tableComponents(isUser ? 'user' : 'bot'),
                }}
              >
                {displayText}
              </ReactMarkdown>
            </div>
          )}
        </div>
        <div className={`mt-1.5 flex items-center gap-3 px-1 ${isUser ? 'flex-row-reverse' : ''}`}>
          {timestamp && <span className="text-[14px] font-medium text-slate-400">{timestamp}</span>}
          {!isUser && !isTyping && messageId && conversationId && (
            <FeedbackBar conversationId={conversationId} messageId={messageId} initial={feedback ?? null} />
          )}
        </div>
      </div>
    </div>
  );
};

export default MessageItem;