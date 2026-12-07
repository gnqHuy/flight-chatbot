'use client';
/** Render Markdown của câu trả lời bot (bảng, căn số, link mở tab mới). */

import React from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { tableComponents } from '@/components/ui/markdownTable';
import rehypeNumericColumns from '@/utils/rehypeNumericColumns';

type Props = {
  content: string;
};

/** Render nội dung Markdown. */
const MarkdownRenderer: React.FC<Props> = ({ content }) => {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      rehypePlugins={[rehypeNumericColumns]}
      components={{
        // Tùy biến Text bình thường
        p: ({ node, ...props }) => <p className="text-foreground/90 mb-3 leading-relaxed last:mb-0" {...props} />,

        // Tiêu đề trong câu trả lời (như bong bóng chat — MessageItem): h3 = tiêu đề hãng / mục, h4 = mục con
        h3: ({ node, ...props }) => (
          <h3 className="text-foreground mt-4 mb-2 text-[17px] font-bold leading-snug first:mt-0" {...props} />
        ),
        h4: ({ node, ...props }) => (
          <h4 className="text-foreground mt-3 mb-1.5 font-semibold leading-snug first:mt-0" {...props} />
        ),

        // Tùy biến Danh sách
        ul: ({ node, ...props }) => (
          <ul className="text-foreground/90 mb-4 ml-6 list-outside list-disc space-y-2 last:mb-0" {...props} />
        ),
        li: ({ node, ...props }) => <li className="pl-1" {...props} />,

        // Tùy biến In đậm
        strong: ({ node, ...props }) => <strong className="text-foreground font-bold" {...props} />,

        // link nguồn trong câu trả lời (final-v2: "([Vietnam Airlines](url))") → mở tab mới, không mất trang đang xem
        a: ({ node, ...props }) => (
          <a
            {...props}
            target="_blank"
            rel="noopener noreferrer"
            className="text-primary hover:text-accent break-all underline underline-offset-2"
          />
        ),

        // bảng GFM dùng chung với bong bóng chat (markdownTable.tsx)
        ...tableComponents('bot'),
      }}
    >
      {content}
    </ReactMarkdown>
  );
};

export default MarkdownRenderer;