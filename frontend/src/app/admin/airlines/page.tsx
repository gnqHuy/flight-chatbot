'use client';
/** Trang admin Hãng bay: danh sách, thêm / sửa / xoá hãng và thông tin dùng cho chatbot. */

import { useEffect, useState } from 'react';
import { Pencil, Plus, Trash2, X } from 'lucide-react';
import { adminAPI, errorText } from '@/services/adminAPI';
import type { Airline } from '@/types/Admin';
import { AIRLINE_COLORS } from '@/components/admin/format';
import { notify } from '@/lib/notify';

type Form = Omit<Airline, 'id' | 'pros' | 'cons'> & { pros: string; cons: string };
const EMPTY: Form = { code: '', name: '', website_url: '', hotline: '', logo_url: '', description: '', baggage_basic_info: '', pros: '', cons: '' };

/** Đổi dữ liệu hãng thành giá trị form (mảng ưu / nhược điểm → mỗi dòng một ý). */
const toForm = (a: Airline): Form => ({
  ...EMPTY, ...a, hotline: a.hotline || '', logo_url: a.logo_url || '', description: a.description || '',
  baggage_basic_info: a.baggage_basic_info || '', pros: (a.pros || []).join('\n'), cons: (a.cons || []).join('\n'),
});
/** Tách chuỗi nhiều dòng thành danh sách dòng không rỗng. */
const lines = (s: string) => s.split('\n').map((x) => x.trim()).filter(Boolean);

/** Ô form có nhãn và gợi ý. */
const Field = ({ label, children, hint }: { label: string; children: React.ReactNode; hint?: string }) => (
  <label className="block space-y-1">
    <span className="text-muted-foreground text-[12px] font-medium">{label}</span>
    {children}
    {hint && <span className="text-muted-foreground/80 block text-[11px]">{hint}</span>}
  </label>
);
const input =
  'border-border bg-card text-foreground focus:border-primary focus:ring-ring/20 w-full rounded-xl border px-3 py-2 text-[13px] shadow-2xs outline-none focus:ring-2';

/** Dữ liệu ưu/nhược điểm hãng — chatbot dùng khi khách so sánh các hãng. */
export default function AirlinesPage() {
  const [items, setItems] = useState<Airline[]>([]);
  const [loading, setLoading] = useState(true);
  const [editing, setEditing] = useState<{ id: number | null; form: Form } | null>(null);
  const [msg, setMsg] = useState('');
  const [saving, setSaving] = useState(false);

  const load = () => {
    setLoading(true);
    adminAPI
      .airlines()
      .then(setItems)
      .catch((e) => setMsg(errorText(e)))
      .finally(() => setLoading(false));
  };
  useEffect(() => {
    load();
  }, []);

  const save = async () => {
    if (!editing) return;
    const f = editing.form;
    const body = {
      code: f.code,
      name: f.name,
      website_url: f.website_url,
      hotline: f.hotline || null,
      logo_url: f.logo_url || null,
      description: f.description || null,
      baggage_basic_info: f.baggage_basic_info || null,
      pros: lines(f.pros),
      cons: lines(f.cons),
    };
    setSaving(true);
    try {
      if (editing.id == null) {
        await adminAPI.createAirline(body);
        notify.success(`Đã thêm hãng bay ${f.name} (${f.code})`);
      } else {
        await adminAPI.updateAirline(editing.id, body);
        notify.success(`Đã cập nhật hãng bay ${f.name} (${f.code})`);
      }
      setEditing(null);
      setMsg('');
      load();
    } catch (e) {
      const err = errorText(e);
      setMsg(err);
      notify.error('Không thể lưu hãng bay', { description: err });
    } finally {
      setSaving(false);
    }
  };

  const remove = async (a: Airline) => {
    if (!window.confirm(`Xoá hãng ${a.name} (${a.code})?`)) return;
    try {
      await adminAPI.deleteAirline(a.id);
      notify.success(`Đã xoá hãng bay ${a.name} (${a.code})`);
      load();
    } catch (e) {
      const err = errorText(e);
      setMsg(err);
      notify.error('Không thể xoá hãng bay', { description: err });
    }
  };

  const setF = (k: keyof Form, v: string) => editing && setEditing({ ...editing, form: { ...editing.form, [k]: v } });

  return (
    <div className="mx-auto max-w-[1200px] space-y-5 p-4 sm:p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-foreground text-xl font-semibold tracking-tight">Hãng bay</h1>
          <p className="text-muted-foreground mt-0.5 text-[13px]">
            Ưu/nhược điểm và thông tin chung — chatbot dùng khi khách so sánh các hãng
          </p>
        </div>
        <button
          onClick={() => setEditing({ id: null, form: EMPTY })}
          className="bg-primary text-primary-foreground hover:bg-accent focus-visible:ring-ring flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-[13px] font-semibold shadow-2xs transition-colors focus-visible:ring-2 focus-visible:outline-none"
        >
          <Plus size={15} /> Thêm hãng
        </button>
      </header>

      {msg && (
        <div className="border-destructive/30 bg-destructive/10 text-destructive rounded-xl border px-4 py-2.5 text-[13px]">
          {msg}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        {loading &&
          !items.length &&
          Array.from({ length: 3 }).map((_, idx) => (
            <div key={idx} className="border-border bg-card h-56 animate-pulse rounded-2xl border p-4 shadow-sm" />
          ))}
        {items.map((a) => (
          <article key={a.id} className="border-border bg-card text-card-foreground flex flex-col rounded-2xl border p-4 shadow-sm">
            <div className="flex items-start justify-between gap-2">
              <div className="flex items-center gap-2.5">
                <span
                  className="text-primary-foreground rounded-lg px-2 py-1 text-[12px] font-bold tracking-wide"
                  style={{ background: AIRLINE_COLORS[a.code] || 'var(--muted-foreground)' }}
                >
                  {a.code}
                </span>
                <div>
                  <h2 className="text-foreground text-[15px] font-semibold">{a.name}</h2>
                  <a
                    href={a.website_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-muted-foreground hover:text-primary text-[12px] transition-colors"
                  >
                    {a.website_url}
                  </a>
                </div>
              </div>
              <div className="flex gap-1">
                <button
                  onClick={() => setEditing({ id: a.id, form: toForm(a) })}
                  className="text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:ring-ring rounded-lg p-1.5 transition-colors focus-visible:ring-2 focus-visible:outline-none"
                  title="Sửa"
                >
                  <Pencil size={15} />
                </button>
                <button
                  onClick={() => remove(a)}
                  className="text-muted-foreground hover:bg-destructive/10 hover:text-destructive focus-visible:ring-ring rounded-lg p-1.5 transition-colors focus-visible:ring-2 focus-visible:outline-none"
                  title="Xoá"
                >
                  <Trash2 size={15} />
                </button>
              </div>
            </div>
            {a.description && <p className="text-foreground/90 mt-3 text-[13px]">{a.description}</p>}
            <div className="mt-3 grid grid-cols-2 gap-3 text-[12px]">
              <div>
                <p className="text-primary mb-1 font-semibold">Ưu điểm</p>
                <ul className="text-foreground/85 list-disc space-y-0.5 pl-4">
                  {(a.pros || []).map((p) => (
                    <li key={p}>{p}</li>
                  ))}
                </ul>
              </div>
              <div>
                <p className="text-destructive mb-1 font-semibold">Nhược điểm</p>
                <ul className="text-foreground/85 list-disc space-y-0.5 pl-4">
                  {(a.cons || []).map((c) => (
                    <li key={c}>{c}</li>
                  ))}
                </ul>
              </div>
            </div>
            {a.baggage_basic_info && (
              <p className="bg-muted text-foreground mt-3 rounded-xl px-3 py-2 text-[12px]">
                <b>Hành lý:</b> {a.baggage_basic_info}
              </p>
            )}
            {a.hotline && <p className="text-muted-foreground mt-2 text-[12px] tabular-nums">Hotline: {a.hotline}</p>}
          </article>
        ))}
        {!loading && !items.length && (
          <p className="border-border bg-card text-muted-foreground col-span-full rounded-2xl border border-dashed p-10 text-center text-[13px]">
            Chưa có hãng nào.
          </p>
        )}
      </div>

      {editing && (
        <div
          className="bg-foreground/30 fixed inset-0 z-50 flex items-center justify-center p-4 backdrop-blur-[1px]"
          onClick={() => setEditing(null)}
        >
          <div
            className="border-border bg-card text-card-foreground max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl border p-6 shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mb-4 flex items-center justify-between">
              <h2 className="text-foreground text-[16px] font-semibold">
                {editing.id == null ? 'Thêm hãng bay' : `Sửa ${editing.form.name}`}
              </h2>
              <button
                onClick={() => setEditing(null)}
                className="text-muted-foreground hover:bg-muted hover:text-foreground rounded-lg p-1 transition-colors"
              >
                <X size={18} />
              </button>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Field label="Mã hãng *">
                <input
                  className={input}
                  value={editing.form.code}
                  onChange={(e) => setF('code', e.target.value.toUpperCase())}
                  placeholder="VN"
                />
              </Field>
              <Field label="Tên hãng *">
                <input className={input} value={editing.form.name} onChange={(e) => setF('name', e.target.value)} />
              </Field>
              <Field label="Website *">
                <input className={input} value={editing.form.website_url} onChange={(e) => setF('website_url', e.target.value)} />
              </Field>
              <Field label="Hotline">
                <input className={input} value={editing.form.hotline || ''} onChange={(e) => setF('hotline', e.target.value)} />
              </Field>
              <div className="sm:col-span-2">
                <Field label="Mô tả">
                  <textarea
                    rows={2}
                    className={input}
                    value={editing.form.description || ''}
                    onChange={(e) => setF('description', e.target.value)}
                  />
                </Field>
              </div>
              <Field label="Ưu điểm" hint="Mỗi dòng một ý">
                <textarea rows={5} className={input} value={editing.form.pros} onChange={(e) => setF('pros', e.target.value)} />
              </Field>
              <Field label="Nhược điểm" hint="Mỗi dòng một ý">
                <textarea rows={5} className={input} value={editing.form.cons} onChange={(e) => setF('cons', e.target.value)} />
              </Field>
              <div className="sm:col-span-2">
                <Field label="Hành lý cơ bản">
                  <textarea
                    rows={2}
                    className={input}
                    value={editing.form.baggage_basic_info || ''}
                    onChange={(e) => setF('baggage_basic_info', e.target.value)}
                  />
                </Field>
              </div>
            </div>
            <div className="mt-5 flex justify-end gap-2">
              <button
                onClick={() => setEditing(null)}
                className="border-border bg-card text-foreground hover:bg-muted focus-visible:ring-ring rounded-xl border px-4 py-2 text-[13px] font-medium transition-colors focus-visible:ring-2 focus-visible:outline-none"
              >
                Huỷ
              </button>
              <button
                onClick={save}
                disabled={saving || !editing.form.code || !editing.form.name || !editing.form.website_url}
                className="bg-primary text-primary-foreground hover:bg-accent focus-visible:ring-ring rounded-xl px-4 py-2 text-[13px] font-semibold transition-colors focus-visible:ring-2 focus-visible:outline-none disabled:opacity-50"
              >
                {saving ? 'Đang lưu…' : 'Lưu'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
