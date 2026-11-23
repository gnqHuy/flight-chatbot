'use client';

import React from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { tableComponents } from '@/components/ui/markdownTable';
import rehypeNumericColumns from '@/utils/rehypeNumericColumns';

type Props = {
  content: string;
};

const MarkdownRenderer: React.FC<Props> = ({ content }) => {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      rehypePlugins={[rehypeNumericColumns]}
      components={{
        // Tùy biến Text bình thường
        p: ({ node, ...props }) => <p className="mb-3 text-slate-700 leading-relaxed" {...props} />,

        // Tiêu đề trong câu trả lời (như bong bóng chat — MessageItem): h3 = tiêu đề hãng / mục, h4 = mục con
        h3: ({ node, ...props }) => (
          <h3 className="mb-2 mt-4 text-[17px] font-bold leading-snug text-slate-900 first:mt-0" {...props} />
        ),
        h4: ({ node, ...props }) => (
          <h4 className="mb-1.5 mt-3 font-semibold leading-snug text-slate-900 first:mt-0" {...props} />
        ),
        
        // Tùy biến Danh sách
        ul: ({ node, ...props }) => <ul className="mb-4 ml-6 list-outside list-disc space-y-2 text-slate-700" {...props} />,
        li: ({ node, ...props }) => <li className="pl-1" {...props} />,
        
        // Tùy biến In đậm
        strong: ({ node, ...props }) => <strong className="font-bold text-slate-900" {...props} />,

        // link nguồn trong câu trả lời (final-v2: "([Vietnam Airlines](url))") → mở tab mới, không mất trang đang xem
        a: ({ node, ...props }) => (
          <a
            {...props}
            target="_blank"
            rel="noopener noreferrer"
            className="break-all text-primary underline underline-offset-2 hover:text-primary-hover"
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