'use client';
/** Form chọn ngày đi / ngày về trên lịch (Generative UI). */

import { useState, type ReactNode } from 'react';
import { CalendarDays, ChevronLeft, ChevronRight } from 'lucide-react';
import type { ActionOf } from '@/types/ChatMessage';
import { errorMessage } from './LocationPicker';
import type { SubmitForm } from './types';

const TITLE = { departure_date: 'Bạn muốn bay ngày nào?', return_date: 'Bạn muốn về ngày nào?' } as const;
const SENT_LABEL = { departure_date: 'Ngày đi', return_date: 'Ngày về' } as const;
const WEEKDAYS = ['T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'CN'];      // tuần bắt đầu thứ Hai như lịch Việt Nam
const DAYS_PER_WEEK = 7;

type Props = { action: ActionOf<'require_date'>; onSubmit: SubmitForm };
type Month = { year: number; month: number };       // month: 0–11 như Date

/** Lịch 1 tháng, chọn 1 ngày (chặn ngày trước min_date) → gửi ui-submit {field, date: YYYY-MM-DD}. */
export default function DatePicker({ action, onSubmit }: Props) {
  const { field, min_date: minDate } = action.payload;
  const [shown, setShown] = useState<Month>(() => monthOf(minDate));
  const [sending, setSending] = useState<string | null>(null);
  const [error, setError] = useState('');

  if (action.submitted) {
    const sent = String(action.values?.date || '');
    return (
      <p className="text-muted-foreground text-[13px]">
        Đã chọn {SENT_LABEL[field].toLowerCase()}: <b className="text-foreground tabular-nums">{displayDate(sent)}</b>
      </p>
    );
  }

  const choose = async (date: string) => {
    setSending(date);
    setError('');
    try {
      await onSubmit(action, { field, date });
    } catch (e) {
      setError(errorMessage(e));
      setSending(null);
    }
  };

  const minMonth = monthOf(minDate);
  const canGoBack = shown.year * 12 + shown.month > minMonth.year * 12 + minMonth.month;

  return (
    <div className="border-border bg-card w-full max-w-xs rounded-xl border p-3.5 shadow-2xs">
      <p className="text-foreground flex items-center gap-2 text-[13px] font-medium">
        <CalendarDays size={15} className="text-primary" /> {TITLE[field]}
      </p>
      <div className="mt-2 flex items-center justify-between">
        <MonthButton label="Tháng trước" disabled={!canGoBack} onClick={() => setShown(addMonths(shown, -1))}>
          <ChevronLeft size={16} />
        </MonthButton>
        <span className="text-foreground text-[13.5px] font-semibold tabular-nums">
          Tháng {shown.month + 1}/{shown.year}
        </span>
        <MonthButton label="Tháng sau" onClick={() => setShown(addMonths(shown, 1))}>
          <ChevronRight size={16} />
        </MonthButton>
      </div>
      <div className="mt-2 grid grid-cols-7 gap-1 text-center tabular-nums">
        {WEEKDAYS.map((weekday) => (
          <span key={weekday} className="text-muted-foreground py-1 text-[11px] font-medium">
            {weekday}
          </span>
        ))}
        {monthCells(shown).map((date, index) =>
          date ? (
            <button
              key={date}
              type="button"
              disabled={date < minDate || sending !== null}
              onClick={() => choose(date)}
              className={`hover:bg-primary hover:text-primary-foreground disabled:text-muted-foreground/35 rounded-lg py-1.5 text-[13px] transition-colors disabled:cursor-not-allowed disabled:bg-transparent ${
                sending === date ? 'bg-primary text-primary-foreground' : 'text-foreground'
              }`}
            >
              {Number(date.slice(8))}
            </button>
          ) : (
            <span key={`blank-${index}`} />
          ),
        )}
      </div>
      {error && <p className="text-destructive mt-1.5 text-[12px]">{error}</p>}
    </div>
  );
}

/** Nút chuyển tháng của lịch. */
function MonthButton({
  label,
  disabled,
  onClick,
  children,
}: {
  label: string;
  disabled?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      disabled={disabled}
      onClick={onClick}
      className="text-muted-foreground hover:bg-muted hover:text-foreground rounded-lg p-1 transition-colors disabled:cursor-not-allowed disabled:opacity-30"
    >
      {children}
    </button>
  );
}

// Ngày giữ dạng chuỗi YYYY-MM-DD (so sánh chuỗi = so sánh ngày). Không dùng new Date("YYYY-MM-DD"): chuỗi đó được
// hiểu là giờ UTC → lệch 1 ngày ở múi giờ âm.

function monthOf(isoDate: string): Month {
  return { year: Number(isoDate.slice(0, 4)), month: Number(isoDate.slice(5, 7)) - 1 };
}

/** Cộng / trừ số tháng. */
function addMonths({ year, month }: Month, delta: number): Month {
  const total = year * 12 + month + delta;
  return { year: Math.floor(total / 12), month: total % 12 };
}

/** Ô của lưới tháng: null = ô trống trước ngày 1 (để ngày 1 rơi đúng cột thứ). */
function monthCells({ year, month }: Month): (string | null)[] {
  const leadingBlanks = (new Date(year, month, 1).getDay() + DAYS_PER_WEEK - 1) % DAYS_PER_WEEK;   // getDay: CN = 0
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const days = Array.from({ length: daysInMonth }, (_, i) => toIso(year, month, i + 1));
  return [...Array<null>(leadingBlanks).fill(null), ...days];
}

/** Ngày dạng YYYY-MM-DD (tháng tính từ 0). */
function toIso(year: number, month: number, day: number): string {
  return `${year}-${String(month + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
}

/** Ngày YYYY-MM-DD hiển thị dạng dd/mm/yyyy. */
function displayDate(isoDate: string): string {
  const [year, month, day] = isoDate.split('-');
  return day && month && year ? `${day}/${month}/${year}` : isoDate;
}
