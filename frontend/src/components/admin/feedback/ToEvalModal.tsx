'use client';

import { useState } from 'react';
import { adminAPI, errorText } from '@/services/adminAPI';
import type { FeedbackRow, IntentTask } from '@/types/Admin';
import Modal, { AdminButton } from '../Modal';
import Notice from '../Notice';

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
      onSaved(`Đã thêm ${result.case_id} vào ${result.file}.`);
      onClose();
    } catch (e) {
      setError(errorText(e));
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
        <p className="rounded-lg bg-slate-50 p-2 text-slate-700">{feedback.question}</p>
        <label className="block">
          <span className="text-[12px] text-slate-500">
            Kết quả tách ĐÚNG (định dạng golden: intent viết thường search_flight / policy_question / promo_search… , entities như
            golden_dataset_100.json). Gợi ý sẵn = intent bot đã nhận ra — sửa lại cho đúng.
          </span>
          <textarea
            value={extraction}
            onChange={(e) => setExtraction(e.target.value)}
            rows={14}
            spellCheck={false}
            className={`mt-1 w-full rounded-lg border p-2 font-mono text-[12px] ${jsonError ? 'border-red-300' : 'border-slate-200'}`}
          />
          {jsonError && <span className="text-[12px] text-red-600">JSON sai: {jsonError}</span>}
        </label>
      </div>
    </Modal>
  );
}
