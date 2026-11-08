'use client';

import { useState } from 'react';
import { ThumbsDown, ThumbsUp } from 'lucide-react';
import { chatAPI } from '@/services/chatAPI';

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

type Props = { conversationId: string; messageId: string; initial: number | null };

/** 👍/👎 dưới câu trả lời của bot. Bấm lại nút đang chọn = bỏ đánh giá. 👎 mở ô ghi chú tuỳ chọn. */
export default function FeedbackBar({ conversationId, messageId, initial }: Props) {
  const [rating, setRating] = useState<number | null>(initial);
  const [askComment, setAskComment] = useState(false);
  const [comment, setComment] = useState('');
  const [busy, setBusy] = useState(false);

  // Tin nhắn tạm (id sinh ở client khi lỗi mạng) không có trong database → không hiện nút
  if (!UUID_RE.test(messageId)) return null;

  const send = async (value: 1 | -1, note?: string) => {
    setBusy(true);
    const prev = rating;
    try {
      if (prev === value && note === undefined) {
        setRating(null);
        setAskComment(false);
        await chatAPI.clearFeedback(conversationId, messageId);
      } else {
        setRating(value);
        setAskComment(value === -1 && note === undefined);
        await chatAPI.setFeedback(conversationId, messageId, value, note);
      }
    } catch {
      setRating(prev);
    } finally {
      setBusy(false);
    }
  };

  const btn = (active: boolean) =>
    `rounded-lg p-1.5 transition-colors disabled:opacity-50 ${
      active ? 'bg-primary/10 text-primary' : 'text-slate-400 hover:bg-slate-100 hover:text-slate-600'
    }`;

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center gap-1">
        <button type="button" title="Câu trả lời hữu ích" disabled={busy} onClick={() => send(1)} className={btn(rating === 1)}>
          <ThumbsUp size={15} />
        </button>
        <button type="button" title="Câu trả lời chưa tốt" disabled={busy} onClick={() => send(-1)} className={btn(rating === -1)}>
          <ThumbsDown size={15} />
        </button>
      </div>
      {askComment && (
        <form
          className="flex items-center gap-2"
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
            placeholder="Câu trả lời sai ở đâu? (tuỳ chọn)"
            maxLength={1000}
            className="w-64 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-[13px] outline-none focus:border-primary"
          />
          <button type="submit" className="rounded-lg bg-primary px-3 py-1.5 text-[12px] font-semibold text-white">
            Gửi
          </button>
        </form>
      )}
    </div>
  );
}
