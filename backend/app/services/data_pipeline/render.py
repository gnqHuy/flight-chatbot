"""Hàm dựng chữ để in (CLI). Không đọc DB — nhận dữ liệu đã tính sẵn."""
from app.services.data_pipeline.report import ReportData


def report_text(r: ReportData) -> str:
    lines = ["LOẠI            TRẠNG THÁI       LÝ DO           SỐ URL"]
    for category, status, reason, n in r.rows:
        lines.append(f"{category:15s} {str(status or 'chưa tải'):16s} {str(reason or ''):15s} {n}")
    lines.append(f"\nChunk: {r.n_chunks} (đã nạp Qdrant {r.n_indexed}) | Token LLM đã dùng: {r.tokens:,}")
    if r.needs_review:
        lines.append("\nCẦN XEM TAY (NEEDS_REVIEW) — sửa rồi chạy chunk --include-review, hoặc format --force:")
        for u, v in r.needs_review[:50]:
            v = v or {}
            extra = [f"tỉ lệ dài {v['length_ratio']}"] if "length_ratio" in (v.get("issues") or []) else []
            lines.append(f"  {u}  {v.get('issues')}  {' | '.join(extra)}")
    if r.errors:
        lines.append(f"\nLỖI ({len(r.errors)}):")
        lines += [f"  [{st}] {u}  {(m or '')[:120]}" for u, st, m in r.errors[:30]]
    return "\n".join(lines)
