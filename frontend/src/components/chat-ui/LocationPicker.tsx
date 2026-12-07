'use client';
/** Form chọn điểm đi / điểm đến có ô tìm không dấu (Generative UI). */

import { useMemo, useState } from 'react';
import { MapPin } from 'lucide-react';
import type { ActionOf, LocationSuggestion } from '@/types/ChatMessage';
import { fold } from '@/utils/textSearch';
import type { SubmitForm } from './types';

const MAX_SHOWN = 8;
const FIELD_LABEL = { origin: 'điểm đi', destination: 'điểm đến' } as const;

type Props = { action: ActionOf<'require_location'>; onSubmit: SubmitForm };

/** Ô chọn sân bay: gõ có dấu / không dấu / bí danh ("ha noi", "hn", "sai gon", "hcm") → chọn → gửi ui-submit. */
export default function LocationPicker({ action, onSubmit }: Props) {
  const { target_field: field, suggestions } = action.payload;
  const [query, setQuery] = useState('');
  const [sending, setSending] = useState<string | null>(null);
  const [error, setError] = useState('');
  const matches = useMemo(() => filterAirports(suggestions, query).slice(0, MAX_SHOWN), [suggestions, query]);

  if (action.submitted) {
    const chosen = String(action.values?.iata || '').toUpperCase();
    const airport = suggestions.find((item) => item.iata === chosen);
    return (
      <p className="text-muted-foreground text-[13px]">
        Đã chọn {FIELD_LABEL[field]}: <b className="text-foreground">{airport ? `${airport.city} (${airport.iata})` : chosen}</b>
      </p>
    );
  }

  const choose = async (iata: string) => {
    setSending(iata);
    setError('');
    try {
      await onSubmit(action, { iata });
    } catch (e) {
      setError(errorMessage(e));
      setSending(null);
    }
  };

  return (
    <div className="border-border bg-card w-full max-w-md rounded-xl border p-3.5 shadow-2xs">
      <label className="text-foreground flex items-center gap-2 text-[13px] font-medium">
        <MapPin size={15} className="text-primary" /> Chọn {FIELD_LABEL[field]}
      </label>
      <input
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder="Gõ tên thành phố, sân bay hoặc mã (vd: ha noi, hcm, DAD)"
        className="border-border bg-card text-foreground placeholder:text-muted-foreground focus:border-primary focus:ring-ring/20 mt-2 w-full rounded-lg border px-3 py-2 text-[14px] outline-none focus:ring-2"
      />
      <ul className="mt-2 max-h-64 overflow-y-auto">
        {matches.map((airport) => (
          <li key={airport.iata}>
            <button
              type="button"
              disabled={sending !== null}
              onClick={() => choose(airport.iata)}
              className="text-foreground hover:bg-muted flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-[13.5px] transition-colors disabled:opacity-50"
            >
              <span>
                {airport.city} <span className="text-muted-foreground text-[12px]">· {airport.airport}</span>
              </span>
              <span className="text-muted-foreground font-mono text-[12px]">{sending === airport.iata ? '…' : airport.iata}</span>
            </button>
          </li>
        ))}
        {!matches.length && <li className="text-muted-foreground px-2 py-2 text-[13px]">Không thấy sân bay phù hợp</li>}
      </ul>
      {error && <p className="text-destructive mt-1.5 text-[12px]">{error}</p>}
    </div>
  );
}

/** Khớp mã IATA, tên thành phố / sân bay không dấu và bí danh; không gõ gì → giữ thứ tự gợi ý (phổ biến trước). */
export function filterAirports(suggestions: LocationSuggestion[], query: string): LocationSuggestion[] {
  const needle = fold(query);
  if (!needle) return suggestions;
  const scored = suggestions
    .map((airport) => ({ airport, score: matchScore(airport, needle) }))
    .filter((item) => item.score > 0);
  return scored.sort((a, b) => b.score - a.score).map((item) => item.airport);
}

/** Mức khớp của sân bay với từ khoá: đúng, đầu từ, chứa, không khớp. */
function matchScore(airport: LocationSuggestion, needle: string): number {
  const terms = [fold(airport.city), fold(airport.airport), ...airport.aliases];
  if (airport.iata.toLowerCase() === needle || terms.includes(needle)) return 3;      // khớp đúng: "hn", "han"
  if (terms.some((term) => term.startsWith(needle))) return 2;
  if (terms.some((term) => term.includes(needle))) return 1;
  return 0;
}

/** Câu lỗi hiển thị khi gửi form thất bại. */
export function errorMessage(error: unknown): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof detail === 'string' ? detail : 'Không gửi được, vui lòng thử lại.';
}
