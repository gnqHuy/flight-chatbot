'use client';
/** Trang admin Hội thoại: tra cứu các lượt chat theo từ khoá, kết quả, đánh giá, intent, hãng, độ trễ. */

import { Suspense, useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { AlertTriangle, MessageSquareOff, RotateCcw, Search, ThumbsDown, Timer } from 'lucide-react';
import { adminAPI, errorText } from '@/services/adminAPI';
import type { AdminConversationRow, Page } from '@/types/Admin';
import FilterBar from '@/components/admin/FilterBar';
import { useAdminFilters } from '@/components/admin/useAdminFilters';
import { AIRLINE_COLORS, INTENT_LABELS, fmtDateTime, fmtMs, fmtUsd } from '@/components/admin/format';
import CustomSelect from '@/components/ui/CustomSelect';

const SIZE = 30;

/** Bảng lượt chat có bộ lọc và phân trang. */
function ConversationList() {
  const { params, set } = useAdminFilters();
  const [data, setData] = useState<Page<AdminConversationRow>>();
  const [q, setQ] = useState(params.get('q') || '');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const page = Number(params.get('page') || 1);

  const load = useCallback(() => {
    setLoading(true);
    setError('');
    adminAPI
      .conversations({
        from: params.get('from'),
        to: params.get('to'),
        airline: params.get('airline'),
        q: params.get('q'),
        outcome: params.get('outcome'),
        feedback: params.get('feedback'),
        intent: params.get('intent'),
        min_latency_ms: params.get('min_latency_ms'),
        page,
        size: SIZE,
      })
      .then(setData)
      .catch((e) => setError(errorText(e)))
      .finally(() => setLoading(false));
  }, [params, page]);

  useEffect(() => {
    load();
  }, [load]);

  const chip = (key: string, value: string, label: string, icon?: React.ReactNode) => {
    const on = params.get(key) === value;
    return (
      <button
        type="button"
        onClick={() => set({ [key]: on ? undefined : value, page: undefined })}
        className={`flex items-center gap-1.5 rounded-full border px-3 py-1 text-[12px] font-medium transition-colors ${
          on
            ? 'border-primary bg-primary text-primary-foreground shadow-2xs'
            : 'border-border bg-card text-muted-foreground hover:border-primary/40 hover:bg-muted hover:text-foreground'
        }`}
      >
        {icon}
        {label}
      </button>
    );
  };

  const pages = data ? Math.max(1, Math.ceil(data.total / SIZE)) : 1;

  return (
    <div className="mx-auto max-w-[1400px] space-y-5 p-4 sm:p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-foreground text-xl font-semibold tracking-tight">Hội thoại & Trace</h1>
          <p className="text-muted-foreground mt-0.5 text-[13px]">
            Bấm một hội thoại để xem từng lượt hỏi đáp và trace chi tiết của nó
          </p>
        </div>
        <FilterBar />
      </header>

      <div className="flex flex-wrap items-center gap-2">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            set({ q: q.trim() || undefined, page: undefined });
          }}
          className="border-border bg-card focus-within:border-primary flex w-full items-center gap-2 rounded-xl border px-3 py-1.5 shadow-sm transition-colors sm:w-auto"
        >
          <Search size={15} className="text-muted-foreground shrink-0" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Tìm theo nội dung, tiêu đề, email…"
            className="text-foreground placeholder:text-muted-foreground w-full bg-transparent text-[13px] outline-none sm:w-72"
          />
        </form>
        {chip('outcome', 'error', 'Có lỗi', <AlertTriangle size={13} />)}
        {chip('outcome', 'not_found', 'Không tìm thấy')}
        {chip('feedback', 'down', 'Bị 👎', <ThumbsDown size={13} />)}
        {chip('min_latency_ms', '8000', 'Chậm > 8 giây', <Timer size={13} />)}
        <CustomSelect
          value={params.get('intent') || ''}
          onChange={(val) => set({ intent: val || undefined, page: undefined })}
          options={[
            { value: '', label: 'Mọi ý định' },
            ...Object.entries(INTENT_LABELS).map(([k, v]) => ({ value: k, label: v })),
          ]}
          ariaLabel="Lọc theo ý định"
          rounded="full"
          size="sm"
          highlightActive
        />
      </div>

      {error && (
        <div className="border-destructive/30 bg-destructive/10 text-destructive flex items-center justify-between gap-3 rounded-xl border px-4 py-3 text-[13px]">
          <span>{error}</span>
          <button
            type="button"
            onClick={load}
            className="bg-destructive text-destructive-foreground inline-flex items-center gap-1.5 rounded-lg px-3 py-1 text-[12px] font-semibold"
          >
            <RotateCcw size={13} /> Thử lại
          </button>
        </div>
      )}

      <div className="border-border bg-card overflow-hidden rounded-2xl border shadow-sm">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[880px] text-left text-[13px]">
            <thead className="border-border bg-muted/60 text-muted-foreground border-b text-[11.5px] uppercase tracking-wider">
              <tr>
                <th className="px-4 py-3 font-semibold">Cập nhật</th>
                <th className="px-4 py-3 font-semibold">Hội thoại</th>
                <th className="px-4 py-3 font-semibold">Người dùng</th>
                <th className="px-4 py-3 text-right font-semibold">Lượt</th>
                <th className="px-4 py-3 font-semibold">Ý định chính</th>
                <th className="px-4 py-3 font-semibold">Hãng</th>
                <th className="px-4 py-3 font-semibold">Cờ</th>
                <th className="px-4 py-3 text-right font-semibold">Chậm nhất</th>
                <th className="px-4 py-3 text-right font-semibold">Chi phí</th>
              </tr>
            </thead>
            <tbody className="divide-border/50 divide-y">
              {loading && !data &&
                Array.from({ length: 8 }).map((_, idx) => (
                  <tr key={idx}>
                    <td className="px-4 py-3"><div className="bg-muted h-4 w-28 animate-pulse rounded" /></td>
                    <td className="px-4 py-3"><div className="bg-muted h-4 w-48 animate-pulse rounded" /></td>
                    <td className="px-4 py-3"><div className="bg-muted h-4 w-36 animate-pulse rounded" /></td>
                    <td className="px-4 py-3 text-right"><div className="bg-muted ml-auto h-4 w-8 animate-pulse rounded" /></td>
                    <td className="px-4 py-3"><div className="bg-muted h-4 w-24 animate-pulse rounded" /></td>
                    <td className="px-4 py-3"><div className="bg-muted h-4 w-12 animate-pulse rounded" /></td>
                    <td className="px-4 py-3"><div className="bg-muted h-4 w-16 animate-pulse rounded" /></td>
                    <td className="px-4 py-3 text-right"><div className="bg-muted ml-auto h-4 w-14 animate-pulse rounded" /></td>
                    <td className="px-4 py-3 text-right"><div className="bg-muted ml-auto h-4 w-14 animate-pulse rounded" /></td>
                  </tr>
                ))}
              {!loading && data && !data.items.length && (
                <tr>
                  <td colSpan={9} className="px-4 py-12 text-center">
                    <div className="text-muted-foreground mx-auto flex max-w-sm flex-col items-center gap-2">
                      <MessageSquareOff size={28} className="opacity-60" />
                      <p className="text-foreground text-[14px] font-medium">Không có hội thoại nào khớp bộ lọc</p>
                      <p className="text-[12px]">Thử mở rộng khoảng ngày hoặc bỏ bớt các chip lọc trạng thái ở trên.</p>
                    </div>
                  </td>
                </tr>
              )}
              {data?.items.map((c) => (
                <tr key={c.id} className={`hover:bg-muted/50 transition-colors ${loading ? 'opacity-60' : ''}`}>
                  <td className="text-muted-foreground px-4 py-3 whitespace-nowrap tabular-nums">{fmtDateTime(c.updated_at)}</td>
                  <td className="max-w-[260px] px-4 py-3">
                    <Link
                      href={`/admin/conversations/${c.id}`}
                      className="text-foreground hover:text-primary block truncate font-semibold transition-colors"
                    >
                      {c.title || 'Không tiêu đề'}
                    </Link>
                  </td>
                  <td className="text-muted-foreground max-w-[200px] truncate px-4 py-3">{c.user_email || 'Ẩn danh'}</td>
                  <td className="text-foreground px-4 py-3 text-right font-mono text-[12.5px] font-medium tabular-nums">
                    {c.turns || <span className="text-muted-foreground/50">{c.messages ? '—' : 0}</span>}
                  </td>
                  <td className="text-foreground/90 px-4 py-3">
                    {c.main_intent ? INTENT_LABELS[c.main_intent] || c.main_intent : <span className="text-muted-foreground/50">—</span>}
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex gap-1">
                      {c.airlines.map((a) => (
                        <span
                          key={a}
                          className="text-primary-foreground rounded-md px-1.5 py-0.5 text-[10.5px] font-semibold tracking-wide"
                          style={{ background: AIRLINE_COLORS[a] || 'var(--muted-foreground)' }}
                        >
                          {a}
                        </span>
                      ))}
                    </div>
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex flex-wrap gap-1.5 text-[11px] font-medium">
                      {c.has_error && (
                        <span className="bg-destructive/10 text-destructive border-destructive/30 rounded-full border px-2 py-0.5">
                          Lỗi
                        </span>
                      )}
                      {c.has_not_found && (
                        <span className="border-border bg-secondary text-secondary-foreground rounded-full border px-2 py-0.5">
                          Không tìm thấy
                        </span>
                      )}
                      {c.downs > 0 && (
                        <span className="border-border bg-muted text-foreground rounded-full border px-2 py-0.5 tabular-nums">
                          👎 {c.downs}
                        </span>
                      )}
                    </div>
                  </td>
                  <td
                    className={`px-4 py-3 text-right font-mono text-[12.5px] tabular-nums ${
                      (c.max_latency_ms || 0) > 8000 ? 'text-destructive font-semibold' : 'text-muted-foreground'
                    }`}
                  >
                    {fmtMs(c.max_latency_ms)}
                  </td>
                  <td className="text-muted-foreground px-4 py-3 text-right font-mono text-[12.5px] tabular-nums">
                    {c.turns ? fmtUsd(c.cost_usd) : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="border-border/60 text-muted-foreground flex flex-wrap items-center justify-between gap-2 border-t px-4 py-3 text-[12px] tabular-nums">
          <span>{data ? `Tổng cộng ${data.total} hội thoại` : ''}</span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => set({ page: String(page - 1) })}
              className="border-border bg-card text-foreground hover:bg-muted rounded-lg border px-2.5 py-1 font-medium transition-colors disabled:opacity-40"
            >
              Trước
            </button>
            <span>
              Trang <b className="text-foreground">{page}</b>/{pages}
            </span>
            <button
              type="button"
              disabled={page >= pages}
              onClick={() => set({ page: String(page + 1) })}
              className="border-border bg-card text-foreground hover:bg-muted rounded-lg border px-2.5 py-1 font-medium transition-colors disabled:opacity-40"
            >
              Sau
            </button>
          </div>
        </div>
      </div>
      <p className="text-muted-foreground text-[12px]">
        Hội thoại có từ trước khi bật trang admin vẫn xem được nội dung, nhưng không có trace (cột Lượt hiện “—”).
      </p>
    </div>
  );
}

/** Bọc trang trong Suspense vì đọc tham số URL. */
export default function ConversationsPage() {
  return (
    <Suspense>
      <ConversationList />
    </Suspense>
  );
}
