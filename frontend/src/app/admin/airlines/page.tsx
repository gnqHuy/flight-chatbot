'use client';

import { useEffect, useState } from 'react';
import { Pencil, Plus, Trash2, X } from 'lucide-react';
import { adminAPI, errorText } from '@/services/adminAPI';
import type { Airline } from '@/types/Admin';
import { AIRLINE_COLORS } from '@/components/admin/format';

type Form = Omit<Airline, 'id' | 'pros' | 'cons'> & { pros: string; cons: string };
const EMPTY: Form = { code: '', name: '', website_url: '', hotline: '', logo_url: '', description: '', baggage_basic_info: '', pros: '', cons: '' };

const toForm = (a: Airline): Form => ({
  ...EMPTY, ...a, hotline: a.hotline || '', logo_url: a.logo_url || '', description: a.description || '',
  baggage_basic_info: a.baggage_basic_info || '', pros: (a.pros || []).join('\n'), cons: (a.cons || []).join('\n'),
});
const lines = (s: string) => s.split('\n').map((x) => x.trim()).filter(Boolean);

const Field = ({ label, children, hint }: { label: string; children: React.ReactNode; hint?: string }) => (
  <label className="block space-y-1">
    <span className="text-[12px] font-medium text-slate-600">{label}</span>
    {children}
    {hint && <span className="block text-[11px] text-slate-400">{hint}</span>}
  </label>
);
const input = 'w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-[13px] outline-none focus:border-primary';

/** Dữ liệu ưu/nhược điểm hãng — chatbot dùng khi khách so sánh các hãng. */
export default function AirlinesPage() {
  const [items, setItems] = useState<Airline[]>([]);
  const [editing, setEditing] = useState<{ id: number | null; form: Form } | null>(null);
  const [msg, setMsg] = useState('');
  const [saving, setSaving] = useState(false);

  const load = () => adminAPI.airlines().then(setItems).catch((e) => setMsg(errorText(e)));
  useEffect(() => { load(); }, []);

  const save = async () => {
    if (!editing) return;
    const f = editing.form;
    const body = {
      code: f.code, name: f.name, website_url: f.website_url, hotline: f.hotline || null, logo_url: f.logo_url || null,
      description: f.description || null, baggage_basic_info: f.baggage_basic_info || null, pros: lines(f.pros), cons: lines(f.cons),
    };
    setSaving(true);
    try {
      if (editing.id == null) await adminAPI.createAirline(body);
      else await adminAPI.updateAirline(editing.id, body);
      setEditing(null);
      setMsg('');
      load();
    } catch (e) {
      setMsg(errorText(e));
    } finally {
      setSaving(false);
    }
  };

  const remove = async (a: Airline) => {
    if (!window.confirm(`Xoá hãng ${a.name} (${a.code})?`)) return;
    try {
      await adminAPI.deleteAirline(a.id);
      load();
    } catch (e) {
      setMsg(errorText(e));
    }
  };

  const setF = (k: keyof Form, v: string) => editing && setEditing({ ...editing, form: { ...editing.form, [k]: v } });

  return (
    <div className="mx-auto max-w-[1200px] space-y-4 p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Hãng bay</h1>
          <p className="text-[13px] text-slate-500">Ưu/nhược điểm và thông tin chung — chatbot dùng khi khách so sánh các hãng</p>
        </div>
        <button onClick={() => setEditing({ id: null, form: EMPTY })}
                className="flex items-center gap-1.5 rounded-xl bg-primary px-3 py-2 text-[13px] font-semibold text-white">
          <Plus size={15} /> Thêm hãng
        </button>
      </header>

      {msg && <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-2 text-[13px] text-red-700">{msg}</div>}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        {items.map((a) => (
          <article key={a.id} className="flex flex-col rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="flex items-start justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="rounded-lg px-2 py-1 text-[12px] font-bold text-white" style={{ background: AIRLINE_COLORS[a.code] || '#64748b' }}>{a.code}</span>
                <div>
                  <h2 className="text-[15px] font-semibold text-slate-900">{a.name}</h2>
                  <a href={a.website_url} target="_blank" rel="noopener noreferrer" className="text-[12px] text-slate-500 hover:text-primary">{a.website_url}</a>
                </div>
              </div>
              <div className="flex gap-1">
                <button onClick={() => setEditing({ id: a.id, form: toForm(a) })} className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100" title="Sửa"><Pencil size={15} /></button>
                <button onClick={() => remove(a)} className="rounded-lg p-1.5 text-slate-500 hover:bg-red-50 hover:text-red-600" title="Xoá"><Trash2 size={15} /></button>
              </div>
            </div>
            {a.description && <p className="mt-3 text-[13px] text-slate-600">{a.description}</p>}
            <div className="mt-3 grid grid-cols-2 gap-3 text-[12px]">
              <div>
                <p className="mb-1 font-semibold text-emerald-700">Ưu điểm</p>
                <ul className="list-disc space-y-0.5 pl-4 text-slate-600">{(a.pros || []).map((p) => <li key={p}>{p}</li>)}</ul>
              </div>
              <div>
                <p className="mb-1 font-semibold text-red-700">Nhược điểm</p>
                <ul className="list-disc space-y-0.5 pl-4 text-slate-600">{(a.cons || []).map((c) => <li key={c}>{c}</li>)}</ul>
              </div>
            </div>
            {a.baggage_basic_info && <p className="mt-3 rounded-xl bg-slate-50 px-3 py-2 text-[12px] text-slate-600"><b>Hành lý:</b> {a.baggage_basic_info}</p>}
            {a.hotline && <p className="mt-2 text-[12px] text-slate-500">Hotline: {a.hotline}</p>}
          </article>
        ))}
        {!items.length && <p className="text-[13px] text-slate-400">Chưa có hãng nào.</p>}
      </div>

      {editing && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/30 p-4" onClick={() => setEditing(null)}>
          <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl bg-white p-6 shadow-xl" onClick={(e) => e.stopPropagation()}>
            <div className="mb-4 flex items-center justify-between">
              <h2 className="text-[16px] font-semibold">{editing.id == null ? 'Thêm hãng bay' : `Sửa ${editing.form.name}`}</h2>
              <button onClick={() => setEditing(null)} className="rounded-lg p-1 text-slate-400 hover:bg-slate-100"><X size={18} /></button>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Mã hãng *"><input className={input} value={editing.form.code} onChange={(e) => setF('code', e.target.value.toUpperCase())} placeholder="VN" /></Field>
              <Field label="Tên hãng *"><input className={input} value={editing.form.name} onChange={(e) => setF('name', e.target.value)} /></Field>
              <Field label="Website *"><input className={input} value={editing.form.website_url} onChange={(e) => setF('website_url', e.target.value)} /></Field>
              <Field label="Hotline"><input className={input} value={editing.form.hotline || ''} onChange={(e) => setF('hotline', e.target.value)} /></Field>
              <div className="col-span-2"><Field label="Mô tả"><textarea rows={2} className={input} value={editing.form.description || ''} onChange={(e) => setF('description', e.target.value)} /></Field></div>
              <Field label="Ưu điểm" hint="Mỗi dòng một ý"><textarea rows={5} className={input} value={editing.form.pros} onChange={(e) => setF('pros', e.target.value)} /></Field>
              <Field label="Nhược điểm" hint="Mỗi dòng một ý"><textarea rows={5} className={input} value={editing.form.cons} onChange={(e) => setF('cons', e.target.value)} /></Field>
              <div className="col-span-2"><Field label="Hành lý cơ bản"><textarea rows={2} className={input} value={editing.form.baggage_basic_info || ''} onChange={(e) => setF('baggage_basic_info', e.target.value)} /></Field></div>
            </div>
            <div className="mt-5 flex justify-end gap-2">
              <button onClick={() => setEditing(null)} className="rounded-xl border border-slate-200 px-4 py-2 text-[13px]">Huỷ</button>
              <button onClick={save} disabled={saving || !editing.form.code || !editing.form.name || !editing.form.website_url}
                      className="rounded-xl bg-primary px-4 py-2 text-[13px] font-semibold text-white disabled:opacity-50">
                {saving ? 'Đang lưu…' : 'Lưu'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
