/** Bộ lọc trước/sau lượt chat: khoá thêm hoặc đổi = xanh, khoá bị xoá = đỏ, không đổi = xám. */
export default function FilterDiff({ before, after }: { before: Record<string, unknown>; after: Record<string, unknown> }) {
  const keys = [...new Set([...Object.keys(before || {}), ...Object.keys(after || {})])].sort();
  if (!keys.length) return <p className="text-[12px] text-slate-400">Không có bộ lọc tìm vé.</p>;
  const show = (v: unknown) => (Array.isArray(v) ? v.join(', ') : typeof v === 'object' ? JSON.stringify(v) : String(v));
  return (
    <div className="flex flex-wrap gap-1.5 text-[12px]">
      {keys.map((k) => {
        const inB = k in (before || {}), inA = k in (after || {});
        const changed = inB && inA && show(before[k]) !== show(after[k]);
        const cls = !inA
          ? 'border-red-200 bg-red-50 text-red-700 line-through'
          : !inB || changed
            ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
            : 'border-slate-200 bg-slate-50 text-slate-600';
        return (
          <span key={k} className={`rounded-lg border px-2 py-0.5 ${cls}`}>
            {k}: {inA ? show(after[k]) : show(before[k])}
            {changed && <span className="ml-1 text-slate-400">(trước: {show(before[k])})</span>}
          </span>
        );
      })}
    </div>
  );
}
