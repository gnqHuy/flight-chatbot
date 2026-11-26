/** Bộ lọc trước/sau lượt chat: khoá thêm hoặc đổi = xanh, khoá bị xoá = đỏ, không đổi = xám. */
export default function FilterDiff({ before, after }: { before: Record<string, unknown>; after: Record<string, unknown> }) {
  const keys = [...new Set([...Object.keys(before || {}), ...Object.keys(after || {})])].sort();
  if (!keys.length) return <p className="text-muted-foreground text-[12px]">Không có bộ lọc tìm vé.</p>;
  const show = (v: unknown) => (Array.isArray(v) ? v.join(', ') : typeof v === 'object' ? JSON.stringify(v) : String(v));
  return (
    <div className="flex flex-wrap gap-1.5 text-[12px]">
      {keys.map((k) => {
        const inB = k in (before || {}), inA = k in (after || {});
        const changed = inB && inA && show(before[k]) !== show(after[k]);
        const cls = !inA
          ? 'border-destructive/30 bg-destructive/10 text-destructive line-through'
          : !inB || changed
            ? 'border-primary/30 bg-primary/10 text-primary font-medium'
            : 'border-border bg-muted text-muted-foreground';
        return (
          <span key={k} className={`rounded-lg border px-2 py-0.5 font-mono text-[11.5px] ${cls}`}>
            {k}: {inA ? show(after[k]) : show(before[k])}
            {changed && <span className="text-muted-foreground ml-1 font-sans">(trước: {show(before[k])})</span>}
          </span>
        );
      })}
    </div>
  );
}
