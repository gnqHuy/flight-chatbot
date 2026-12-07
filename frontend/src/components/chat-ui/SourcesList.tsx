/** Thẻ nguồn dưới câu trả lời chính sách — còn dùng cho tin nhắn cũ có action show_sources. */
import { ExternalLink } from 'lucide-react';
import type { SourceItem } from '@/types/ChatMessage';

const AIRLINE_NAMES: Record<string, string> = { VN: 'Vietnam Airlines', VJ: 'Vietjet Air', QH: 'Bamboo Airways' };
const AIRLINE_COLORS: Record<string, string> = {
  VN: 'var(--chart-2)',
  VJ: 'var(--chart-1)',
  QH: 'var(--chart-4)',
};

/** Thẻ nguồn dưới câu trả lời chính sách: hãng, tiêu đề trang, nút mở website. */
export default function SourcesList({ sources }: { sources: SourceItem[] }) {
  return (
    <div className="space-y-1.5">
      <p className="text-muted-foreground text-[12px] font-medium">Nguồn tham khảo</p>
      <div className="flex flex-wrap gap-2">
        {sources.map((source) => {
          const code = (source.airline || '').toUpperCase();
          return (
            <div key={source.url} className="border-border bg-card flex w-64 flex-col gap-1 rounded-xl border p-2.5 shadow-2xs">
              <span className="text-[11px] font-semibold" style={{ color: AIRLINE_COLORS[code] || 'var(--muted-foreground)' }}>
                {AIRLINE_NAMES[code] || code || 'Website hãng'}
              </span>
              <span className="text-foreground line-clamp-2 text-[13px]" title={source.title}>
                {source.title}
              </span>
              <a
                href={source.url}
                target="_blank"
                rel="noopener noreferrer"
                className="text-primary mt-auto inline-flex items-center gap-1 text-[12px] font-medium hover:underline"
              >
                Xem trên website <ExternalLink size={12} />
              </a>
            </div>
          );
        })}
      </div>
    </div>
  );
}
