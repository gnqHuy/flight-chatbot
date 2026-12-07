'use client';
/** Nút đánh giá 👍 / 👎 dưới câu trả lời của bot. */

import { useState } from 'react';
import { ThumbsDown, ThumbsUp } from 'lucide-react';
import { chatAPI } from '@/services/chatAPI';
import { notify } from '@/lib/notify';

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

type Props = { conversationId: string; messageId: string; initial: number | null };

/** 👍/👎 dưới câu trả lời của bot. Bấm lại nút đang chọn = bỏ đánh giá. 👎 mở ô ghi chú tuỳ chọn. */
export default function FeedbackBar({ conversationId, messageId, initial }: Props) {
  const [rating, setRating] = useState<number | null>(initial);
  const [askComment, setAskComment] = useState(false);
  const [comment, setComment] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  // Tin nhắn tạm (id sinh ở client khi lỗi mạng) không có trong database → không hiện nút
  if (!UUID_RE.test(messageId)) return null;

  const send = async (value: 1 | -1, note?: string) => {
    setBusy(true);
    setError('');
    const prev = rating;
    try {
      if (prev === value && note === undefined) {
        setRating(null);
        setAskComment(false);
        await chatAPI.clearFeedback(conversationId, messageId);
        notify.info('Đã bỏ đánh giá câu trả lời', { id: `fb-${messageId}` });
      } else {
        setRating(value);
        setAskComment(value === -1 && note === undefined);
        await chatAPI.setFeedback(conversationId, messageId, value, note);
        if (value === 1 || note !== undefined) {
          notify.success('Cảm ơn bạn đã gửi đánh giá!', { id: `fb-${messageId}` });
        }
      }
    } catch {
      setRating(prev);
      setError('Không gửi được đánh giá. Vui lòng thử lại.');
      notify.error('Không gửi được đánh giá', {
        id: `fb-err-${messageId}`,
        description: 'Vui lòng kiểm tra kết nối và thử lại.',
      });
    } finally {
      setBusy(false);
    }
  };

  const btn = (active: boolean) =>
    `focus-visible:ring-ring rounded-lg p-1.5 transition-colors focus-visible:ring-2 focus-visible:outline-none disabled:opacity-50 ${
      active
        ? 'bg-primary/10 text-primary'
        : 'text-muted-foreground/75 hover:bg-muted hover:text-foreground'
    }`;

  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center gap-0.5">
        <button
          type="button"
          title="Câu trả lời hữu ích"
          aria-label="Câu trả lời hữu ích"
          aria-pressed={rating === 1}
          disabled={busy}
          onClick={() => send(1)}
          className={btn(rating === 1)}
        >
          <ThumbsUp size={13.5} />
        </button>
        <button
          type="button"
          title="Câu trả lời chưa tốt"
          aria-label="Câu trả lời chưa tốt"
          aria-pressed={rating === -1}
          disabled={busy}
          onClick={() => send(-1)}
          className={btn(rating === -1)}
        >
          <ThumbsDown size={13.5} />
        </button>
        {error && <span className="text-destructive ml-1 text-[11.5px]">{error}</span>}
      </div>
      {askComment && (
        <form
          className="flex flex-wrap items-center gap-1.5"
          onSubmit={(e) => {
            e.preventDefault();
            if (comment.trim()) send(-1, comment.trim());
            setAskComment(false);
          }}
        >
          <input
            autoFocus
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            placeholder="Câu trả lời chưa đúng ở đâu? (tuỳ chọn)"
            maxLength={1000}
            className="border-border bg-card text-foreground placeholder:text-muted-foreground focus:border-primary focus:ring-ring/20 w-60 max-w-full rounded-lg border px-2.5 py-1.5 text-[16px] outline-none focus:ring-2 sm:w-64 sm:text-[12.5px]"
          />
          <button
            type="submit"
            disabled={busy}
            className="bg-primary text-primary-foreground hover:bg-accent focus-visible:ring-ring rounded-lg px-2.5 py-1.5 text-[12px] font-semibold transition-colors focus-visible:ring-2 focus-visible:outline-none disabled:opacity-50"
          >
            Gửi
          </button>
          <button
            type="button"
            onClick={() => setAskComment(false)}
            className="text-muted-foreground hover:text-foreground px-1.5 py-1 text-[12px]"
          >
            Đóng
          </button>
        </form>
      )}
    </div>
  );
}
