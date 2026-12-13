'use client';
/** Một tin nhắn trong cửa sổ chat (người dùng hoặc bot), render Markdown và nút đánh giá. */

import React from 'react';
import FeedbackBar from './FeedbackBar';
import { Role } from '@/types/enums/Role';
import { useAuth } from '@/context/AuthContext';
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
  /** câu trả lời đang stream: con trỏ nháy ở cuối chữ (globals.css .md-streaming) */
  isStreaming?: boolean;
  /** Có đủ 3 trường này thì hiện nút 👍/👎 dưới câu trả lời của bot */
  messageId?: string;
  conversationId?: string;
  feedback?: number | null;
}

/** Bong bóng tin nhắn; link trong câu trả lời bot mở tab mới. */
const MessageItem: React.FC<MessageItemProps> = ({
  role,
  text,
  timestamp,
  isTyping,
  isStreaming,
  messageId,
  conversationId,
  feedback,
}) => {
  const { user } = useAuth();
  const isUser = String(role).toLowerCase() === 'user';

  const displayText = text.replace(/<!--[\s\S]*?-->/g, '').trim();

  if (!displayText && !isTyping) return null;

  return (
    <div className={`mb-4 flex w-full ${isUser ? 'flex-row-reverse' : 'flex-row'}`}>
      {/* Avatar */}
      <div
        className={`relative hidden h-8 w-8 shrink-0 items-center justify-center rounded-full border sm:flex ${
          isUser
            ? 'border-border bg-card text-foreground ml-3'
            : 'border-primary/20 bg-secondary text-primary mr-3'
        }`}
      >
        {isUser ? <User size={16} strokeWidth={2.2} /> : <Bot size={16} strokeWidth={2.2} />}
      </div>

      {/* min-w-0 (cột) + max-w-full (bong bóng): không cho nội dung rộng (bảng, link dài) kéo giãn bong bóng quá cột
          chat — phần tử flex mặc định min-width:auto = bề rộng tối thiểu của nội dung; bảng tự cuộn ngang bên trong */}
      <div className={`flex min-w-0 max-w-[92%] flex-col sm:max-w-[82%] ${isUser ? 'items-end' : 'items-start'}`}>
        <div
          className={`max-w-full overflow-hidden rounded-2xl px-4 py-3 sm:px-5 sm:py-3.5 ${
            isUser
              ? 'bg-primary text-primary-foreground rounded-tr-sm shadow-2xs'
              : 'border-border bg-card text-card-foreground rounded-tl-sm border shadow-2xs'
          }`}
        >
          {isTyping ? (
            <div className="text-muted-foreground flex items-center gap-2 py-0.5 text-[13px]">
              <span className="flex items-center gap-1">
                <span className="bg-primary/60 h-1.5 w-1.5 animate-pulse rounded-full" />
                <span className="bg-primary/60 h-1.5 w-1.5 animate-pulse rounded-full [animation-delay:150ms]" />
                <span className="bg-primary/60 h-1.5 w-1.5 animate-pulse rounded-full [animation-delay:300ms]" />
              </span>
              <span>Đang soạn câu trả lời…</span>
            </div>
          ) : (
            <div
              className={`text-[15px] leading-relaxed break-words sm:text-[15.5px] ${
                isUser ? 'text-primary-foreground' : 'text-card-foreground'
              } ${isStreaming ? 'md-streaming' : ''}`}
            >
              <ReactMarkdown
                remarkPlugins={[remarkGfm]}
                rehypePlugins={[rehypeNumericColumns]}
                components={{
                  p: ({ node, ...props }) => <p className="mb-3 last:mb-0" {...props} />,
                  h3: ({ node, ...props }) => (
                    <h3 className="mt-4 mb-2 text-[16.5px] font-semibold leading-snug first:mt-0" {...props} />
                  ),
                  h4: ({ node, ...props }) => (
                    <h4 className="mt-3 mb-1.5 text-[15px] font-semibold leading-snug first:mt-0" {...props} />
                  ),
                  strong: ({ node, ...props }) => <strong className="font-semibold" {...props} />,
                  a: ({ node, ...props }) => (
                    <a
                      {...props}
                      target="_blank"
                      rel="noopener noreferrer"
                      className={`break-all underline underline-offset-2 ${
                        isUser
                          ? 'text-primary-foreground/90 hover:text-primary-foreground'
                          : 'text-primary hover:text-accent'
                      }`}
                    />
                  ),
                  ul: ({ node, ...props }) => <ul className="mb-3 list-outside list-disc space-y-1 pl-5 last:mb-0" {...props} />,
                  ol: ({ node, ...props }) => <ol className="mb-3 list-outside list-decimal space-y-1 pl-5 last:mb-0" {...props} />,
                  li: ({ node, ...props }) => <li className="leading-relaxed" {...props} />,
                  blockquote: ({ node, ...props }) => (
                    <blockquote
                      className={`my-2.5 border-l-2 pl-3 italic ${
                        isUser
                          ? 'border-primary-foreground/40 text-primary-foreground/90'
                          : 'border-border text-muted-foreground'
                      }`}
                      {...props}
                    />
                  ),
                  pre: ({ node, children, ...props }) => (
                    <pre
                      className={`md-table-scroll my-2.5 max-w-full overflow-x-auto rounded-xl border p-3 font-mono text-[12.5px] leading-relaxed ${
                        isUser
                          ? 'border-primary-foreground/25 bg-primary-foreground/10 text-primary-foreground'
                          : 'border-border bg-muted/60 text-foreground'
                      }`}
                      {...props}
                    >
                      {children}
                    </pre>
                  ),
                  code: ({ node, className, children, ...props }) => (
                    <code
                      className={`rounded px-1.5 py-0.5 font-mono text-[13px] break-words ${
                        isUser ? 'bg-primary-foreground/15 text-primary-foreground' : 'bg-muted text-foreground'
                      } ${className || ''}`}
                      {...props}
                    >
                      {children}
                    </code>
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
        <div className={`mt-1 flex flex-wrap items-center gap-2.5 px-1 ${isUser ? 'flex-row-reverse' : ''}`}>
          {timestamp && <span className="text-muted-foreground text-[11.5px] tabular-nums">{timestamp}</span>}
          {!isUser && !isTyping && user && messageId && conversationId && (
            <FeedbackBar conversationId={conversationId} messageId={messageId} initial={feedback ?? null} />
          )}
        </div>
      </div>
    </div>
  );
};

export default MessageItem;