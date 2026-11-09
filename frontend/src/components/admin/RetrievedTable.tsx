import type { RetrievedChunk } from '@/types/Admin';
import { ACCENT, ACCENT_SOFT, AIRLINE_COLORS } from './format';

const ScoreBar = ({ v, color }: { v?: number | null; color: string }) =>
  v == null ? (
    <span className="text-slate-300">—</span>
  ) : (
    <div className="flex items-center gap-2">
      <div className="h-2 w-16 rounded bg-slate-100">
        <div className="h-2 rounded" style={{ width: `${Math.max(0, Math.min(1, v)) * 100}%`, background: color }} />
      </div>
      <span className="text-slate-600 tabular-nums">{v.toFixed(2)}</span>
    </div>
  );

/** Chunk đã truy xuất: điểm hiển thị bằng thanh trong ô để so nhanh; dòng mờ = không được đưa vào LLM. */
export default function RetrievedTable({ items }: { items: RetrievedChunk[] }) {
  if (!items.length) {
    return <p className="text-[12px] text-slate-400">Lượt này không truy xuất tri thức (hoặc không có kết quả).</p>;
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-[12px]">
        <thead className="text-slate-500">
          <tr>
            <th className="py-1.5 pr-2 font-medium">#</th>
            <th className="py-1.5 pr-2 font-medium">Hãng</th>
            <th className="py-1.5 pr-2 font-medium">Mục</th>
            <th className="py-1.5 pr-2 font-medium" title="Điểm tìm kiếm hybrid (dense + sparse, RRF), chuẩn hoá theo kết quả đầu">Hybrid</th>
            <th className="py-1.5 pr-2 font-medium">Rerank</th>
            <th className="py-1.5 font-medium">Dùng</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {items.map((c, i) => (
            <tr key={`${c.chunk_id}-${i}`} className={c.used ? '' : 'opacity-50'}>
              <td className="py-1.5 pr-2 text-slate-400">{i + 1}</td>
              <td className="py-1.5 pr-2">
                {c.airline && (
                  <span className="rounded px-1.5 py-0.5 text-[10px] font-semibold text-white" style={{ background: AIRLINE_COLORS[c.airline] || '#64748b' }}>
                    {c.airline}
                  </span>
                )}
              </td>
              <td className="max-w-[220px] py-1.5 pr-2">
                {c.url ? (
                  <a href={c.url} target="_blank" rel="noopener noreferrer" className="block truncate text-slate-700 hover:text-primary" title={c.url}>
                    {c.section || c.url}
                  </a>
                ) : (
                  <span className="block truncate text-slate-700">{c.section || c.chunk_id}</span>
                )}
              </td>
              <td className="py-1.5 pr-2"><ScoreBar v={c.dense} color={ACCENT_SOFT} /></td>
              <td className="py-1.5 pr-2"><ScoreBar v={c.rerank} color={ACCENT} /></td>
              <td className="py-1.5">{c.used ? '✓' : ''}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
