'use client';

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

const PAGE_SIZE = 30;
const RATINGS: [number, string][] = [
  [-1, '👎 Không hài lòng'],
  [1, '👍 Hài lòng'],
  [0, 'Tất cả'],
];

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
    <div className="mx-auto max-w-[1200px] space-y-4 p-6">
      <header>
        <h1 className="text-xl font-semibold text-slate-900">Feedback</h1>
        <p className="text-[13px] text-slate-500">
          Đánh giá của người dùng cho từng câu trả lời. Câu trả lời sai → chuyển thành test case để bộ đánh giá bắt được lần sau.
        </p>
      </header>

      <div className="flex flex-wrap items-center gap-2 text-[13px]">
        <select value={rating} onChange={(e) => resetPage(setRating)(Number(e.target.value))} className="rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 shadow-sm">
          {RATINGS.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <select value={airline} onChange={(e) => resetPage(setAirline)(e.target.value)} className="rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 shadow-sm">
          <option value="">Mọi hãng</option>
          {PIPELINE_AIRLINES.map((code) => (
            <option key={code}>{code}</option>
          ))}
        </select>
        <label className="flex items-center gap-1 text-slate-500">
          Từ
          <input type="date" value={dateFrom} onChange={(e) => resetPage(setDateFrom)(e.target.value)} className="rounded-xl border border-slate-200 bg-white px-2 py-1 text-slate-700 shadow-sm" />
        </label>
        <label className="flex items-center gap-1 text-slate-500">
          đến
          <input type="date" value={dateTo} onChange={(e) => resetPage(setDateTo)(e.target.value)} className="rounded-xl border border-slate-200 bg-white px-2 py-1 text-slate-700 shadow-sm" />
        </label>
      </div>

      <Notice text={message} tone="success" onClose={() => setMessage('')} />
      <Notice text={feedback.error} />

      <div className="space-y-3">
        {feedback.loading && !feedback.data && <div className="h-32 animate-pulse rounded-2xl border border-slate-200 bg-white" />}
        {feedback.data && !feedback.data.items.length && (
          <p className="rounded-2xl border border-dashed border-slate-200 bg-white p-10 text-center text-[13px] text-slate-400">
            Không có feedback nào khớp bộ lọc
          </p>
        )}
        {feedback.data?.items.map((row) => (
          <FeedbackCard key={row.id} row={row} onConvert={() => setConverting(row)} />
        ))}
      </div>
      {feedback.data && (
        <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white">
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

function FeedbackCard({ row, onConvert }: { row: FeedbackRow; onConvert: () => void }) {
  return (
    <article className="space-y-2 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
      <header className="flex flex-wrap items-center gap-2 text-[12px] text-slate-500">
        {row.rating < 0 ? <ThumbsDown size={14} className="text-red-600" /> : <ThumbsUp size={14} className="text-emerald-600" />}
        <span>{fmtDateTime(row.created_at)}</span>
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
        {row.converted.rag && <Tag tone="amber">Đã có case rag</Tag>}
        {row.converted.intent && <Tag tone="amber">Đã có case intent</Tag>}
        <span className="ml-auto flex gap-2">
          {row.turn_id && row.conversation_id && (
            <Link href={`/admin/conversations/${row.conversation_id}?turn=${row.turn_id}`} className="inline-flex items-center gap-1 text-primary hover:underline">
              <MessageCircleMore size={13} /> Xem lượt chat & trace
            </Link>
          )}
        </span>
      </header>
      {row.question ? (
        <>
          <p className="text-[14px] font-medium text-slate-900">{row.question}</p>
          <p className="line-clamp-4 text-[13px] whitespace-pre-wrap text-slate-600">{row.answer}</p>
        </>
      ) : (
        <p className="text-[13px] text-slate-400">Lượt chat này không có trace (tin nhắn cũ) — không xem / chuyển được.</p>
      )}
      {row.comment && <p className="rounded-lg bg-red-50 px-3 py-2 text-[13px] text-red-800">“{row.comment}”</p>}
      {row.question && (
        <div className="flex justify-end">
          <AdminButton onClick={onConvert} disabled={row.converted.rag && row.converted.intent}>
            <FlaskConical size={14} /> Chuyển thành test case
          </AdminButton>
        </div>
      )}
    </article>
  );
}
