'use client';
/** Trang admin chi tiết hội thoại: các lượt chat và trace của từng lượt (node, truy xuất, prompt, chạy lại). */

import { Suspense, useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { ArrowLeft, ChevronLeft, ChevronRight, Eye, EyeOff, MessageSquareOff, RotateCcw } from 'lucide-react';
import { adminAPI, errorText } from '@/services/adminAPI';
import type { AdminConversationDetail, ReplayResult, TurnDetail } from '@/types/Admin';
import FilterDiff from '@/components/admin/FilterDiff';
import MarkdownRenderer from '@/components/ui/MarkdownRenderer';
import RetrievedTable from '@/components/admin/RetrievedTable';
import TraceWaterfall from '@/components/admin/TraceWaterfall';
import { useAdminFilters } from '@/components/admin/useAdminFilters';
import { INTENT_LABELS, OUTCOME_STYLE, fmtDateTime, fmtInt, fmtMs, fmtUsd } from '@/components/admin/format';

/** Nhãn kết quả của lượt (lỗi / không tìm thấy). */
const Badge = ({ outcome }: { outcome?: string | null }) =>
  outcome ? (
    <span className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${OUTCOME_STYLE[outcome]?.cls || ''}`}>
      {OUTCOME_STYLE[outcome]?.label || outcome}
    </span>
  ) : null;

/** Khối có tiêu đề nhỏ trong bảng trace. */
const Section = ({ title, children }: { title: string; children: React.ReactNode }) => (
  <section className="space-y-2">
    <h4 className="text-muted-foreground text-[11.5px] font-semibold tracking-wider uppercase">{title}</h4>
    {children}
  </section>
);

/** Trace của một lượt: dữ liệu node, chunk truy xuất, câu trả lời, nút chạy lại. */
function TracePanel({ turnId, onNavigate }: { turnId: string; onNavigate: (id: string) => void }) {
  const [turn, setTurn] = useState<TurnDetail>();
  const [reveal, setReveal] = useState(false);
  const [replay, setReplay] = useState<ReplayResult>();
  const [replaying, setReplaying] = useState(false);
  const [msg, setMsg] = useState('');

  const loadTurn = useCallback(() => {
    setTurn(undefined);
    setReplay(undefined);
    setMsg('');
    adminAPI.turn(turnId, reveal).then(setTurn).catch((e) => setMsg(errorText(e)));
  }, [turnId, reveal]);

  useEffect(() => {
    loadTurn();
  }, [loadTurn]);

  const doReplay = async () => {
    setReplaying(true);
    setMsg('');
    try {
      setReplay(await adminAPI.replay(turnId));
    } catch (e) {
      setMsg(errorText(e));
    } finally {
      setReplaying(false);
    }
  };

  if (!turn && msg) {
    return (
      <div className="p-5">
        <div className="border-destructive/30 bg-destructive/10 text-destructive flex items-center justify-between gap-3 rounded-xl border p-3.5 text-[12.5px]">
          <span>{msg}</span>
          <button
            type="button"
            onClick={loadTurn}
            className="bg-destructive text-destructive-foreground shrink-0 rounded-lg px-2.5 py-1 text-[11.5px] font-semibold"
          >
            Thử lại
          </button>
        </div>
      </div>
    );
  }

  if (!turn) {
    return (
      <div className="space-y-5 p-5">
        <div className="flex items-center justify-between">
          <div className="space-y-1.5">
            <div className="bg-muted h-5 w-40 animate-pulse rounded" />
            <div className="bg-muted h-3.5 w-28 animate-pulse rounded" />
          </div>
          <div className="flex gap-1">
            <div className="bg-muted h-8 w-8 animate-pulse rounded-lg" />
            <div className="bg-muted h-8 w-8 animate-pulse rounded-lg" />
          </div>
        </div>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="bg-muted/70 h-14 animate-pulse rounded-xl" />
          ))}
        </div>
        <div className="bg-muted/60 h-16 animate-pulse rounded-xl" />
        <div className="bg-muted/60 h-28 animate-pulse rounded-xl" />
        <div className="bg-muted/60 h-32 animate-pulse rounded-xl" />
      </div>
    );
  }

  return (
    <div className="space-y-5 p-5">
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <h3 className="text-foreground text-[15px] font-semibold">Trace lượt chat</h3>
            <Badge outcome={turn.outcome} />
          </div>
          <p className="text-muted-foreground mt-0.5 text-[12px] tabular-nums">{fmtDateTime(turn.created_at)}</p>
        </div>
        <div className="flex items-center gap-1">
          <button
            type="button"
            disabled={!turn.prev_turn_id}
            onClick={() => turn.prev_turn_id && onNavigate(turn.prev_turn_id)}
            className="border-border bg-card text-foreground hover:bg-muted rounded-lg border p-1.5 transition-colors disabled:opacity-30"
            title="Lượt trước"
          >
            <ChevronLeft size={15} />
          </button>
          <button
            type="button"
            disabled={!turn.next_turn_id}
            onClick={() => turn.next_turn_id && onNavigate(turn.next_turn_id)}
            className="border-border bg-card text-foreground hover:bg-muted rounded-lg border p-1.5 transition-colors disabled:opacity-30"
            title="Lượt sau"
          >
            <ChevronRight size={15} />
          </button>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-2 text-center sm:grid-cols-4">
        {[
          ['Thời gian', fmtMs(turn.latency_ms)],
          ['Token vào', fmtInt(turn.tokens_in)],
          ['Token ra', fmtInt(turn.tokens_out)],
          ['Chi phí', fmtUsd(turn.cost_usd)],
        ].map(([l, v]) => (
          <div key={l} className="bg-muted/70 rounded-xl px-2.5 py-2">
            <p className="text-muted-foreground text-[11px] font-medium">{l}</p>
            <p className="text-foreground mt-0.5 font-mono text-[14px] font-semibold tabular-nums">{v}</p>
          </div>
        ))}
      </div>

      {turn.error && (
        <div className="border-destructive/30 bg-destructive/10 text-destructive rounded-xl border px-3 py-2 text-[12px]">
          {turn.error}
        </div>
      )}

      <Section title="Câu hỏi">
        <p className="bg-muted/60 text-foreground rounded-xl px-3.5 py-2.5 text-[13px] leading-relaxed">
          {turn.user_message}
        </p>
      </Section>

      <Section title="Ý định và bộ lọc">
        <div className="flex flex-wrap gap-1.5">
          {turn.intents.length ? (
            turn.intents.map((i) => (
              <span key={i} className="bg-primary/10 text-primary rounded-lg px-2 py-0.5 text-[12px] font-semibold">
                {INTENT_LABELS[i] || i}
              </span>
            ))
          ) : (
            <span className="text-muted-foreground text-[12px]">Không có</span>
          )}
        </div>
        <FilterDiff before={turn.filters_before} after={turn.filters_after} />
      </Section>

      <Section title="Đường đi trong graph">
        <TraceWaterfall spans={turn.node_spans} total={turn.latency_ms} />
      </Section>

      <Section title="Nguồn tri thức đã truy xuất">
        <RetrievedTable items={turn.retrieved} />
      </Section>

      <Section title="Câu trả lời">
        <div className="border-border bg-card text-card-foreground rounded-xl border px-3.5 py-2.5 text-[13px]">
          <MarkdownRenderer content={turn.response_text} />
        </div>
      </Section>

      <details className="border-border bg-muted/40 rounded-xl border px-3.5 py-2.5">
        <summary className="text-foreground cursor-pointer text-[12px] font-semibold">
          Context đưa vào LLM (<span className="tabular-nums">{fmtInt(turn.final_context.length)}</span> ký tự)
        </summary>
        <pre className="text-muted-foreground mt-2 max-h-80 overflow-auto font-mono text-[11px] whitespace-pre-wrap">
          {turn.final_context || '—'}
        </pre>
      </details>

      <Section title="Phản hồi của người dùng">
        {turn.feedback ? (
          <p className="text-foreground text-[13px] font-medium">
            {turn.feedback.rating > 0 ? '👍 Hữu ích' : '👎 Chưa tốt'}
            {turn.feedback.comment && <span className="text-muted-foreground font-normal"> — “{turn.feedback.comment}”</span>}
          </p>
        ) : (
          <p className="text-muted-foreground text-[12px]">Chưa đánh giá</p>
        )}
      </Section>

      <div className="border-border/60 flex flex-wrap gap-2 border-t pt-4">
        <button
          type="button"
          onClick={() => setReveal((r) => !r)}
          className="border-border bg-card text-foreground hover:bg-muted flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-[12px] font-medium transition-colors"
        >
          {reveal ? <EyeOff size={14} /> : <Eye size={14} />}
          {reveal ? 'Che dữ liệu cá nhân' : 'Hiện dữ liệu cá nhân (ghi nhật ký)'}
        </button>
        <button
          type="button"
          onClick={doReplay}
          disabled={replaying}
          className="bg-primary text-primary-foreground hover:bg-accent flex items-center gap-1.5 rounded-xl px-3 py-1.5 text-[12px] font-semibold transition-colors disabled:opacity-60"
        >
          <RotateCcw size={14} className={replaying ? 'animate-spin' : ''} />
          {replaying ? 'Đang chạy lại…' : 'Chạy lại với code hiện tại'}
        </button>
      </div>
      {msg && <p className="text-destructive text-[12px]">{msg}</p>}

      {replay && (
        <Section
          title={`So sánh với lần chạy lại${replay.replays_left_today != null ? ` · còn ${replay.replays_left_today} lần hôm nay` : ''}`}
        >
          <div className="grid grid-cols-1 gap-3 text-[12px] sm:grid-cols-2">
            {(['original', 'replay'] as const).map((side) => (
              <div key={side} className="border-border bg-card space-y-2 rounded-xl border p-3">
                <div className="flex items-center justify-between">
                  <span className="text-foreground font-semibold">{side === 'original' ? 'Lúc đó' : 'Bây giờ'}</span>
                  <Badge outcome={replay[side].outcome} />
                </div>
                <p className="text-muted-foreground font-mono text-[11.5px] tabular-nums">
                  {fmtMs(replay[side].latency_ms)} · {fmtUsd(replay[side].cost_usd)}
                </p>
                <div className="text-foreground max-h-60 overflow-auto">
                  <MarkdownRenderer content={replay[side].response_text} />
                </div>
              </div>
            ))}
          </div>
        </Section>
      )}
    </div>
  );
}

/** Danh sách lượt của hội thoại và trace của lượt đang chọn. */
function ConversationDetail() {
  const { id } = useParams<{ id: string }>();
  const { params, set } = useAdminFilters();
  const [data, setData] = useState<AdminConversationDetail>();
  const [error, setError] = useState('');
  const turnId = params.get('turn');

  const load = useCallback(() => {
    setError('');
    setData(undefined);
    adminAPI
      .conversation(id)
      .then((d) => {
        setData(d);
        if (!params.get('turn')) {
          const first = d.messages.find((m) => m.turn_id);
          if (first?.turn_id) set({ turn: first.turn_id });
        }
      })
      .catch((e) => setError(errorText(e)));
  }, [id]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    load();
  }, [load]);

  const openTurn = useCallback((t: string) => set({ turn: t }), [set]);

  if (error) {
    return (
      <div className="p-6">
        <div className="border-destructive/30 bg-destructive/10 text-destructive flex max-w-xl items-center justify-between gap-3 rounded-xl border px-4 py-3 text-[13px]">
          <span>{error}</span>
          <button
            type="button"
            onClick={load}
            className="bg-destructive text-destructive-foreground shrink-0 rounded-lg px-3 py-1 text-[12px] font-semibold"
          >
            Thử lại
          </button>
        </div>
      </div>
    );
  }

  if (!data) {
    return (
      <div className="flex h-full min-h-0 flex-col lg:flex-row">
        <div className="border-border flex min-w-0 flex-1 flex-col border-b lg:border-r lg:border-b-0">
          <div className="border-border bg-card space-y-2 border-b px-6 py-4">
            <div className="bg-muted h-3.5 w-32 animate-pulse rounded" />
            <div className="bg-muted h-5 w-64 animate-pulse rounded" />
            <div className="bg-muted h-3.5 w-48 animate-pulse rounded" />
          </div>
          <div className="bg-background flex-1 space-y-4 p-6">
            <div className="bg-muted ml-auto h-12 w-2/3 animate-pulse rounded-2xl" />
            <div className="bg-muted h-24 w-3/4 animate-pulse rounded-2xl" />
            <div className="bg-muted ml-auto h-10 w-1/2 animate-pulse rounded-2xl" />
            <div className="bg-muted h-28 w-4/5 animate-pulse rounded-2xl" />
          </div>
        </div>
        <aside className="bg-card w-full shrink-0 p-5 lg:w-[520px]">
          <div className="bg-muted h-6 w-40 animate-pulse rounded" />
          <div className="mt-4 grid grid-cols-4 gap-2">
            {Array.from({ length: 4 }).map((_, i) => (
              <div key={i} className="bg-muted/70 h-14 animate-pulse rounded-xl" />
            ))}
          </div>
        </aside>
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col lg:flex-row">
      <div className="border-border flex min-w-0 flex-1 flex-col border-b lg:border-r lg:border-b-0">
        <div className="border-border bg-card border-b px-6 py-4">
          <Link
            href="/admin/conversations"
            className="text-muted-foreground hover:text-primary mb-1 inline-flex items-center gap-1 text-[12px] font-medium transition-colors"
          >
            <ArrowLeft size={13} /> Danh sách hội thoại
          </Link>
          <h1 className="text-foreground truncate text-[16px] font-semibold tracking-tight">{data.title || 'Không tiêu đề'}</h1>
          <p className="text-muted-foreground mt-0.5 text-[12px] tabular-nums">
            {data.user_email || 'Ẩn danh'} · tạo {fmtDateTime(data.created_at)}
          </p>
        </div>
        <div className="bg-background flex-1 space-y-3 overflow-y-auto px-4 py-5 sm:px-6">
          {!data.messages.length ? (
            <div className="text-muted-foreground flex h-full flex-col items-center justify-center gap-2 py-12 text-center">
              <MessageSquareOff size={28} className="opacity-60" />
              <p className="text-foreground text-[14px] font-medium">Hội thoại này chưa có tin nhắn nào</p>
            </div>
          ) : (
            data.messages.map((m) => {
              const isUser = m.role === 'user';
              const selected = Boolean(m.turn_id && m.turn_id === turnId);
              return (
                <div key={m.id} className={`flex ${isUser ? 'justify-end' : 'justify-start'}`}>
                  <button
                    type="button"
                    disabled={!m.turn_id}
                    onClick={() => m.turn_id && openTurn(m.turn_id)}
                    className={`max-w-[85%] rounded-2xl px-4 py-3 text-left text-[13px] transition-all sm:max-w-[80%] ${
                      isUser
                        ? 'bg-primary text-primary-foreground shadow-2xs'
                        : selected
                          ? 'border-primary bg-card text-card-foreground ring-primary/25 border-2 shadow-md ring-2'
                          : 'border-border bg-card text-card-foreground hover:border-primary/40 hover:bg-muted/30 border shadow-2xs'
                    } ${m.turn_id ? 'cursor-pointer' : 'cursor-default'}`}
                  >
                    {isUser ? (
                      <p className="leading-relaxed whitespace-pre-wrap">{m.content}</p>
                    ) : (
                      <MarkdownRenderer content={m.content} />
                    )}
                    {!isUser && (
                      <div className="border-border/60 text-muted-foreground mt-2.5 flex flex-wrap items-center gap-2 border-t pt-2 text-[11px] tabular-nums">
                        {m.turn_id ? (
                          <>
                            <Badge outcome={m.outcome} />
                            <span className="font-mono">{fmtMs(m.latency_ms)}</span>
                            <span className="font-mono">{fmtUsd(m.cost_usd)}</span>
                            {(m.intents || []).map((i) => (
                              <span key={i} className="bg-muted text-foreground rounded px-1.5 py-0.5 font-medium">
                                {INTENT_LABELS[i] || i}
                              </span>
                            ))}
                          </>
                        ) : (
                          <span>Không có trace (trước khi bật trang admin)</span>
                        )}
                        {m.feedback_rating != null && <span>{m.feedback_rating > 0 ? '👍' : '👎'}</span>}
                      </div>
                    )}
                  </button>
                </div>
              );
            })
          )}
        </div>
      </div>
      <aside className="bg-card w-full shrink-0 overflow-y-auto lg:w-[520px]">
        {turnId ? (
          <TracePanel turnId={turnId} onNavigate={openTurn} />
        ) : (
          <div className="text-muted-foreground flex h-full items-center justify-center p-6 text-center text-[13px]">
            Bấm vào một câu trả lời của bot ở khung bên trái để xem trace chi tiết.
          </div>
        )}
      </aside>
    </div>
  );
}

/** Bọc trang trong Suspense vì đọc tham số URL. */
export default function ConversationDetailPage() {
  return (
    <Suspense>
      <ConversationDetail />
    </Suspense>
  );
}
