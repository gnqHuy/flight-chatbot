'use client';

import { useState } from 'react';
import { adminAPI, errorText } from '@/services/adminAPI';
import Modal, { AdminButton } from '../Modal';
import Notice from '../Notice';
import { CATEGORY_LABELS, PIPELINE_AIRLINES } from '../format';

/** Dán nhiều URL (mỗi dòng 1 URL), chọn hãng + category → thêm vào crawler_urls (trùng thì bỏ qua). */
export default function AddUrlsModal({ open, onClose, onAdded }: { open: boolean; onClose: () => void; onAdded: (message: string) => void }) {
  const [text, setText] = useState('');
  const [airline, setAirline] = useState<string>(PIPELINE_AIRLINES[0]);
  const [category, setCategory] = useState('policy');
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const urls = text.split('\n').map((line) => line.trim()).filter(Boolean);
  const invalid = urls.filter((url) => !/^https?:\/\//i.test(url));

  const save = async () => {
    if (!window.confirm(`Thêm ${urls.length} URL cho ${airline} (${CATEGORY_LABELS[category]})?`)) return;
    setSaving(true);
    try {
      const result = await adminAPI.addKbUrls({ airline_code: airline, urls, category });
      setText('');
      setError('');
      onAdded(`Đã thêm ${result.added} URL, bỏ qua ${result.skipped} URL trùng. Chạy pipeline (fetch → index) để nạp nội dung.`);
      onClose();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      title="Thêm URL"
      onClose={onClose}
      width="w-[min(640px,100%)]"
      footer={
        <>
          <AdminButton onClick={onClose}>Huỷ</AdminButton>
          <AdminButton variant="primary" disabled={!urls.length || invalid.length > 0 || saving} onClick={save}>
            {saving ? 'Đang thêm…' : `Thêm ${urls.length || ''} URL`}
          </AdminButton>
        </>
      }
    >
      <div className="space-y-3">
        <Notice text={error} />
        <div className="flex gap-3">
          <label className="text-[12px] text-slate-500">
            Hãng
            <select value={airline} onChange={(e) => setAirline(e.target.value)} className="mt-1 block rounded-lg border border-slate-200 px-2 py-1.5 text-[13px]">
              {PIPELINE_AIRLINES.map((code) => (
                <option key={code}>{code}</option>
              ))}
            </select>
          </label>
          <label className="text-[12px] text-slate-500">
            Category
            <select value={category} onChange={(e) => setCategory(e.target.value)} className="mt-1 block rounded-lg border border-slate-200 px-2 py-1.5 text-[13px]">
              {Object.entries(CATEGORY_LABELS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
        </div>
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={10}
          placeholder={'https://www.vietnamairlines.com/vn/vi/...\nhttps://...'}
          className="w-full rounded-xl border border-slate-200 p-3 font-mono text-[12px] outline-none focus:border-primary"
        />
        <p className="text-[12px] text-slate-500">
          {urls.length} URL{invalid.length > 0 && <span className="text-red-600"> · {invalid.length} dòng không bắt đầu bằng http(s)://</span>}
          {category === 'exclude' && ' · category Loại bỏ: URL thêm vào ở trạng thái tắt'}
        </p>
      </div>
    </Modal>
  );
}
