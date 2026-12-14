'use client';
/** Bảng chunk truy xuất của một lượt chat (điểm hybrid, điểm rerank, chunk được dùng) — trang trace hội thoại.
 *  Một lượt chính sách 2 hãng truy xuất 50–60 chunk → chia tab theo hãng, mặc định chỉ hiện chunk được đưa vào LLM,
 *  phân trang PAGE_SIZE dòng (trước đây hiện cả danh sách, panel trace dài cả chục màn hình).
 *  Bấm 1 dòng → ChunkDrawer: nội dung + metadata của chunk (đọc từ Qdrant). */
import { useMemo, useState } from 'react';
import { Check } from 'lucide-react';
import type { RetrievedChunk } from '@/types/Admin';
import { ACCENT, ACCENT_SOFT, AIRLINE_NAMES } from './format';
import Tabs from './Tabs';
import Pager from './Pager';
import ChunkDrawer from './ChunkDrawer';

const PAGE_SIZE = 5;
const GENERAL_KEY = 'GEN';             // chunk không gắn hãng (quy định chung — văn bản luật)
const AIRLINE_ORDER = ['VN', 'VJ', 'QH', GENERAL_KEY];

type Scope = 'used' | 'all';
type RankedChunk = RetrievedChunk & { rank: number };

/** Chunk đã truy xuất theo hãng; số # là thứ hạng gốc trong toàn lượt. Dòng mờ = không được đưa vào LLM. */
export default function RetrievedTable({ items }: { items: RetrievedChunk[] }) {
  const groups = useMemo(() => groupByAirline(items), [items]);
  const groupKeys = useMemo(() => sortedKeys(groups), [groups]);
  const [airline, setAirline] = useState(groupKeys[0] ?? '');
  const groupItems = groups.get(airline) ?? [];
  const usedCount = groupItems.filter((chunk) => chunk.used).length;
  const [scope, setScope] = useState<Scope>(usedCount ? 'used' : 'all');
  const [page, setPage] = useState(1);
  // vị trí chunk đang mở trong `visible` (danh sách đã lọc theo tab + phạm vi); null = ngăn kéo đóng
  const [openIndex, setOpenIndex] = useState<number | null>(null);

  if (!items.length) {
    return (
      <div className="border-border bg-muted/50 text-muted-foreground rounded-xl border px-3.5 py-3 text-[12px]">
        Lượt này không truy xuất tri thức (hoặc không có kết quả).
      </div>
    );
  }

  const visible = scope === 'used' ? groupItems.filter((chunk) => chunk.used) : groupItems;
  const pageStart = (page - 1) * PAGE_SIZE;
  const pageItems = visible.slice(pageStart, page * PAGE_SIZE);
  // chuyển ‹ › trong ngăn kéo sang chunk ở trang khác → bảng nhảy theo trang đó
  const openChunk = (index: number | null) => {
    setOpenIndex(index);
    if (index != null) setPage(Math.floor(index / PAGE_SIZE) + 1);
  };

  const changeAirline = (key: string) => {
    const nextUsed = (groups.get(key) ?? []).some((chunk) => chunk.used);
    setAirline(key);
    setScope(nextUsed ? 'used' : 'all');
    setPage(1);
  };
  const changeScope = (next: Scope) => {
    setScope(next);
    setPage(1);
  };

  return (
    <div className="space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        {groupKeys.length > 1 ? (
          <Tabs
            tabs={groupKeys.map((key) => ({ key, label: airlineLabel(key), count: groups.get(key)?.length }))}
            value={airline}
            onChange={changeAirline}
          />
        ) : (
          <span className="text-foreground text-[13px] font-medium">{airlineLabel(airline)}</span>
        )}
        <ScopeToggle scope={scope} usedCount={usedCount} total={groupItems.length} onChange={changeScope} />
      </div>

      <div className="border-border bg-card overflow-hidden rounded-xl border">
        <table className="w-full table-fixed text-left text-[12px]">
          <thead className="border-border bg-muted/60 text-muted-foreground border-b text-[11px] tracking-wider uppercase">
            <tr>
              <th className="w-10 py-2 pr-1 pl-3 font-semibold tabular-nums">#</th>
              <th className="py-2 pr-3 font-semibold">Mục</th>
              <th
                className="w-28 py-2 pr-3 text-right font-semibold"
                title="Điểm tìm kiếm hybrid (dense + sparse, RRF), chuẩn hoá theo kết quả đầu"
              >
                Hybrid
              </th>
              <th className="w-28 py-2 pr-3 text-right font-semibold">Rerank</th>
            </tr>
          </thead>
          <tbody className="divide-border/50 divide-y">
            {pageItems.map((chunk, i) => (
              <ChunkRow
                key={`${chunk.chunk_id}-${chunk.rank}`}
                chunk={chunk}
                selected={openIndex === pageStart + i}
                onOpen={() => openChunk(pageStart + i)}
              />
            ))}
            {!pageItems.length && (
              <tr>
                <td colSpan={4} className="text-muted-foreground px-3 py-3 text-center text-[12px]">
                  Không có chunk nào của hãng này được đưa vào câu trả lời.
                </td>
              </tr>
            )}
          </tbody>
        </table>
        {visible.length > PAGE_SIZE && (
          <Pager page={page} size={PAGE_SIZE} total={visible.length} onPage={setPage} unit="chunk" />
        )}
      </div>
      <ChunkDrawer chunks={visible} index={openIndex} onIndex={openChunk} />
    </div>
  );
}

/** Nút chọn phạm vi: chỉ chunk được đưa vào LLM / mọi chunk đã truy xuất. */
function ScopeToggle({
  scope,
  usedCount,
  total,
  onChange,
}: {
  scope: Scope;
  usedCount: number;
  total: number;
  onChange: (scope: Scope) => void;
}) {
  const options: { key: Scope; label: string; count: number }[] = [
    { key: 'used', label: 'Được dùng', count: usedCount },
    { key: 'all', label: 'Tất cả', count: total },
  ];
  return (
    <div className="bg-muted/70 flex rounded-lg p-0.5 text-[12px]">
      {options.map((option) => (
        <button
          key={option.key}
          type="button"
          onClick={() => onChange(option.key)}
          className={`focus-visible:ring-ring rounded-md px-2.5 py-1 font-medium transition-colors focus-visible:ring-2 focus-visible:outline-none ${
            scope === option.key ? 'bg-card text-foreground shadow-2xs' : 'text-muted-foreground hover:text-foreground'
          }`}
        >
          {option.label}
          <span className="text-muted-foreground ml-1 tabular-nums">{option.count}</span>
        </button>
      ))}
    </div>
  );
}

/** Một dòng chunk: thứ hạng gốc, trang nguồn + mục trong trang, dấu ✓ nếu được dùng, 2 thanh điểm. */
function ChunkRow({ chunk, selected, onOpen }: { chunk: RankedChunk; selected: boolean; onOpen: () => void }) {
  const { page, section } = chunkLabels(chunk);
  const tooltip = [page, section, chunk.url].filter(Boolean).join('\n');
  return (
    <tr
      onClick={onOpen}
      onKeyDown={(event) => (event.key === 'Enter' || event.key === ' ') && (event.preventDefault(), onOpen())}
      tabIndex={0}
      title="Bấm để xem nội dung chunk"
      className={`focus-visible:ring-ring cursor-pointer transition-colors focus-visible:ring-2 focus-visible:outline-none focus-visible:ring-inset ${
        selected ? 'bg-primary/10' : ''
      } ${chunk.used ? 'hover:bg-muted/50' : 'text-muted-foreground opacity-60 hover:opacity-90'}`}
    >
      <td className="text-muted-foreground py-2 pr-1 pl-3 align-top font-mono text-[11px] tabular-nums">{chunk.rank}</td>
      <td className="py-2 pr-3">
        <div className="flex min-w-0 items-start gap-1.5">
          <span
            className={`mt-0.5 inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full ${
              chunk.used ? 'bg-primary/15 text-primary' : 'invisible'
            }`}
            title={chunk.used ? 'Được đưa vào câu trả lời' : undefined}
          >
            <Check size={10} strokeWidth={3} />
          </span>
          <div className="min-w-0" title={tooltip}>
            {chunk.url ? (
              <a
                href={chunk.url}
                target="_blank"
                rel="noopener noreferrer"
                onClick={(event) => event.stopPropagation()}
                className="text-foreground hover:text-primary block truncate font-medium underline-offset-2 hover:underline"
              >
                {page}
              </a>
            ) : (
              <span className="text-foreground block truncate font-medium">{page}</span>
            )}
            {section && <p className="text-muted-foreground truncate text-[11.5px]">{section}</p>}
          </div>
        </div>
      </td>
      <td className="py-2 pr-3 text-right">
        <ScoreBar value={chunk.dense} color={ACCENT_SOFT} />
      </td>
      <td className="py-2 pr-3 text-right">
        <ScoreBar value={chunk.rerank} color={ACCENT} />
      </td>
    </tr>
  );
}

/**
 * Dòng 1 = trang nguồn, dòng 2 = mục trong trang.
 * Lượt cũ không ghi tiêu đề trang → dòng 1 dựng từ URL (tên miền + đoạn cuối đường dẫn).
 */
function chunkLabels(chunk: RankedChunk): { page: string; section: string | null } {
  const section = chunk.section?.trim() || null;
  if (chunk.title?.trim()) return { page: chunk.title.trim(), section };
  if (chunk.url) return { page: pageFromUrl(chunk.url), section };
  return { page: section || chunk.chunk_id || '—', section: null };
}

function pageFromUrl(url: string): string {
  try {
    const parsed = new URL(url);
    const lastSegment = parsed.pathname.split('/').filter(Boolean).pop() || '';
    const host = parsed.hostname.replace(/^www\./, '');
    return lastSegment ? `${host} › ${decodeURIComponent(lastSegment).replace(/\.html?$/, '')}` : host;
  } catch {
    return url;
  }
}

/** Thanh điểm kèm số. */
function ScoreBar({ value, color }: { value?: number | null; color: string }) {
  if (value == null) return <span className="text-muted-foreground/50 tabular-nums">—</span>;
  return (
    <div className="flex items-center justify-end gap-2">
      <div className="bg-muted h-1.5 w-12 overflow-hidden rounded-full">
        <div
          className="h-full rounded-full transition-all"
          style={{ width: `${Math.max(0, Math.min(1, value)) * 100}%`, background: color }}
        />
      </div>
      <span className="text-foreground w-8 text-right font-mono text-[11.5px] font-medium tabular-nums">
        {value.toFixed(2)}
      </span>
    </div>
  );
}

/** Chunk theo hãng, giữ thứ hạng gốc (#) của cả lượt. */
function groupByAirline(items: RetrievedChunk[]): Map<string, RankedChunk[]> {
  const groups = new Map<string, RankedChunk[]>();
  items.forEach((chunk, index) => {
    const key = chunk.airline || GENERAL_KEY;
    const group = groups.get(key) ?? [];
    group.push({ ...chunk, rank: index + 1 });
    groups.set(key, group);
  });
  return groups;
}

/** Thứ tự tab: VN → VJ → hãng khác → quy định chung. */
function sortedKeys(groups: Map<string, RankedChunk[]>): string[] {
  const position = (key: string) => {
    const index = AIRLINE_ORDER.indexOf(key);
    return index < 0 ? AIRLINE_ORDER.length - 1 : index;
  };
  return [...groups.keys()].sort((left, right) => position(left) - position(right));
}

function airlineLabel(key: string): string {
  if (key === GENERAL_KEY) return 'Quy định chung';
  return AIRLINE_NAMES[key] ?? key;
}
