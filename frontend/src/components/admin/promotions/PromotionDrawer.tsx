'use client';
/** Ngăn sửa tay một khuyến mãi, xem trước thẻ khuyến mãi. */

import { useState } from 'react';
import Link from 'next/link';
import { Plus, Trash2 } from 'lucide-react';
import PromoCard from '@/components/PromoCard';
import { adminAPI, errorText } from '@/services/adminAPI';
import type { Promotion, PromotionPatch, PromoRoute } from '@/types/Admin';
import Modal, { AdminButton } from '../Modal';
import Notice from '../Notice';
import { Tag } from '../StatusBadge';
import { workerLaunchText } from '../format';
import CustomSelect from '@/components/ui/CustomSelect';
import { notify } from '@/lib/notify';

type Form = {
  promo_name: string;
  promo_code: string;
  discount_text: string;
  booking_start_date: string;
  booking_end_date: string;
  travel_start_date: string;
  travel_end_date: string;
  scope: Promotion['scope'];
  routes: PromoRoute[];
  conditions: string;
};

const SCOPE_LABELS: Record<Promotion['scope'], string> = {
  domestic: 'Nội địa',
  international: 'Quốc tế',
  both: 'Nội địa + quốc tế',
  unknown: 'Không rõ',
};
// trường để trống = xoá giá trị (gửi null), trừ promo_name (bắt buộc) và conditions / scope (cột NOT NULL)
const NULLABLE_TEXT: (keyof Form)[] = ['promo_code', 'discount_text'];
const DATE_FIELDS: (keyof Form)[] = ['booking_start_date', 'booking_end_date', 'travel_start_date', 'travel_end_date'];

/** Đổi khuyến mãi thành giá trị form. */
const formOf = (promo: Promotion): Form => ({
  promo_name: promo.promo_name,
  promo_code: promo.promo_code || '',
  discount_text: promo.discount_text || '',
  booking_start_date: promo.booking_start_date || '',
  booking_end_date: promo.booking_end_date || '',
  travel_start_date: promo.travel_start_date || '',
  travel_end_date: promo.travel_end_date || '',
  scope: promo.scope,
  routes: promo.routes.map((route) => ({ from: route.from || '', to: route.to || '' })),
  conditions: promo.conditions,
});

/** Chỉ các trường đã đổi so với bản gốc → PATCH (backend ghi chúng vào manual_overrides). */
function changedFields(original: Form, form: Form): PromotionPatch {
  const patch: Record<string, unknown> = {};
  for (const key of Object.keys(form) as (keyof Form)[]) {
    if (JSON.stringify(original[key]) === JSON.stringify(form[key])) continue;
    const value = form[key];
    if (key === 'routes') {
      patch.routes = form.routes.filter((route) => route.from || route.to).map((route) => ({ from: route.from || null, to: route.to || null }));
    } else if ((NULLABLE_TEXT.includes(key) || DATE_FIELDS.includes(key)) && value === '') {
      patch[key] = null;
    } else {
      patch[key] = typeof value === 'string' ? value.trim() : value;
    }
  }
  return patch as PromotionPatch;
}

type Props = {
  promo: Promotion;
  onClose: () => void;
  /** đã lưu: thông báo cho trang + tải lại */
  onSaved: (message: React.ReactNode) => void;
};

/** Ngăn kéo sửa khuyến mãi: form bên trái, xem trước PromoCard bên phải. */
export default function PromotionDrawer({ promo, onClose, onSaved }: Props) {
  const original = formOf(promo);
  const [form, setForm] = useState<Form>(original);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const patch = changedFields(original, form);
  const changed = Object.keys(patch);
  const overridden = new Set(Object.keys(promo.manual_overrides || {}));
  const set = <K extends keyof Form>(key: K, value: Form[K]) => setForm({ ...form, [key]: value });

  const save = async () => {
    if (!window.confirm(`Lưu ${changed.length} trường đã sửa? Các trường này sẽ KHÔNG bị ghi đè khi chạy lại khuyến mãi / chunk.`)) return;
    setSaving(true);
    try {
      const result = await adminAPI.patchPromotion(promo.id, patch);
      const rerun = result.rerun.queued ? (
        <>
          {' '}Đã xếp chunk + index:{' '}
          <Link href={`/admin/pipeline/runs/${result.rerun.run_id}`} className="font-mono underline">
            {result.rerun.run_id?.slice(0, 8)}
          </Link>
          . {workerLaunchText(result.rerun.worker)}
        </>
      ) : (
        <> Chưa xếp chunk + index được ({result.rerun.reason}).</>
      );
      onSaved(
        <>
          Đã lưu “{result.promo_name}”.{result.qdrant_synced === false && ' Chưa cập nhật được hạn trên Qdrant.'}
          {rerun}
        </>,
      );
      notify.success(`Đã lưu khuyến mãi “${result.promo_name}”`);
      onClose();
    } catch (e) {
      const err = errorText(e);
      setError(err);
      notify.error('Không thể lưu khuyến mãi', { description: err });
    } finally {
      setSaving(false);
    }
  };

  const label = (key: keyof Form, text: string) => (
    <span className="text-muted-foreground flex items-center gap-1.5 text-[12px] font-medium">
      {text}
      {overridden.has(key) && <Tag tone="violet">sửa tay</Tag>}
      {changed.includes(key) && <Tag tone="amber">đã đổi</Tag>}
    </span>
  );
  const input =
    'border-border bg-card text-foreground focus:border-primary focus:ring-ring/20 mt-1 w-full rounded-xl border px-3 py-1.5 text-[13px] shadow-2xs outline-none focus:ring-2';

  return (
    <Modal
      open
      variant="right"
      title={`Sửa khuyến mãi #${promo.id}`}
      onClose={onClose}
      footer={
        <>
          <AdminButton onClick={() => setForm(original)} disabled={!changed.length} className="mr-auto">
            Hoàn tác
          </AdminButton>
          <AdminButton onClick={onClose}>Huỷ</AdminButton>
          <AdminButton variant="primary" disabled={!changed.length || !form.promo_name.trim() || saving} onClick={save}>
            {saving ? 'Đang lưu…' : `Lưu${changed.length ? ` (${changed.length})` : ''}`}
          </AdminButton>
        </>
      }
    >
      <div className="grid gap-6 lg:grid-cols-[1fr_380px]">
        <div className="space-y-3">
          <Notice text={error} />
          <label className="block">
            {label('promo_name', 'Tên chương trình')}
            <input value={form.promo_name} onChange={(e) => set('promo_name', e.target.value)} className={input} />
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              {label('promo_code', 'Mã (để trống = tự áp dụng)')}
              <input value={form.promo_code} onChange={(e) => set('promo_code', e.target.value.toUpperCase())} maxLength={50} className={`${input} font-mono`} />
            </label>
            <label className="block">
              {label('discount_text', 'Mức giảm')}
              <input value={form.discount_text} onChange={(e) => set('discount_text', e.target.value)} placeholder="vd Giảm 30%" className={input} />
            </label>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <DateField label={label('booking_start_date', 'Mở bán từ')} value={form.booking_start_date} onChange={(v) => set('booking_start_date', v)} className={input} />
            <DateField label={label('booking_end_date', 'Hạn đặt vé')} value={form.booking_end_date} onChange={(v) => set('booking_end_date', v)} className={input} />
            <DateField label={label('travel_start_date', 'Bay từ')} value={form.travel_start_date} onChange={(v) => set('travel_start_date', v)} className={input} />
            <DateField label={label('travel_end_date', 'Bay đến')} value={form.travel_end_date} onChange={(v) => set('travel_end_date', v)} className={input} />
          </div>
          <div className="block space-y-1">
            {label('scope', 'Phạm vi')}
            <CustomSelect<Promotion['scope']>
              value={form.scope}
              onChange={(val) => set('scope', val)}
              options={Object.entries(SCOPE_LABELS).map(([value, text]) => ({
                value: value as Promotion['scope'],
                label: text,
              }))}
              ariaLabel="Phạm vi khuyến mãi"
              rounded="xl"
              className="w-full"
            />
          </div>
          <div>
            {label('routes', 'Chặng áp dụng (mã sân bay 3 chữ)')}
            <div className="mt-1 space-y-1.5">
              {form.routes.map((route, index) => (
                <div key={index} className="flex items-center gap-2">
                  <input
                    value={route.from || ''}
                    onChange={(e) => set('routes', form.routes.map((r, i) => (i === index ? { ...r, from: e.target.value.toUpperCase().slice(0, 3) } : r)))}
                    placeholder="HAN"
                    className="border-border bg-card text-foreground focus:border-primary focus:ring-ring/20 w-20 rounded-xl border px-2.5 py-1 font-mono text-[13px] outline-none focus:ring-2"
                  />
                  <span className="text-muted-foreground">→</span>
                  <input
                    value={route.to || ''}
                    onChange={(e) => set('routes', form.routes.map((r, i) => (i === index ? { ...r, to: e.target.value.toUpperCase().slice(0, 3) } : r)))}
                    placeholder="SGN"
                    className="border-border bg-card text-foreground focus:border-primary focus:ring-ring/20 w-20 rounded-xl border px-2.5 py-1 font-mono text-[13px] outline-none focus:ring-2"
                  />
                  <button
                    onClick={() => set('routes', form.routes.filter((_, i) => i !== index))}
                    className="text-muted-foreground hover:text-destructive transition-colors"
                    aria-label="Xoá chặng"
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              ))}
              <button
                onClick={() => set('routes', [...form.routes, { from: '', to: '' }])}
                className="text-primary inline-flex items-center gap-1 text-[12px] font-medium hover:underline"
              >
                <Plus size={13} /> Thêm chặng
              </button>
            </div>
          </div>
          <label className="block">
            {label('conditions', 'Điều kiện')}
            <textarea value={form.conditions} onChange={(e) => set('conditions', e.target.value)} rows={5} className={input} />
          </label>
          <p className="text-muted-foreground text-[12px]">
            Trang gốc:{' '}
            <a href={promo.url} target="_blank" rel="noreferrer" className="text-primary break-all hover:underline">
              {promo.url}
            </a>{' '}
            · <Link href={`/admin/kb/urls/${promo.url_id}`} className="text-primary hover:underline">xem trace URL</Link>
          </p>
        </div>

        <div className="space-y-2">
          <p className="text-muted-foreground text-[12px] font-medium">Xem trước</p>
          <PromoCard
            promo={{
              airline: promo.airline,
              name: form.promo_name,
              code: form.promo_code,
              discount: form.discount_text,
              bookingStart: form.booking_start_date,
              bookingEnd: form.booking_end_date,
              travelStart: form.travel_start_date,
              travelEnd: form.travel_end_date,
              routes: form.routes.filter((route) => route.from || route.to),
              conditions: form.conditions,
              url: promo.url,
            }}
          />
        </div>
      </div>
    </Modal>
  );
}

/** Ô chọn ngày có nhãn. */
function DateField({ label, value, onChange, className }: { label: React.ReactNode; value: string; onChange: (value: string) => void; className: string }) {
  return (
    <label className="block">
      {label}
      <input type="date" value={value} onChange={(e) => onChange(e.target.value)} className={className} />
    </label>
  );
}
