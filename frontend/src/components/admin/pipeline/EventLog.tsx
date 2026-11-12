'use client';

import { useEffect, useRef, useState } from 'react';
import type { EventLevel, PipelineEvent } from '@/types/Admin';

const LEVELS: EventLevel[] = ['INFO', 'WARNING', 'ERROR'];
const LEVEL_RANK: Record<string, number> = { DEBUG: 0, INFO: 1, WARNING: 2, ERROR: 3, CRITICAL: 4 };
// màu chữ của mức log trên nền tối
const LEVEL_CLS: Record<string, string> = {
  DEBUG: 'text-slate-500',
  INFO: 'text-slate-400',
  WARNING: 'text-amber-400',
  ERROR: 'text-red-400',
  CRITICAL: 'text-red-400',
};
// gần đáy trong khoảng này (px) thì coi như đang theo dõi → tự cuộn khi có log mới
const STICK_TO_BOTTOM_PX = 40;

const time = (iso: string) => new Date(iso).toLocaleTimeString('vi-VN', { hour12: false });

/**
 * Luồng log của 1 lần chạy. Lọc theo mức tối thiểu; tự cuộn xuống khi có log mới — trừ khi người dùng
 * đã cuộn lên đọc (không giật về đáy).
 */
export default function EventLog({ events, live }: { events: PipelineEvent[]; live: boolean }) {
  const [minLevel, setMinLevel] = useState<EventLevel>('INFO');
  const [openTrace, setOpenTrace] = useState<number | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const shown = events.filter((event) => (LEVEL_RANK[event.level] ?? 1) >= LEVEL_RANK[minLevel]);

  useEffect(() => {
    if (box.current && stick.current) box.current.scrollTop = box.current.scrollHeight;
  }, [shown.length]);

  return (
    <section className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
      <header className="flex items-center justify-between border-b border-slate-100 px-4 py-2">
        <h3 className="text-[13px] font-semibold text-slate-700">
          Log {live && <span className="ml-1 inline-block h-2 w-2 animate-pulse rounded-full bg-emerald-500" title="đang cập nhật" />}
        </h3>
        <div className="flex items-center gap-1 text-[12px]">
          <span className="text-slate-500">Từ mức:</span>
          {LEVELS.map((level) => (
            <button
              key={level}
              onClick={() => setMinLevel(level)}
              className={`rounded-md px-2 py-0.5 ${minLevel === level ? 'bg-slate-800 text-white' : 'text-slate-600 hover:bg-slate-100'}`}
            >
              {level}
            </button>
          ))}
          <span className="ml-2 text-slate-400">
            {shown.length}/{events.length}
          </span>
        </div>
      </header>
      <div
        ref={box}
        onScroll={(event) => {
          const el = event.currentTarget;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < STICK_TO_BOTTOM_PX;
        }}
        className="h-[460px] overflow-y-auto bg-slate-950 px-3 py-2 font-mono text-[12px] leading-relaxed"
      >
        {!shown.length && <p className="py-6 text-center text-slate-500">{live ? 'Đang chờ log…' : 'Không có log'}</p>}
        {shown.map((event) => (
          <div key={event.id}>
            <div className="flex gap-2">
              <span className="shrink-0 text-slate-500">{time(event.ts)}</span>
              <span className={`w-14 shrink-0 ${LEVEL_CLS[event.level] || 'text-slate-400'}`}>
                {event.level}
              </span>
              <span className="w-16 shrink-0 truncate text-sky-400">{event.stage || ''}</span>
              <span className={`min-w-0 break-words whitespace-pre-wrap ${event.level === 'INFO' ? 'text-slate-200' : LEVEL_CLS[event.level] || 'text-slate-200'}`}>
                {event.message}
              </span>
              {event.data?.traceback && (
                <button onClick={() => setOpenTrace(openTrace === event.id ? null : event.id)} className="shrink-0 text-red-400 underline">
                  traceback
                </button>
              )}
            </div>
            {openTrace === event.id && (
              <pre className="my-1 overflow-x-auto rounded bg-red-950/50 p-2 text-[11px] text-red-200">{event.data?.traceback}</pre>
            )}
          </div>
        ))}
      </div>
    </section>
  );
}
