import Link from 'next/link';
import type { RunConflict } from '@/types/Admin';

/** Hộp thông báo đầu trang: lỗi (đỏ) / thành công (xanh) / lưu ý (vàng). Rỗng → không hiện. */
export default function Notice({
  text,
  tone = 'error',
  onClose,
}: {
  text?: string | React.ReactNode;
  tone?: 'error' | 'success' | 'warn';
  onClose?: () => void;
}) {
  if (!text) return null;
  const tones = {
    error: 'border-destructive/30 bg-destructive/10 text-destructive',
    success: 'border-primary/30 bg-secondary text-secondary-foreground',
    warn: 'border-accent/30 bg-accent/10 text-accent',
  };
  return (
    <div className={`flex items-start justify-between gap-3 rounded-xl border px-4 py-2.5 text-[13px] ${tones[tone]}`}>
      <div className="min-w-0">{text}</div>
      {onClose && (
        <button onClick={onClose} className="shrink-0 opacity-60 hover:opacity-100" aria-label="Đóng thông báo">
          ×
        </button>
      )}
    </div>
  );
}

/** Lỗi 409 của hàng đợi: nói rõ đang có run khác + link tới run đó. */
export function RunConflictNotice({ conflict, onClose }: { conflict: RunConflict | null; onClose?: () => void }) {
  if (!conflict) return null;
  return (
    <Notice
      tone="warn"
      onClose={onClose}
      text={
        <>
          Mỗi lúc chỉ chạy được 1 lần — đang có lần chạy{' '}
          <Link href={`/admin/pipeline/runs/${conflict.run_id}`} className="font-mono font-semibold underline">
            {conflict.run_id.slice(0, 8)}
          </Link>{' '}
          ({conflict.status}). Đợi xong hoặc huỷ run đó rồi thử lại.
        </>
      }
    />
  );
}
