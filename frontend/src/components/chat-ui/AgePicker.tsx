'use client';
/** Form chọn tuổi trẻ em khi tìm vé (Generative UI). */

import { useState } from 'react';
import { Baby, Minus, Plus } from 'lucide-react';
import type { ActionOf } from '@/types/ChatMessage';
import { errorMessage } from './LocationPicker';
import type { SubmitForm } from './types';
import CustomSelect from '@/components/ui/CustomSelect';

const MAX_CHILD_AGE = 11;       // ≥ 12 tuổi tính như người lớn — form chỉ hỏi trẻ em / em bé
const MAX_CHILDREN = 8;
const DEFAULT_AGE = 5;
const AGE_OPTIONS = Array.from({ length: MAX_CHILD_AGE + 1 }, (_, age) => age);

type Props = { action: ActionOf<'require_age_confirmation'>; onSubmit: SubmitForm };

/** Nhãn tuổi hiển thị trong ô chọn. */
const ageLabel = (age: number) => (age === 0 ? 'Dưới 1 tuổi' : `${age} tuổi`);

/** Mỗi trẻ 1 ô tuổi (0–11), thêm / bớt trẻ, xác nhận → backend tự chia em bé (< 2) / trẻ em (2–11). */
export default function AgePicker({ action, onSubmit }: Props) {
  const initialCount = Math.min(MAX_CHILDREN, Math.max(1, action.payload.count_hint || 1));
  const [ages, setAges] = useState<number[]>(Array(initialCount).fill(DEFAULT_AGE));
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');

  if (action.submitted) {
    const sent = (action.values?.ages as number[] | undefined) || [];
    return (
      <p className="text-muted-foreground text-[13px]">
        Đã gửi tuổi: <b className="text-foreground">{sent.map(ageLabel).join(', ')}</b>
      </p>
    );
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
    <div className="border-border bg-card w-full max-w-md space-y-2.5 rounded-xl border p-3.5 shadow-2xs">
      <p className="text-foreground flex items-center gap-2 text-[13px] font-medium">
        <Baby size={15} className="text-primary" /> Tuổi của từng bé (để áp đúng giá vé trẻ em / em bé)
      </p>
      {ages.map((age, index) => (
        <div key={index} className="flex items-center gap-2 text-[13.5px]">
          <span className="text-muted-foreground w-12 tabular-nums">Bé {index + 1}</span>
          <CustomSelect<number>
            value={age}
            onChange={(val) => setAges(ages.map((value, i) => (i === index ? Number(val) : value)))}
            options={AGE_OPTIONS.map((option) => ({ value: option, label: ageLabel(option) }))}
            ariaLabel={`Tuổi của bé ${index + 1}`}
            rounded="lg"
            className="flex-1"
          />
          <button
            type="button"
            onClick={() => setAges(ages.filter((_, i) => i !== index))}
            disabled={ages.length <= 1}
            className="border-border bg-card text-muted-foreground hover:bg-muted hover:text-foreground rounded-lg border p-1.5 transition-colors disabled:opacity-30"
            aria-label="Bớt bé"
          >
            <Minus size={14} />
          </button>
        </div>
      ))}
      <div className="flex items-center justify-between pt-1">
        <button
          type="button"
          onClick={() => setAges([...ages, DEFAULT_AGE])}
          disabled={ages.length >= MAX_CHILDREN}
          className="text-primary flex items-center gap-1 text-[13px] font-medium hover:underline disabled:opacity-40"
        >
          <Plus size={14} /> Thêm bé
        </button>
        <button
          type="button"
          onClick={confirm}
          disabled={sending}
          className="bg-primary text-primary-foreground hover:bg-accent rounded-lg px-4 py-1.5 text-[13px] font-semibold transition-colors disabled:opacity-50"
        >
          {sending ? 'Đang tìm…' : 'Xác nhận'}
        </button>
      </div>
      {error && <p className="text-destructive text-[12px]">{error}</p>}
    </div>
  );
}
