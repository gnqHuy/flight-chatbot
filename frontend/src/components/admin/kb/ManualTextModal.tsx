'use client';

import { useState } from 'react';
import MarkdownRenderer from '@/components/ui/MarkdownRenderer';
import { adminAPI, errorText } from '@/services/adminAPI';
import Modal, { AdminButton } from '../Modal';
import Notice from '../Notice';
import { fmtInt } from '../format';

type Props = {
  open: boolean;
  urlId: number;
  /** text hiện có (extracted_text) — mở ra để sửa tiếp */
  initialText: string;
  onClose: () => void;
  onSaved: () => void;
};

/**
 * Sửa text tay của 1 URL: textarea lớn + xem trước (markdown). Lưu → status EXTRACTED + khoá
 * (fetch / extract không ghi đè nữa); muốn nạp vào kho thì chạy lại từ format.
 */
export default function ManualTextModal({ open, urlId, initialText, onClose, onSaved }: Props) {
  const [text, setText] = useState(initialText);
  const [preview, setPreview] = useState(false);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  const save = async () => {
    if (!window.confirm('Lưu text tay? URL sẽ bị KHOÁ: fetch / extract không ghi đè nữa cho tới khi mở khoá.')) return;
    setSaving(true);
    try {
      await adminAPI.putManualText(urlId, text);
      setError('');
      onSaved();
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
      variant="right"
      title="Sửa text tay"
      onClose={onClose}
      footer={
        <>
          <span className="mr-auto self-center text-[12px] text-slate-500">{fmtInt(text.length)} ký tự</span>
          <AdminButton onClick={() => setPreview(!preview)}>{preview ? 'Sửa' : 'Xem trước'}</AdminButton>
          <AdminButton onClick={onClose}>Huỷ</AdminButton>
          <AdminButton variant="primary" disabled={!text.trim() || saving} onClick={save}>
            {saving ? 'Đang lưu…' : 'Lưu & khoá'}
          </AdminButton>
        </>
      }
    >
      <div className="flex h-full flex-col gap-3">
        <Notice text={error} />
        <p className="text-[12px] text-slate-500">
          Viết dạng markdown: <code># Tiêu đề</code>, <code>## Mục</code>, gạch đầu dòng. Bước format (LLM) sẽ chia section từ text này.
        </p>
        {preview ? (
          <div className="min-h-[60vh] rounded-xl border border-slate-200 p-4 text-[13px]">
            <MarkdownRenderer content={text} />
          </div>
        ) : (
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            className="min-h-[60vh] w-full flex-1 rounded-xl border border-slate-200 p-3 font-mono text-[12.5px] leading-relaxed outline-none focus:border-primary"
          />
        )}
      </div>
    </Modal>
  );
}
