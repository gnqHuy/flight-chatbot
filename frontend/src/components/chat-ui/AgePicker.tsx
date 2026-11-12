'use client';

import { useState } from 'react';
import { Baby, Minus, Plus } from 'lucide-react';
import type { ActionOf } from '@/types/ChatMessage';
import { errorMessage } from './LocationPicker';
import type { SubmitForm } from './types';

const MAX_CHILD_AGE = 11;       // ≥ 12 tuổi tính như người lớn — form chỉ hỏi trẻ em / em bé
const MAX_CHILDREN = 8;
const DEFAULT_AGE = 5;
const AGE_OPTIONS = Array.from({ length: MAX_CHILD_AGE + 1 }, (_, age) => age);

type Props = { action: ActionOf<'require_age_confirmation'>; onSubmit: SubmitForm };

const ageLabel = (age: number) => (age === 0 ? 'Dưới 1 tuổi' : `${age} tuổi`);

/** Mỗi trẻ 1 ô tuổi (0–11), thêm / bớt trẻ, xác nhận → backend tự chia em bé (< 2) / trẻ em (2–11). */
export default function AgePicker({ action, onSubmit }: Props) {
  const initialCount = Math.min(MAX_CHILDREN, Math.max(1, action.payload.count_hint || 1));
  const [ages, setAges] = useState<number[]>(Array(initialCount).fill(DEFAULT_AGE));
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');

  if (action.submitted) {
    const sent = (action.values?.ages as number[] | undefined) || [];
    return <p className="text-[13px] text-slate-500">Đã gửi tuổi: <b className="text-slate-700">{sent.map(ageLabel).join(', ')}</b></p>;
  }

  const confirm = async () => {
    setSending(true);
    setError('');
    try {
      await onSubmit(action, { ages });
    } catch (e) {
      setError(errorMessage(e));
      setSending(false);
    }
  };

  return (
    <div className="w-full max-w-md space-y-2 rounded-xl border border-slate-200 bg-white p-3 shadow-sm">
      <p className="flex items-center gap-2 text-[13px] font-medium text-slate-700">
        <Baby size={15} /> Tuổi của từng bé (để áp đúng giá vé trẻ em / em bé)
      </p>
      {ages.map((age, index) => (
        <div key={index} className="flex items-center gap-2 text-[14px]">
          <span className="w-12 text-slate-500">Bé {index + 1}</span>
          <select
            value={age}
            onChange={(e) => setAges(ages.map((value, i) => (i === index ? Number(e.target.value) : value)))}
            className="flex-1 rounded-lg border border-slate-200 px-2 py-1.5"
          >
            {AGE_OPTIONS.map((option) => (
              <option key={option} value={option}>
                {ageLabel(option)}
              </option>
            ))}
          </select>
          <button
            onClick={() => setAges(ages.filter((_, i) => i !== index))}
            disabled={ages.length <= 1}
            className="rounded-lg border border-slate-200 p-1.5 text-slate-500 disabled:opacity-30"
            aria-label="Bớt bé"
          >
            <Minus size={14} />
          </button>
        </div>
      ))}
      <div className="flex items-center justify-between pt-1">
        <button
          onClick={() => setAges([...ages, DEFAULT_AGE])}
          disabled={ages.length >= MAX_CHILDREN}
          className="flex items-center gap-1 text-[13px] text-primary disabled:opacity-40"
        >
          <Plus size={14} /> Thêm bé
        </button>
        <button onClick={confirm} disabled={sending} className="rounded-lg bg-primary px-4 py-1.5 text-[13px] font-medium text-white disabled:opacity-50">
          {sending ? 'Đang tìm…' : 'Xác nhận'}
        </button>
      </div>
      {error && <p className="text-[12px] text-red-600">{error}</p>}
    </div>
  );
}
