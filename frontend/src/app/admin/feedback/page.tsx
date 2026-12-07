'use client';
/** Trang admin Đánh giá: xem 👍 / 👎 của người dùng và chuyển 👎 thành case kiểm thử intent. */

import { useCallback, useState } from 'react';
import Link from 'next/link';
import { FlaskConical, MessageCircleMore, ThumbsDown, ThumbsUp } from 'lucide-react';
import { adminAPI } from '@/services/adminAPI';
import type { FeedbackRow } from '@/types/Admin';
import ToEvalModal from '@/components/admin/feedback/ToEvalModal';
import Notice from '@/components/admin/Notice';
import Pager from '@/components/admin/Pager';
import StatusBadge, { Tag } from '@/components/admin/StatusBadge';
import { AdminButton } from '@/components/admin/Modal';
import { useAsync } from '@/components/admin/useAsync';
import { INTENT_LABELS, OUTCOME_STYLE, PIPELINE_AIRLINES, fmtDateTime } from '@/components/admin/format';
import CustomSelect from '@/components/ui/CustomSelect';

const PAGE_SIZE = 30;
const RATINGS: [number, string][] = [
  [-1, '👎 Không hài lòng'],
  [1, '👍 Hài lòng'],
  [0, 'Tất cả'],
];

/** Danh sách đánh giá có lọc theo loại, hãng, khoảng ngày. */
export default function FeedbackPage() {
  const [rating, setRating] = useState(-1);
  const [airline, setAirline] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [page, setPage] = useState(1);
  const [converting, setConverting] = useState<FeedbackRow | null>(null);
  const [message, setMessage] = useState('');

  const load = useCallback(
    () => adminAPI.feedback({ rating, airline, date_from: dateFrom, date_to: dateTo, page, size: PAGE_SIZE }),
    [rating, airline, dateFrom, dateTo, page],
  );
  const feedback = useAsync(load);
  const resetPage = <T,>(setter: (value: T) => void) => (value: T) => {
    setter(value);
    setPage(1);
  };

  return (
    <div className="mx-auto max-w-[1200px] space-y-5 p-4 sm:p-6">
      <header>
        <h1 className="text-foreground text-xl font-semibold tracking-tight">Feedback</h1>
        <p className="text-muted-foreground mt-0.5 text-[13px]">
          Đánh giá của người dùng cho từng câu trả lời. Câu trả lời sai → chuyển thành test case để bộ đánh giá bắt được lần sau.
        </p>
      </header>

      <div className="flex flex-wrap items-center gap-2 text-[13px]">
        <CustomSelect<number>
          value={rating}
          onChange={(val) => resetPage(setRating)(Number(val))}
          options={RATINGS.map(([value, label]) => ({ value, label }))}
          ariaLabel="Lọc theo đánh giá"
          rounded="xl"
        />
        <CustomSelect
          value={airline}
          onChange={(val) => resetPage(setAirline)(val)}
          options={[
            { value: '', label: 'Mọi hãng' },
            ...PIPELINE_AIRLINES.map((code) => ({ value: code, label: code })),
          ]}
          ariaLabel="Lọc theo hãng"
          rounded="xl"
          highlightActive
        />
        <label className="text-muted-foreground flex items-center gap-1.5">
          Từ
          <input
            type="date"
            value={dateFrom}
            onChange={(e) => resetPage(setDateFrom)(e.target.value)}
            className="border-border bg-card text-foreground focus:border-primary focus:ring-ring/20 rounded-xl border px-3 py-1.5 shadow-sm outline-none focus:ring-2"
          />
        </label>
        <label className="text-muted-foreground flex items-center gap-1.5">
          đến
          <input
            type="date"
            value={dateTo}
            onChange={(e) => resetPage(setDateTo)(e.target.value)}
            className="border-border bg-card text-foreground focus:border-primary focus:ring-ring/20 rounded-xl border px-3 py-1.5 shadow-sm outline-none focus:ring-2"
          />
        </label>
      </div>

      <Notice text={message} tone="success" onClose={() => setMessage('')} />
      <Notice text={feedback.error} />

      <div className="space-y-3">
        {feedback.loading && !feedback.data && (
          <div className="border-border bg-card h-32 animate-pulse rounded-2xl border" />
        )}
        {feedback.data && !feedback.data.items.length && (
          <p className="border-border bg-card text-muted-foreground rounded-2xl border border-dashed p-10 text-center text-[13px]">
            Không có feedback nào khớp bộ lọc
          </p>
        )}
        {feedback.data?.items.map((row) => (
          <FeedbackCard key={row.id} row={row} onConvert={() => setConverting(row)} />
        ))}
      </div>
      {feedback.data && (
        <div className="border-border bg-card overflow-hidden rounded-2xl border">
          <Pager page={page} size={PAGE_SIZE} total={feedback.data.total} onPage={setPage} unit="feedback" />
        </div>
      )}

      {converting && (
        <ToEvalModal
          feedback={converting}
          onClose={() => setConverting(null)}
          onSaved={(text) => {
            setMessage(text);
            feedback.reload();
          }}
        />
      )}
    </div>
  );
}

/** Thẻ một đánh giá: câu hỏi, câu trả lời, ghi chú, liên kết tới trace. */
function FeedbackCard({ row, onConvert }: { row: FeedbackRow; onConvert: () => void }) {
  return (
    <article className="border-border bg-card text-card-foreground space-y-2.5 rounded-2xl border p-4 shadow-sm">
      <header className="text-muted-foreground flex flex-wrap items-center gap-2 text-[12px]">
        {row.rating < 0 ? (
          <ThumbsDown size={14} className="text-destructive" />
        ) : (
          <ThumbsUp size={14} className="text-primary" />
        )}
        <span className="tabular-nums">{fmtDateTime(row.created_at)}</span>
        <span>· {row.user_email || 'ẩn danh'}</span>
        {row.airlines.map((code) => (
          <Tag key={code}>{code}</Tag>
        ))}
        {row.intents.map((intent) => (
          <Tag key={intent} tone="violet">
            {INTENT_LABELS[intent] || intent}
          </Tag>
        ))}
        <StatusBadge value={row.outcome} styles={OUTCOME_STYLE} empty="" />
        {row.converted.intent && <Tag tone="amber">Đã có case intent</Tag>}
        <span className="ml-auto flex gap-2">
          {row.turn_id && row.conversation_id && (
            <Link
              href={`/admin/conversations/${row.conversation_id}?turn=${row.turn_id}`}
              className="text-primary inline-flex items-center gap-1 font-medium hover:underline"
            >
              <MessageCircleMore size={13} /> Xem lượt chat & trace
            </Link>
          )}
        </span>
      </header>
      {row.question ? (
        <>
          <p className="text-foreground text-[14px] font-semibold">{row.question}</p>
          <p className="text-foreground/85 line-clamp-4 text-[13px] whitespace-pre-wrap">{row.answer}</p>
        </>
      ) : (
        <p className="text-muted-foreground text-[13px]">Lượt chat này không có trace (tin nhắn cũ) — không xem / chuyển được.</p>
      )}
      {row.comment && (
        <p className="border-destructive/20 bg-destructive/10 text-destructive rounded-xl border px-3 py-2 text-[13px]">
          “{row.comment}”
        </p>
      )}
      {row.question && (
        <div className="flex justify-end">
          <AdminButton onClick={onConvert} disabled={row.converted.intent}>
            <FlaskConical size={14} /> Chuyển thành test case
          </AdminButton>
        </div>
      )}
    </article>
  );
}
