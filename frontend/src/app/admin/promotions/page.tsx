'use client';

import { useCallback, useState } from 'react';
import { Eye, EyeOff, PencilLine, Search } from 'lucide-react';
import { adminAPI, errorText } from '@/services/adminAPI';
import type { Promotion, PromoState } from '@/types/Admin';
import PromotionDrawer from '@/components/admin/promotions/PromotionDrawer';
import Notice from '@/components/admin/Notice';
import { Tag } from '@/components/admin/StatusBadge';
import TableState from '@/components/admin/TableState';
import Tabs from '@/components/admin/Tabs';
import { AdminButton } from '@/components/admin/Modal';
import { useAsync } from '@/components/admin/useAsync';
import { PIPELINE_AIRLINES, PROMO_STATE_LABELS, fmtDay } from '@/components/admin/format';

const STATES: PromoState[] = ['active', 'upcoming', 'expired', 'no_date'];
const COLUMNS = 8;

export default function PromotionsPage() {
  const [state, setState] = useState<PromoState>('active');
  const [airline, setAirline] = useState('');
  const [search, setSearch] = useState('');
  const [q, setQ] = useState('');
  const [editing, setEditing] = useState<Promotion | null>(null);
  const [message, setMessage] = useState<{ text: React.ReactNode; tone: 'error' | 'success' } | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);

  // tải 1 lần mọi trạng thái (vài chục – vài trăm dòng) → đếm được số của từng tab, chuyển tab không gọi lại API
  const load = useCallback(() => adminAPI.promotions({ airline: airline || undefined, q: q || undefined }), [airline, q]);
  const promotions = useAsync(load);
  const all = promotions.data?.items;
  const rows = all?.filter((promo) => promo.state === state);
  const countOf = (value: PromoState) => all?.filter((promo) => promo.state === value).length;

  const toggleHidden = async (promo: Promotion) => {
    const hide = !promo.hidden;
    if (!window.confirm(hide ? `Ẩn “${promo.promo_name}” với chatbot?` : `Hiện lại “${promo.promo_name}” cho chatbot?`)) return;
    setBusyId(promo.id);
    try {
      const result = await adminAPI.setPromotionHidden(promo.id, hide);
      setMessage({
        tone: 'success',
        text: `Đã ${hide ? 'ẩn' : 'hiện'} “${promo.promo_name}”.${result.qdrant_synced ? '' : ' (Chưa cập nhật được Qdrant — chạy lại từ chunk cho URL này.)'}`,
      });
      promotions.reload();
    } catch (e) {
      setMessage({ tone: 'error', text: errorText(e) });
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="mx-auto max-w-[1200px] space-y-4 p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Khuyến mãi</h1>
          <p className="text-[13px] text-slate-500">
            Trích từ trang khuyến mãi của hãng. Sửa tay được giữ khi đồng bộ lại; khuyến mãi ẩn không xuất hiện trong chatbot.
          </p>
        </div>
        <Tabs tabs={STATES.map((key) => ({ key, label: PROMO_STATE_LABELS[key], count: countOf(key) }))} value={state} onChange={setState} />
      </header>

      <div className="flex flex-wrap items-center gap-2">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setQ(search.trim());
          }}
          className="flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 py-1.5 shadow-sm"
        >
          <Search size={15} className="text-slate-400" />
          <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Tìm tên, mã, URL…" className="w-64 text-[13px] outline-none" />
        </form>
        <select value={airline} onChange={(e) => setAirline(e.target.value)} className="rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 text-[13px] shadow-sm">
          <option value="">Mọi hãng</option>
          {PIPELINE_AIRLINES.map((code) => (
            <option key={code}>{code}</option>
          ))}
        </select>
      </div>

      <Notice text={message?.text} tone={message?.tone} onClose={() => setMessage(null)} />

      <div className="overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm">
        <table className="w-full text-left text-[13px]">
          <thead className="bg-slate-50 text-[12px] text-slate-500">
            <tr>
              <th className="px-4 py-2.5 font-medium">Hãng</th>
              <th className="px-4 py-2.5 font-medium">Tên</th>
              <th className="px-4 py-2.5 font-medium">Mã</th>
              <th className="px-4 py-2.5 font-medium">Giảm giá</th>
              <th className="px-4 py-2.5 font-medium">Hạn mua</th>
              <th className="px-4 py-2.5 font-medium">Hạn bay</th>
              <th className="px-4 py-2.5 font-medium">Nhãn</th>
              <th className="px-4 py-2.5" />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            <TableState
              colSpan={COLUMNS}
              loading={promotions.loading}
              error={promotions.error}
              rows={rows?.length}
              emptyText={`Không có khuyến mãi ${PROMO_STATE_LABELS[state].toLowerCase()}`}
            />
            {rows?.map((promo) => (
              <tr key={promo.id} className={promo.hidden ? 'bg-slate-50 text-slate-400' : 'hover:bg-slate-50'}>
                <td className="px-4 py-2.5 font-medium">{promo.airline}</td>
                <td className="max-w-[320px] px-4 py-2.5">
                  <p className="line-clamp-2 font-medium text-slate-800">{promo.promo_name}</p>
                </td>
                <td className="px-4 py-2.5 font-mono text-[12px]">{promo.promo_code || <span className="text-slate-400">tự áp dụng</span>}</td>
                <td className="max-w-[160px] truncate px-4 py-2.5" title={promo.discount_text || ''}>
                  {promo.discount_text || '—'}
                </td>
                <td className="px-4 py-2.5 whitespace-nowrap">
                  {promo.booking_start_date && <span className="text-slate-400">{fmtDay(promo.booking_start_date)} – </span>}
                  {fmtDay(promo.booking_end_date)}
                </td>
                <td className="px-4 py-2.5 whitespace-nowrap">
                  {promo.travel_start_date || promo.travel_end_date ? `${fmtDay(promo.travel_start_date)} – ${fmtDay(promo.travel_end_date)}` : '—'}
                </td>
                <td className="px-4 py-2.5">
                  <div className="flex flex-wrap gap-1">
                    {Object.keys(promo.manual_overrides || {}).length > 0 && <Tag tone="violet">Đã sửa tay</Tag>}
                    {promo.hidden && <Tag tone="red">Đã ẩn</Tag>}
                  </div>
                </td>
                <td className="px-4 py-2.5">
                  <div className="flex justify-end gap-1.5">
                    <AdminButton onClick={() => setEditing(promo)} title="Sửa">
                      <PencilLine size={14} />
                    </AdminButton>
                    <AdminButton disabled={busyId === promo.id} onClick={() => toggleHidden(promo)} title={promo.hidden ? 'Hiện' : 'Ẩn'}>
                      {promo.hidden ? <Eye size={14} /> : <EyeOff size={14} />}
                    </AdminButton>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {editing && (
        <PromotionDrawer
          key={editing.id}
          promo={editing}
          onClose={() => setEditing(null)}
          onSaved={(text) => {
            setMessage({ text, tone: 'success' });
            promotions.reload();
          }}
        />
      )}
    </div>
  );
}
