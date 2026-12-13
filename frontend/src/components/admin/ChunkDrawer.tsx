'use client';
/** Ngăn kéo chi tiết 1 chunk đã truy xuất (trang trace hội thoại): nội dung, ngữ cảnh, metadata chính, payload JSON.
 *  Trace chỉ lưu id + điểm → nội dung đọc từ Qdrant qua GET /admin/kb/chunks/{id}, tức bản ĐANG có trong kho
 *  (nếu kho đã index lại sau lượt chat, nội dung có thể khác lúc bot trả lời). */
import { ReactNode, useCallback, useEffect, useState } from 'react';
import { Check, ChevronLeft, ChevronRight, Copy, ExternalLink } from 'lucide-react';
import type { RetrievedChunk } from '@/types/Admin';
import { adminAPI } from '@/services/adminAPI';
import MarkdownRenderer from '@/components/ui/MarkdownRenderer';
import { AIRLINE_NAMES } from './format';
import Modal, { AdminButton } from './Modal';
import { useAsync } from './useAsync';

export type DrawerChunk = RetrievedChunk & { rank: number };

// Metadata hiện thành bảng (thứ tự = thứ tự hiển thị). Trường khác vẫn xem được ở "Toàn bộ payload".
const META_FIELDS: { key: string; label: string }[] = [
  { key: 'category', label: 'Loại trang' },
  { key: 'page_type', label: 'Kiểu trang' },
  { key: 'topics', label: 'Chủ đề' },
  { key: 'scope', label: 'Phạm vi' },
  { key: 'tier', label: 'Tầng URL' },
  { key: 'doc_type', label: 'Loại tài liệu' },
  { key: 'law_scope', label: 'Phạm vi luật' },
  { key: 'effective_from', label: 'Hiệu lực từ' },
  { key: 'effective_to', label: 'Hiệu lực đến' },
  { key: 'valid_until', label: 'Hạn (khuyến mãi)' },
  { key: 'hidden', label: 'Đang ẩn' },
  { key: 'source', label: 'Nguồn' },
  { key: 'pdf_file', label: 'File PDF' },
  { key: 'url_id', label: 'url_id' },
  { key: 'prompt_version', label: 'Prompt format' },
  { key: 'embed_variant', label: 'Biến thể embed' },
  { key: 'content_hash', label: 'content_hash' },
];

type Props = {
  chunks: DrawerChunk[];
  /** vị trí chunk đang xem trong `chunks`; null = đóng */
  index: number | null;
  onIndex: (index: number | null) => void;
};

/** Ngăn kéo bên phải; nút ‹ › (hoặc phím ← →) chuyển giữa các chunk của danh sách đang lọc. */
export default function ChunkDrawer({ chunks, index, onIndex }: Props) {
  const chunk = index == null ? null : chunks[index];
  const close = useCallback(() => onIndex(null), [onIndex]);
  const canPrev = index != null && index > 0;
  const canNext = index != null && index < chunks.length - 1;

  useEffect(() => {
    if (index == null) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'ArrowLeft' && canPrev) onIndex(index - 1);
      if (event.key === 'ArrowRight' && canNext) onIndex(index + 1);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [index, canPrev, canNext, onIndex]);

  return (
    <Modal
      open={chunk != null}
      title={chunk ? `Chunk #${chunk.rank}` : ''}
      onClose={close}
      variant="right"
      width="w-[min(760px,100vw)]"
      footer={
        <div className="flex w-full items-center justify-between">
          <AdminButton disabled={!canPrev} onClick={() => index != null && onIndex(index - 1)}>
            <ChevronLeft size={15} /> Trước
          </AdminButton>
          <span className="text-muted-foreground text-[12px] tabular-nums">
            {index != null ? index + 1 : 0} / {chunks.length}
          </span>
          <AdminButton disabled={!canNext} onClick={() => index != null && onIndex(index + 1)}>
            Sau <ChevronRight size={15} />
          </AdminButton>
        </div>
      }
    >
      {chunk && <ChunkDetail key={`${chunk.chunk_id}-${chunk.rank}`} chunk={chunk} />}
    </Modal>
  );
}

/** Nội dung ngăn kéo cho 1 chunk: phần đầu lấy từ trace, phần còn lại tải từ Qdrant. */
function ChunkDetail({ chunk }: { chunk: DrawerChunk }) {
  const chunkId = chunk.chunk_id || '';
  const load = useCallback(() => adminAPI.kbChunk(chunkId), [chunkId]);
  const { data, error, loading } = useAsync(load);
  const payload = data?.payload;

  const title = text(payload?.title) || chunk.title || '—';
  const section = text(payload?.header) || text(payload?.section) || chunk.section || '';
  const airline = text(payload?.airline) || chunk.airline || '';

  return (
    <div className="space-y-5 text-[13px]">
      <TraceHeader chunk={chunk} title={title} section={section} airline={airline} />

      {!chunkId && <Notice>Lượt này không ghi id chunk nên không tra được nội dung.</Notice>}
      {chunkId && loading && !payload && <p className="text-muted-foreground text-[12px]">Đang tải nội dung từ Qdrant…</p>}
      {chunkId && error && <Notice>{error}</Notice>}

      {payload && (
        <>
          <ContentBlock content={text(payload.text)} />
          <ContextBlock payload={payload} />
          <MetaTable payload={payload} />
          <details className="border-border rounded-xl border">
            <summary className="text-muted-foreground hover:text-foreground cursor-pointer px-3.5 py-2.5 text-[12px] font-medium">
              Toàn bộ payload (JSON) · kho {data?.collection}
            </summary>
            <pre className="bg-muted/40 border-border max-h-[480px] overflow-auto border-t px-3.5 py-3 font-mono text-[11px] leading-relaxed whitespace-pre-wrap">
              {JSON.stringify(payload, null, 2)}
            </pre>
          </details>
        </>
      )}
    </div>
  );
}

/** Tiêu đề trang, đường dẫn mục, hãng, điểm của lượt đó, link trang nguồn. */
function TraceHeader({
  chunk,
  title,
  section,
  airline,
}: {
  chunk: DrawerChunk;
  title: string;
  section: string;
  airline: string;
}) {
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
        {airline && <Chip>{AIRLINE_NAMES[airline] || airline}</Chip>}
        {chunk.category && <Chip>{chunk.category}</Chip>}
        {chunk.used ? (
          <Chip tone="primary">
            <Check size={11} strokeWidth={3} /> Được đưa vào câu trả lời
          </Chip>
        ) : (
          <Chip>Không được dùng</Chip>
        )}
        <Chip>Hybrid {fmtScore(chunk.dense)}</Chip>
        <Chip>Rerank {fmtScore(chunk.rerank)}</Chip>
      </div>
      <h3 className="text-foreground text-[16px] leading-snug font-semibold">{title}</h3>
      {section && <p className="text-muted-foreground text-[12.5px] leading-snug">{section}</p>}
      {chunk.url && (
        <a
          href={chunk.url}
          target="_blank"
          rel="noopener noreferrer"
          className="text-primary inline-flex max-w-full items-center gap-1 text-[12px] hover:underline"
        >
          <ExternalLink size={12} className="shrink-0" />
          <span className="truncate">{chunk.url}</span>
        </a>
      )}
    </div>
  );
}

/** Nội dung chunk (trường `text` — đúng đoạn đưa vào context LLM), kèm nút sao chép. */
function ContentBlock({ content }: { content: string }) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    navigator.clipboard.writeText(content).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    });
  };
  return (
    <section className="space-y-2">
      <div className="flex items-center justify-between">
        <h4 className="text-muted-foreground text-[11px] font-semibold tracking-wider uppercase">Nội dung</h4>
        <button
          onClick={copy}
          disabled={!content}
          className="text-muted-foreground hover:text-foreground inline-flex items-center gap-1 text-[12px] disabled:opacity-40"
        >
          {copied ? <Check size={13} /> : <Copy size={13} />} {copied ? 'Đã chép' : 'Sao chép'}
        </button>
      </div>
      <div className="border-border bg-background rounded-xl border px-4 py-3">
        {content ? <MarkdownRenderer content={content} /> : <span className="text-muted-foreground">(trống)</span>}
      </div>
    </section>
  );
}

/** Ngữ cảnh đi kèm chunk: câu ngữ cảnh, tóm tắt trang, đoạn cha (khi khác nội dung). */
function ContextBlock({ payload }: { payload: Record<string, unknown> }) {
  const contextLine = text(payload.context_line);
  const summary = text(payload.summary);
  const parent = text(payload.parent_text);
  const showParent = parent && parent !== text(payload.text);
  if (!contextLine && !summary && !showParent) return null;
  return (
    <section className="space-y-2">
      <h4 className="text-muted-foreground text-[11px] font-semibold tracking-wider uppercase">Ngữ cảnh</h4>
      <dl className="border-border divide-border/60 divide-y rounded-xl border">
        {contextLine && <ContextRow label="Câu ngữ cảnh">{contextLine}</ContextRow>}
        {summary && <ContextRow label="Tóm tắt trang">{summary}</ContextRow>}
      </dl>
      {showParent && (
        <details className="border-border rounded-xl border">
          <summary className="text-muted-foreground hover:text-foreground cursor-pointer px-3.5 py-2.5 text-[12px] font-medium">
            Đoạn cha (parent_text)
          </summary>
          <div className="border-border border-t px-4 py-3">
            <MarkdownRenderer content={parent} />
          </div>
        </details>
      )}
    </section>
  );
}

function ContextRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[120px_1fr] gap-3 px-3.5 py-2.5">
      <dt className="text-muted-foreground text-[12px]">{label}</dt>
      <dd className="text-foreground text-[12.5px] leading-relaxed">{children}</dd>
    </div>
  );
}

/** Bảng metadata chính — chỉ hiện trường có giá trị. */
function MetaTable({ payload }: { payload: Record<string, unknown> }) {
  const rows = META_FIELDS.map(({ key, label }) => ({ key, label, value: metaValue(payload[key]) })).filter(
    (row) => row.value !== '',
  );
  if (!rows.length) return null;
  return (
    <section className="space-y-2">
      <h4 className="text-muted-foreground text-[11px] font-semibold tracking-wider uppercase">Metadata</h4>
      <dl className="border-border divide-border/60 grid grid-cols-1 divide-y rounded-xl border sm:grid-cols-2 sm:divide-y-0">
        {rows.map((row) => (
          <div key={row.key} className="border-border/60 flex min-w-0 gap-3 px-3.5 py-2 sm:border-b">
            <dt className="text-muted-foreground w-28 shrink-0 text-[12px]">{row.label}</dt>
            <dd className="text-foreground min-w-0 font-mono text-[11.5px] break-all">{row.value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function Chip({ children, tone }: { children: ReactNode; tone?: 'primary' }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-medium ${
        tone === 'primary' ? 'bg-primary/15 text-primary' : 'bg-muted text-muted-foreground'
      }`}
    >
      {children}
    </span>
  );
}

function Notice({ children }: { children: ReactNode }) {
  return (
    <div className="border-destructive/30 bg-destructive/10 text-destructive rounded-xl border px-3.5 py-2.5 text-[12.5px]">
      {children}
    </div>
  );
}

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

/** Giá trị metadata → chữ; rỗng / null / danh sách rỗng → '' (ẩn dòng). */
function metaValue(value: unknown): string {
  if (value == null || value === '') return '';
  if (Array.isArray(value)) return value.length ? value.join(', ') : '';
  if (typeof value === 'boolean') return value ? 'có' : 'không';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

function fmtScore(value: number | null | undefined): string {
  return value == null ? '—' : value.toFixed(2);
}
