'use client';
/** Trang admin Khuyến mãi: danh sách theo tình trạng hiệu lực, sửa tay và ẩn / hiện. */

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
import CustomSelect from '@/components/ui/CustomSelect';
import { notify } from '@/lib/notify';

const STATES: PromoState[] = ['active', 'upcoming', 'expired', 'no_date'];
const COLUMNS = 8;

/** Bảng khuyến mãi có lọc, mở ngăn sửa và nút ẩn / hiện. */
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
      notify.success(`Đã ${hide ? 'ẩn' : 'hiện'} khuyến mãi “${promo.promo_name}”`);
      promotions.reload();
    } catch (e) {
      const err = errorText(e);
      setMessage({ tone: 'error', text: err });
      notify.error('Không thể cập nhật trạng thái khuyến mãi', { description: err });
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="mx-auto max-w-[1200px] space-y-5 p-4 sm:p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-foreground text-xl font-semibold tracking-tight">Khuyến mãi</h1>
          <p className="text-muted-foreground mt-0.5 text-[13px]">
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
          className="border-border bg-card focus-within:border-primary flex items-center gap-2 rounded-xl border px-3 py-1.5 shadow-sm transition-colors"
        >
          <Search size={15} className="text-muted-foreground" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Tìm tên, mã, URL…"
            className="text-foreground placeholder:text-muted-foreground w-64 bg-transparent text-[13px] outline-none"
          />
        </form>
        <CustomSelect
          value={airline}
          onChange={setAirline}
          options={[
            { value: '', label: 'Mọi hãng' },
            ...PIPELINE_AIRLINES.map((code) => ({ value: code, label: code })),
          ]}
          ariaLabel="Lọc hãng khuyến mãi"
          rounded="xl"
          highlightActive
        />
      </div>

      <Notice text={message?.text} tone={message?.tone} onClose={() => setMessage(null)} />

      <div className="border-border bg-card overflow-x-auto rounded-2xl border shadow-sm">
        <table className="w-full text-left text-[13px]">
          <thead className="border-border bg-muted/60 text-muted-foreground border-b text-[11.5px] uppercase tracking-wider">
            <tr>
              <th className="px-4 py-2.5 font-semibold">Hãng</th>
              <th className="px-4 py-2.5 font-semibold">Tên</th>
              <th className="px-4 py-2.5 font-semibold">Mã</th>
              <th className="px-4 py-2.5 font-semibold">Giảm giá</th>
              <th className="px-4 py-2.5 font-semibold">Hạn mua</th>
              <th className="px-4 py-2.5 font-semibold">Hạn bay</th>
              <th className="px-4 py-2.5 font-semibold">Nhãn</th>
              <th className="px-4 py-2.5" />
            </tr>
          </thead>
          <tbody className="divide-border/50 divide-y">
            <TableState
              colSpan={COLUMNS}
              loading={promotions.loading}
              error={promotions.error}
              rows={rows?.length}
              emptyText={`Không có khuyến mãi ${PROMO_STATE_LABELS[state].toLowerCase()}`}
            />
            {rows?.map((promo) => (
              <tr
                key={promo.id}
                className={`transition-colors ${promo.hidden ? 'bg-muted/40 text-muted-foreground' : 'hover:bg-muted/50'}`}
              >
                <td className="text-foreground px-4 py-2.5 font-medium">{promo.airline}</td>
                <td className="max-w-[320px] px-4 py-2.5">
                  <p className="text-foreground line-clamp-2 font-medium">{promo.promo_name}</p>
                </td>
                <td className="px-4 py-2.5 font-mono text-[12px]">
                  {promo.promo_code || <span className="text-muted-foreground">tự áp dụng</span>}
                </td>
                <td className="text-foreground/90 max-w-[160px] truncate px-4 py-2.5" title={promo.discount_text || ''}>
                  {promo.discount_text || '—'}
                </td>
                <td className="px-4 py-2.5 whitespace-nowrap tabular-nums">
                  {promo.booking_start_date && <span className="text-muted-foreground">{fmtDay(promo.booking_start_date)} – </span>}
                  {fmtDay(promo.booking_end_date)}
                </td>
                <td className="px-4 py-2.5 whitespace-nowrap tabular-nums">
                  {promo.travel_start_date || promo.travel_end_date
                    ? `${fmtDay(promo.travel_start_date)} – ${fmtDay(promo.travel_end_date)}`
                    : '—'}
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
