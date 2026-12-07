'use client';
/** Hộp thoại chuyển một đánh giá 👎 thành case kiểm thử intent. */

import { useState } from 'react';
import { adminAPI, errorText } from '@/services/adminAPI';
import type { FeedbackRow, IntentTask } from '@/types/Admin';
import Modal, { AdminButton } from '../Modal';
import Notice from '../Notice';
import { notify } from '@/lib/notify';

type Props = {
  feedback: FeedbackRow;
  onClose: () => void;
  onSaved: (message: string) => void;
};

/** Chuyển 1 feedback thành test case intent: sửa JSON kết quả tách đúng (gợi ý sẵn intent bot đã nhận ra) → golden_feedback.json */
export default function ToEvalModal({ feedback, onClose, onSaved }: Props) {
  const [extraction, setExtraction] = useState(JSON.stringify(feedback.intent_template || { tasks: [] }, null, 2));
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  let parsed: { tasks: IntentTask[] } | null = null;
  let jsonError = '';
  try {
    parsed = JSON.parse(extraction);
  } catch (e) {
    jsonError = (e as Error).message;
  }
  const done = feedback.converted.intent;

  const save = async () => {
    setSaving(true);
    try {
      const result = await adminAPI.feedbackToEval(feedback.id, { type: 'intent', expected_extraction: parsed! });
      const msg = `Đã thêm ${result.case_id} vào ${result.file}.`;
      onSaved(msg);
      notify.success('Đã chuyển feedback thành test case', { description: msg });
      onClose();
    } catch (e) {
      const err = errorText(e);
      setError(err);
      notify.error('Không thể chuyển thành test case', { description: err });
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open
      title="Chuyển thành test case (ý định)"
      onClose={onClose}
      width="w-[min(720px,100%)]"
      footer={
        <>
          <AdminButton onClick={onClose}>Huỷ</AdminButton>
          <AdminButton variant="primary" disabled={!parsed || !!jsonError || saving || done} onClick={save}>
            {saving ? 'Đang lưu…' : done ? 'Đã chuyển' : 'Lưu test case'}
          </AdminButton>
        </>
      }
    >
      <div className="space-y-3 text-[13px]">
        <Notice text={error} />
        <p className="bg-muted text-foreground rounded-xl p-3">{feedback.question}</p>
        <label className="block">
          <span className="text-muted-foreground text-[12px]">
            Kết quả tách ĐÚNG (định dạng golden: intent viết thường search_flight / policy_question / promo_search… , entities như
            golden_dataset_100.json). Gợi ý sẵn = intent bot đã nhận ra — sửa lại cho đúng.
          </span>
          <textarea
            value={extraction}
            onChange={(e) => setExtraction(e.target.value)}
            rows={14}
            spellCheck={false}
            className={`bg-card text-foreground focus:border-primary focus:ring-ring/20 mt-1.5 w-full rounded-xl border p-3 font-mono text-[12px] outline-none focus:ring-2 ${
              jsonError ? 'border-destructive' : 'border-border'
            }`}
          />
          {jsonError && <span className="text-destructive mt-1 block text-[12px]">JSON sai: {jsonError}</span>}
        </label>
      </div>
    </Modal>
  );
}
