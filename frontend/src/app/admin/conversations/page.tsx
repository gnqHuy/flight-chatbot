'use client';

import { Suspense, useEffect, useState } from 'react';
import Link from 'next/link';
import { AlertTriangle, Search, ThumbsDown, Timer } from 'lucide-react';
import { adminAPI } from '@/services/adminAPI';
import type { AdminConversationRow, Page } from '@/types/Admin';
import FilterBar from '@/components/admin/FilterBar';
import { useAdminFilters } from '@/components/admin/useAdminFilters';
import { AIRLINE_COLORS, INTENT_LABELS, fmtDateTime, fmtMs, fmtUsd } from '@/components/admin/format';

const SIZE = 30;

function ConversationList() {
  const { params, set } = useAdminFilters();
  const [data, setData] = useState<Page<AdminConversationRow>>();
  const [q, setQ] = useState(params.get('q') || '');
  const [loading, setLoading] = useState(true);
  const page = Number(params.get('page') || 1);

  useEffect(() => {
    setLoading(true);
    adminAPI
      .conversations({
        from: params.get('from'), to: params.get('to'), airline: params.get('airline'), q: params.get('q'),
        outcome: params.get('outcome'), feedback: params.get('feedback'), intent: params.get('intent'),
        min_latency_ms: params.get('min_latency_ms'), page, size: SIZE,
      })
      .then(setData)
      .finally(() => setLoading(false));
  }, [params, page]);

  const chip = (key: string, value: string, label: string, icon?: React.ReactNode) => {
    const on = params.get(key) === value;
    return (
      <button
        onClick={() => set({ [key]: on ? undefined : value, page: undefined })}
        className={`flex items-center gap-1.5 rounded-full border px-3 py-1 text-[12px] font-medium transition-colors ${
          on ? 'border-primary bg-primary/10 text-primary' : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'
        }`}
      >
        {icon}
        {label}
      </button>
    );
  };

  const pages = data ? Math.max(1, Math.ceil(data.total / SIZE)) : 1;

  return (
    <div className="mx-auto max-w-[1400px] space-y-4 p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Hội thoại & Trace</h1>
          <p className="text-[13px] text-slate-500">Bấm một hội thoại để xem từng lượt và trace của nó</p>
        </div>
        <FilterBar />
      </header>

      <div className="flex flex-wrap items-center gap-2">
        <form
          onSubmit={(e) => { e.preventDefault(); set({ q: q.trim() || undefined, page: undefined }); }}
          className="flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 py-1.5 shadow-sm"
        >
          <Search size={15} className="text-slate-400" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Tìm theo nội dung, tiêu đề, email…"
                 className="w-72 text-[13px] outline-none" />
        </form>
        {chip('outcome', 'error', 'Có lỗi', <AlertTriangle size={13} />)}
        {chip('outcome', 'not_found', 'Không tìm thấy')}
        {chip('feedback', 'down', 'Bị 👎', <ThumbsDown size={13} />)}
        {chip('min_latency_ms', '8000', 'Chậm > 8 giây', <Timer size={13} />)}
        <select
          value={params.get('intent') || ''}
          onChange={(e) => set({ intent: e.target.value || undefined, page: undefined })}
          className="rounded-full border border-slate-200 bg-white px-3 py-1 text-[12px] text-slate-600"
        >
          <option value="">Mọi ý định</option>
          {Object.entries(INTENT_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </div>

      <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
        <table className="w-full text-left text-[13px]">
          <thead className="bg-slate-50 text-[12px] text-slate-500">
            <tr>
              <th className="px-4 py-2.5 font-medium">Cập nhật</th>
              <th className="px-4 py-2.5 font-medium">Hội thoại</th>
              <th className="px-4 py-2.5 font-medium">Người dùng</th>
              <th className="px-4 py-2.5 text-right font-medium">Lượt</th>
              <th className="px-4 py-2.5 font-medium">Ý định chính</th>
              <th className="px-4 py-2.5 font-medium">Hãng</th>
              <th className="px-4 py-2.5 font-medium">Cờ</th>
              <th className="px-4 py-2.5 text-right font-medium">Chậm nhất</th>
              <th className="px-4 py-2.5 text-right font-medium">Chi phí</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {loading && !data && (
              <tr><td colSpan={9} className="px-4 py-10 text-center text-slate-400">Đang tải…</td></tr>
            )}
            {data && !data.items.length && (
              <tr><td colSpan={9} className="px-4 py-10 text-center text-slate-400">Không có hội thoại nào khớp bộ lọc</td></tr>
            )}
            {data?.items.map((c) => (
              <tr key={c.id} className={`hover:bg-slate-50 ${loading ? 'opacity-60' : ''}`}>
                <td className="px-4 py-2.5 whitespace-nowrap text-slate-500">{fmtDateTime(c.updated_at)}</td>
                <td className="max-w-[260px] px-4 py-2.5">
                  <Link href={`/admin/conversations/${c.id}`} className="block truncate font-medium text-slate-800 hover:text-primary">
                    {c.title || 'Không tiêu đề'}
                  </Link>
                </td>
                <td className="max-w-[200px] truncate px-4 py-2.5 text-slate-600">{c.user_email || 'Ẩn danh'}</td>
                <td className="px-4 py-2.5 text-right tabular-nums">{c.turns || <span className="text-slate-300">{c.messages ? '—' : 0}</span>}</td>
                <td className="px-4 py-2.5 text-slate-600">{c.main_intent ? INTENT_LABELS[c.main_intent] || c.main_intent : '—'}</td>
                <td className="px-4 py-2.5">
                  <div className="flex gap-1">
                    {c.airlines.map((a) => (
                      <span key={a} className="rounded px-1.5 py-0.5 text-[11px] font-semibold text-white" style={{ background: AIRLINE_COLORS[a] || '#64748b' }}>
                        {a}
                      </span>
                    ))}
                  </div>
                </td>
                <td className="px-4 py-2.5">
                  <div className="flex gap-1.5 text-[11px] font-medium">
                    {c.has_error && <span className="rounded-full bg-red-50 px-2 py-0.5 text-red-700">Lỗi</span>}
                    {c.has_not_found && <span className="rounded-full bg-amber-50 px-2 py-0.5 text-amber-700">Không tìm thấy</span>}
                    {c.downs > 0 && <span className="rounded-full bg-slate-100 px-2 py-0.5 text-slate-700">👎 {c.downs}</span>}
                  </div>
                </td>
                <td className={`px-4 py-2.5 text-right tabular-nums ${(c.max_latency_ms || 0) > 8000 ? 'text-red-600' : 'text-slate-600'}`}>
                  {fmtMs(c.max_latency_ms)}
                </td>
                <td className="px-4 py-2.5 text-right text-slate-600 tabular-nums">{c.turns ? fmtUsd(c.cost_usd) : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="flex items-center justify-between border-t border-slate-100 px-4 py-2.5 text-[12px] text-slate-500">
          <span>{data ? `${data.total} hội thoại` : ''}</span>
          <div className="flex items-center gap-2">
            <button disabled={page <= 1} onClick={() => set({ page: String(page - 1) })}
                    className="rounded-lg border border-slate-200 px-2.5 py-1 disabled:opacity-40">Trước</button>
            <span>Trang {page}/{pages}</span>
            <button disabled={page >= pages} onClick={() => set({ page: String(page + 1) })}
                    className="rounded-lg border border-slate-200 px-2.5 py-1 disabled:opacity-40">Sau</button>
          </div>
        </div>
      </div>
      <p className="text-[12px] text-slate-400">
        Hội thoại có từ trước khi bật trang admin vẫn xem được nội dung, nhưng không có trace (cột Lượt hiện “—”).
      </p>
    </div>
  );
}

export default function ConversationsPage() {
  return (
    <Suspense>
      <ConversationList />
    </Suspense>
  );
}
