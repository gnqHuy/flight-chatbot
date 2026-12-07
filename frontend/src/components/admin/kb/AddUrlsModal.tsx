'use client';
/** Hộp thoại thêm URL vào kho tri thức. */

import { useState } from 'react';
import { adminAPI, errorText } from '@/services/adminAPI';
import Modal, { AdminButton } from '../Modal';
import Notice from '../Notice';
import { CATEGORY_LABELS, PIPELINE_AIRLINES } from '../format';
import CustomSelect from '@/components/ui/CustomSelect';
import { notify } from '@/lib/notify';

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
      const msg = `Đã thêm ${result.added} URL, bỏ qua ${result.skipped} URL trùng. Chạy pipeline (fetch → index) để nạp nội dung.`;
      onAdded(msg);
      notify.success(`Đã thêm ${result.added} URL vào kho tri thức`, {
        description: result.skipped > 0 ? `Bỏ qua ${result.skipped} URL trùng lặp.` : undefined,
      });
      onClose();
    } catch (e) {
      const err = errorText(e);
      setError(err);
      notify.error('Không thể thêm danh sách URL', { description: err });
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
        <div className="flex flex-wrap gap-3">
          <div className="text-muted-foreground space-y-1 text-[12px] font-medium">
            <span>Hãng</span>
            <div>
              <CustomSelect
                value={airline}
                onChange={setAirline}
                options={PIPELINE_AIRLINES.map((code) => ({ value: code, label: code }))}
                ariaLabel="Hãng"
                rounded="xl"
              />
            </div>
          </div>
          <div className="text-muted-foreground space-y-1 text-[12px] font-medium">
            <span>Category</span>
            <div>
              <CustomSelect
                value={category}
                onChange={setCategory}
                options={Object.entries(CATEGORY_LABELS).map(([value, label]) => ({ value, label }))}
                ariaLabel="Category"
                rounded="xl"
              />
            </div>
          </div>
        </div>
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={10}
          placeholder={'https://www.vietnamairlines.com/vn/vi/...\nhttps://...'}
          className="border-border bg-card text-foreground placeholder:text-muted-foreground focus:border-primary focus:ring-ring/20 w-full rounded-xl border p-3 font-mono text-[12px] shadow-2xs outline-none focus:ring-2"
        />
        <p className="text-muted-foreground text-[12px] tabular-nums">
          {urls.length} URL
          {invalid.length > 0 && <span className="text-destructive"> · {invalid.length} dòng không bắt đầu bằng http(s)://</span>}
          {category === 'exclude' && ' · category Loại bỏ: URL thêm vào ở trạng thái tắt'}
        </p>
      </div>
    </Modal>
  );
}
