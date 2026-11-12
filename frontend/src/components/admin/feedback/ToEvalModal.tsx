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

const parseUrls = (text: string) => text.split('\n').map((line) => line.trim()).filter(Boolean);

/**
 * Chuyển 1 feedback thành test case:
 *  - rag: tick URL bot đã truy xuất là đúng (và/hoặc dán URL khác) + câu trả lời mẫu → eval_cases
 *  - intent: sửa JSON kết quả tách đúng (gợi ý sẵn intent bot đã nhận ra) → golden_feedback.json
 */
export default function ToEvalModal({ feedback, onClose, onSaved }: Props) {
  const [type, setType] = useState<'rag' | 'intent'>(feedback.converted.rag ? 'intent' : 'rag');
  const [picked, setPicked] = useState<string[]>([]);
  const [extraUrls, setExtraUrls] = useState('');
  const [reference, setReference] = useState('');
  const [extraction, setExtraction] = useState(JSON.stringify(feedback.intent_template || { tasks: [] }, null, 2));
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  const urls = [...new Set([...picked, ...parseUrls(extraUrls)])];
  let parsed: { tasks: IntentTask[] } | null = null;
  let jsonError = '';
  try {
    parsed = JSON.parse(extraction);
  } catch (e) {
    jsonError = (e as Error).message;
  }
  const canSave = type === 'rag' ? urls.length > 0 || reference.trim().length > 0 : !!parsed && !jsonError;
  const done = feedback.converted[type];

  const save = async () => {
    setSaving(true);
    try {
      const result =
        type === 'rag'
          ? await adminAPI.feedbackToEval(feedback.id, { type, expected_urls: urls, reference_answer: reference.trim() || undefined })
          : await adminAPI.feedbackToEval(feedback.id, { type, expected_extraction: parsed! });
      onSaved(type === 'rag' ? `Đã tạo eval case (rag) ${result.eval_case_id?.slice(0, 8)}.` : `Đã thêm ${result.case_id} vào ${result.file}.`);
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
      title="Chuyển thành test case"
      onClose={onClose}
      width="w-[min(720px,100%)]"
      footer={
        <>
          <AdminButton onClick={onClose}>Huỷ</AdminButton>
          <AdminButton variant="primary" disabled={!canSave || saving || done} onClick={save}>
            {saving ? 'Đang lưu…' : done ? 'Đã chuyển' : 'Lưu test case'}
          </AdminButton>
        </>
      }
    >
      <div className="space-y-3 text-[13px]">
        <Notice text={error} />
        <p className="rounded-lg bg-slate-50 p-2 text-slate-700">{feedback.question}</p>
        <div className="flex gap-4">
          {(['rag', 'intent'] as const).map((value) => (
            <label key={value} className="flex items-center gap-1.5">
              <input type="radio" checked={type === value} onChange={() => setType(value)} className="accent-primary" />
              {value === 'rag' ? 'Truy xuất (rag) — bot lấy sai / thiếu tài liệu' : 'Ý định (intent) — bot hiểu sai câu hỏi'}
              {feedback.converted[value] && <span className="text-[11px] text-emerald-700">(đã chuyển)</span>}
            </label>
          ))}
        </div>

        {type === 'rag' ? (
          <>
            <div>
              <p className="mb-1 text-[12px] text-slate-500">URL bot đã truy xuất — tick URL chứa đáp án đúng:</p>
              {feedback.retrieved_urls.length ? (
                <div className="space-y-1">
                  {feedback.retrieved_urls.map((url) => (
                    <label key={url} className="flex items-start gap-1.5 text-[12px] break-all">
                      <input
                        type="checkbox"
                        checked={picked.includes(url)}
                        onChange={() => setPicked(picked.includes(url) ? picked.filter((u) => u !== url) : [...picked, url])}
                        className="mt-0.5 accent-primary"
                      />
                      {url}
                    </label>
                  ))}
                </div>
              ) : (
                <p className="text-[12px] text-slate-400">Lượt này không truy xuất tài liệu nào.</p>
              )}
            </div>
            <label className="block">
              <span className="text-[12px] text-slate-500">URL đúng khác (mỗi dòng 1 URL — vd tìm được ở trang Thử truy vấn):</span>
              <textarea value={extraUrls} onChange={(e) => setExtraUrls(e.target.value)} rows={3} className="mt-1 w-full rounded-lg border border-slate-200 p-2 font-mono text-[12px]" />
            </label>
            <label className="block">
              <span className="text-[12px] text-slate-500">Câu trả lời mẫu (tuỳ chọn):</span>
              <textarea value={reference} onChange={(e) => setReference(e.target.value)} rows={4} className="mt-1 w-full rounded-lg border border-slate-200 p-2" />
            </label>
          </>
        ) : (
          <label className="block">
            <span className="text-[12px] text-slate-500">
              Kết quả tách ĐÚNG (định dạng golden: intent viết hoa SEARCH_FLIGHT / POLICY_QUESTION / PROMO_SEARCH… , entities như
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
        )}
      </div>
    </Modal>
  );
}
