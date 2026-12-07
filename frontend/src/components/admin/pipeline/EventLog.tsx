'use client';
/** Log của một lần chạy pipeline, lọc theo mức và tự cuộn. */

import { useEffect, useRef, useState } from 'react';
import type { EventLevel, PipelineEvent } from '@/types/Admin';

const LEVELS: EventLevel[] = ['INFO', 'WARNING', 'ERROR'];
const LEVEL_RANK: Record<string, number> = { DEBUG: 0, INFO: 1, WARNING: 2, ERROR: 3, CRITICAL: 4 };
// màu chữ của mức log trên nền tối (--sidebar)
const LEVEL_CLS: Record<string, string> = {
  DEBUG: 'text-sidebar-foreground/50',
  INFO: 'text-sidebar-foreground/70',
  WARNING: 'text-secondary',
  ERROR: 'text-destructive',
  CRITICAL: 'text-destructive font-bold',
};
// gần đáy trong khoảng này (px) thì coi như đang theo dõi → tự cuộn khi có log mới
const STICK_TO_BOTTOM_PX = 40;

/** Giờ của log dạng HH:MM:SS. */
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
    <section className="border-border bg-card overflow-hidden rounded-2xl border shadow-sm">
      <header className="border-border flex items-center justify-between border-b px-4 py-2.5">
        <h3 className="text-foreground text-[13px] font-semibold">
          Log {live && <span className="bg-primary ml-1 inline-block h-2 w-2 animate-pulse rounded-full" title="đang cập nhật" />}
        </h3>
        <div className="flex items-center gap-1 text-[12px]">
          <span className="text-muted-foreground">Từ mức:</span>
          {LEVELS.map((level) => (
            <button
              key={level}
              onClick={() => setMinLevel(level)}
              className={`focus-visible:ring-ring rounded-md px-2 py-0.5 font-medium transition-colors focus-visible:ring-2 focus-visible:outline-none ${
                minLevel === level
                  ? 'bg-primary text-primary-foreground'
                  : 'text-muted-foreground hover:bg-muted hover:text-foreground'
              }`}
            >
              {level}
            </button>
          ))}
          <span className="text-muted-foreground ml-2 tabular-nums">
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
        className="bg-sidebar text-sidebar-foreground h-[460px] overflow-y-auto px-3.5 py-2.5 font-mono text-[12px] leading-relaxed"
      >
        {!shown.length && (
          <p className="text-sidebar-foreground/60 py-6 text-center">{live ? 'Đang chờ log…' : 'Không có log'}</p>
        )}
        {shown.map((event) => (
          <div key={event.id}>
            <div className="flex gap-2">
              <span className="text-sidebar-foreground/50 shrink-0 tabular-nums">{time(event.ts)}</span>
              <span className={`w-14 shrink-0 ${LEVEL_CLS[event.level] || 'text-sidebar-foreground/70'}`}>
                {event.level}
              </span>
              <span className="text-secondary w-16 shrink-0 truncate">{event.stage || ''}</span>
              <span
                className={`min-w-0 break-words whitespace-pre-wrap ${
                  event.level === 'INFO' ? 'text-sidebar-foreground' : LEVEL_CLS[event.level] || 'text-sidebar-foreground'
                }`}
              >
                {event.message}
              </span>
              {event.data?.traceback && (
                <button
                  onClick={() => setOpenTrace(openTrace === event.id ? null : event.id)}
                  className="text-destructive shrink-0 underline"
                >
                  traceback
                </button>
              )}
            </div>
            {openTrace === event.id && (
              <pre className="bg-sidebar-accent text-sidebar-accent-foreground my-1 overflow-x-auto rounded-lg p-2.5 text-[11px]">
                {event.data?.traceback}
              </pre>
            )}
          </div>
        ))}
      </div>
    </section>
  );
}
