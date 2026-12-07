/** Bảng chunk truy xuất của một lượt chat (điểm hybrid, điểm rerank, chunk được dùng). */
import type { RetrievedChunk } from '@/types/Admin';
import { ACCENT, ACCENT_SOFT, AIRLINE_COLORS } from './format';

/** Thanh điểm kèm số. */
const ScoreBar = ({ v, color }: { v?: number | null; color: string }) =>
  v == null ? (
    <span className="text-muted-foreground/50 tabular-nums">—</span>
  ) : (
    <div className="flex items-center justify-end gap-2">
      <div className="bg-muted h-1.5 w-14 overflow-hidden rounded-full">
        <div
          className="h-full rounded-full transition-all"
          style={{ width: `${Math.max(0, Math.min(1, v)) * 100}%`, background: color }}
        />
      </div>
      <span className="text-foreground w-8 text-right font-mono text-[11.5px] font-medium tabular-nums">
        {v.toFixed(2)}
      </span>
    </div>
  );

/** Chunk đã truy xuất: điểm hiển thị bằng thanh trong ô để so nhanh; dòng mờ = không được đưa vào LLM. */
export default function RetrievedTable({ items }: { items: RetrievedChunk[] }) {
  if (!items.length) {
    return (
      <div className="border-border bg-muted/50 text-muted-foreground rounded-xl border px-3.5 py-3 text-[12px]">
        Lượt này không truy xuất tri thức (hoặc không có kết quả).
      </div>
    );
  }
  return (
    <div className="border-border bg-card overflow-x-auto rounded-xl border">
      <table className="w-full text-left text-[12px]">
        <thead className="border-border bg-muted/60 text-muted-foreground border-b text-[11px] uppercase tracking-wider">
          <tr>
            <th className="py-2 pr-2 pl-3 font-semibold tabular-nums">#</th>
            <th className="py-2 pr-2 font-semibold">Hãng</th>
            <th className="py-2 pr-3 font-semibold">Mục</th>
            <th
              className="py-2 pr-3 text-right font-semibold"
              title="Điểm tìm kiếm hybrid (dense + sparse, RRF), chuẩn hoá theo kết quả đầu"
            >
              Hybrid
            </th>
            <th className="py-2 pr-3 text-right font-semibold">Rerank</th>
            <th className="py-2 pr-3 text-center font-semibold">Dùng</th>
          </tr>
        </thead>
        <tbody className="divide-border/50 divide-y">
          {items.map((c, i) => (
            <tr
              key={`${c.chunk_id}-${i}`}
              className={`transition-colors ${
                c.used ? 'hover:bg-muted/40' : 'text-muted-foreground opacity-55 hover:opacity-85'
              }`}
            >
              <td className="text-muted-foreground py-2 pr-2 pl-3 font-mono text-[11px] tabular-nums">{i + 1}</td>
              <td className="py-2 pr-2">
                {c.airline ? (
                  <span
                    className="text-primary-foreground inline-flex items-center rounded-md px-1.5 py-0.5 text-[10px] font-semibold tracking-wide"
                    style={{ background: AIRLINE_COLORS[c.airline] || 'var(--muted-foreground)' }}
                  >
                    {c.airline}
                  </span>
                ) : (
                  <span className="text-muted-foreground/50">—</span>
                )}
              </td>
              <td className="max-w-[200px] py-2 pr-3">
                {c.url ? (
                  <a
                    href={c.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-foreground hover:text-primary block truncate font-medium underline-offset-2 hover:underline"
                    title={c.url}
                  >
                    {c.section || c.url}
                  </a>
                ) : (
                  <span className="text-foreground block truncate">{c.section || c.chunk_id}</span>
                )}
              </td>
              <td className="py-2 pr-3 text-right">
                <ScoreBar v={c.dense} color={ACCENT_SOFT} />
              </td>
              <td className="py-2 pr-3 text-right">
                <ScoreBar v={c.rerank} color={ACCENT} />
              </td>
              <td className="py-2 pr-3 text-center">
                {c.used ? (
                  <span className="bg-primary/15 text-primary inline-flex h-4 w-4 items-center justify-center rounded-full text-[10px] font-bold">
                    ✓
                  </span>
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
