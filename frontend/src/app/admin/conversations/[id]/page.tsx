'use client';

import { Suspense, useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { ArrowLeft, ChevronLeft, ChevronRight, Eye, EyeOff, RotateCcw } from 'lucide-react';
import { adminAPI, errorText } from '@/services/adminAPI';
import type { AdminConversationDetail, ReplayResult, TurnDetail } from '@/types/Admin';
import FilterDiff from '@/components/admin/FilterDiff';
import MarkdownRenderer from '@/components/ui/MarkdownRenderer';
import RetrievedTable from '@/components/admin/RetrievedTable';
import TraceWaterfall from '@/components/admin/TraceWaterfall';
import { useAdminFilters } from '@/components/admin/useAdminFilters';
import { INTENT_LABELS, OUTCOME_STYLE, fmtDateTime, fmtInt, fmtMs, fmtUsd } from '@/components/admin/format';

const Badge = ({ outcome }: { outcome?: string | null }) =>
  outcome ? (
    <span className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${OUTCOME_STYLE[outcome]?.cls || ''}`}>
      {OUTCOME_STYLE[outcome]?.label || outcome}
    </span>
  ) : null;

const Section = ({ title, children }: { title: string; children: React.ReactNode }) => (
  <section className="space-y-2">
    <h4 className="text-[12px] font-semibold tracking-wide text-slate-500 uppercase">{title}</h4>
    {children}
  </section>
);

function TracePanel({ turnId, onNavigate }: { turnId: string; onNavigate: (id: string) => void }) {
  const [turn, setTurn] = useState<TurnDetail>();
  const [reveal, setReveal] = useState(false);
  const [replay, setReplay] = useState<ReplayResult>();
  const [replaying, setReplaying] = useState(false);
  const [msg, setMsg] = useState('');

  useEffect(() => {
    setTurn(undefined);
    setReplay(undefined);
    setMsg('');
    adminAPI.turn(turnId, reveal).then(setTurn).catch((e) => setMsg(errorText(e)));
  }, [turnId, reveal]);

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

  if (!turn) return <div className="p-6 text-[13px] text-slate-400">{msg || 'Đang tải trace…'}</div>;

  return (
    <div className="space-y-5 p-5">
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <h3 className="text-[15px] font-semibold text-slate-900">Trace lượt chat</h3>
            <Badge outcome={turn.outcome} />
          </div>
          <p className="text-[12px] text-slate-500">{fmtDateTime(turn.created_at)}</p>
        </div>
        <div className="flex items-center gap-1">
          <button disabled={!turn.prev_turn_id} onClick={() => turn.prev_turn_id && onNavigate(turn.prev_turn_id)}
                  className="rounded-lg border border-slate-200 p-1.5 disabled:opacity-30" title="Lượt trước"><ChevronLeft size={15} /></button>
          <button disabled={!turn.next_turn_id} onClick={() => turn.next_turn_id && onNavigate(turn.next_turn_id)}
                  className="rounded-lg border border-slate-200 p-1.5 disabled:opacity-30" title="Lượt sau"><ChevronRight size={15} /></button>
        </div>
      </div>

      <div className="grid grid-cols-4 gap-2 text-center">
        {[
          ['Thời gian', fmtMs(turn.latency_ms)],
          ['Token vào', fmtInt(turn.tokens_in)],
          ['Token ra', fmtInt(turn.tokens_out)],
          ['Chi phí', fmtUsd(turn.cost_usd)],
        ].map(([l, v]) => (
          <div key={l} className="rounded-xl bg-slate-50 px-2 py-2">
            <p className="text-[11px] text-slate-500">{l}</p>
            <p className="text-[14px] font-semibold text-slate-800 tabular-nums">{v}</p>
          </div>
        ))}
      </div>

      {turn.error && <div className="rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700">{turn.error}</div>}

      <Section title="Câu hỏi">
        <p className="rounded-xl bg-slate-50 px-3 py-2 text-[13px] text-slate-800">{turn.user_message}</p>
      </Section>

      <Section title="Ý định và bộ lọc">
        <div className="flex flex-wrap gap-1.5">
          {turn.intents.length ? turn.intents.map((i) => (
            <span key={i} className="rounded-lg bg-primary/10 px-2 py-0.5 text-[12px] font-medium text-primary">{INTENT_LABELS[i] || i}</span>
          )) : <span className="text-[12px] text-slate-400">Không có</span>}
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
        <div className="rounded-xl border border-slate-100 px-3 py-2 text-[13px] text-slate-800">
          <MarkdownRenderer content={turn.response_text} />
        </div>
      </Section>

      <details className="rounded-xl border border-slate-100 px-3 py-2">
        <summary className="cursor-pointer text-[12px] font-semibold text-slate-600">Context đưa vào LLM ({fmtInt(turn.final_context.length)} ký tự)</summary>
        <pre className="mt-2 max-h-80 overflow-auto text-[11px] whitespace-pre-wrap text-slate-600">{turn.final_context || '—'}</pre>
      </details>

      <Section title="Phản hồi của người dùng">
        {turn.feedback ? (
          <p className="text-[13px] text-slate-700">
            {turn.feedback.rating > 0 ? '👍 Hữu ích' : '👎 Chưa tốt'}
            {turn.feedback.comment && <span className="text-slate-500"> — “{turn.feedback.comment}”</span>}
          </p>
        ) : <p className="text-[12px] text-slate-400">Chưa đánh giá</p>}
      </Section>

      <div className="flex flex-wrap gap-2 border-t border-slate-100 pt-4">
        <button onClick={() => setReveal((r) => !r)}
                className="flex items-center gap-1.5 rounded-xl border border-slate-200 px-3 py-1.5 text-[12px] font-medium text-slate-600 hover:bg-slate-50">
          {reveal ? <EyeOff size={14} /> : <Eye size={14} />}
          {reveal ? 'Che dữ liệu cá nhân' : 'Hiện dữ liệu cá nhân (ghi nhật ký)'}
        </button>
        <button onClick={doReplay} disabled={replaying}
                className="flex items-center gap-1.5 rounded-xl bg-primary px-3 py-1.5 text-[12px] font-semibold text-white disabled:opacity-60">
          <RotateCcw size={14} className={replaying ? 'animate-spin' : ''} />
          {replaying ? 'Đang chạy lại…' : 'Chạy lại với code hiện tại'}
        </button>
      </div>
      {msg && <p className="text-[12px] text-red-600">{msg}</p>}

      {replay && (
        <Section title={`So sánh với lần chạy lại${replay.replays_left_today != null ? ` · còn ${replay.replays_left_today} lần hôm nay` : ''}`}>
          <div className="grid grid-cols-2 gap-3 text-[12px]">
            {(['original', 'replay'] as const).map((side) => (
              <div key={side} className="space-y-2 rounded-xl border border-slate-200 p-3">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-slate-700">{side === 'original' ? 'Lúc đó' : 'Bây giờ'}</span>
                  <Badge outcome={replay[side].outcome} />
                </div>
                <p className="text-slate-500">{fmtMs(replay[side].latency_ms)} · {fmtUsd(replay[side].cost_usd)}</p>
                <div className="max-h-60 overflow-auto text-slate-800"><MarkdownRenderer content={replay[side].response_text} /></div>
              </div>
            ))}
          </div>
        </Section>
      )}
    </div>
  );
}

function ConversationDetail() {
  const { id } = useParams<{ id: string }>();
  const { params, set } = useAdminFilters();
  const [data, setData] = useState<AdminConversationDetail>();
  const [error, setError] = useState('');
  const turnId = params.get('turn');

  useEffect(() => {
    adminAPI.conversation(id).then((d) => {
      setData(d);
      if (!params.get('turn')) {
        const first = d.messages.find((m) => m.turn_id);
        if (first?.turn_id) set({ turn: first.turn_id });
      }
    }).catch((e) => setError(errorText(e)));
  }, [id]); // eslint-disable-line react-hooks/exhaustive-deps

  const openTurn = useCallback((t: string) => set({ turn: t }), [set]);

  if (error) return <div className="p-6 text-[13px] text-red-600">{error}</div>;
  if (!data) return <div className="p-6 text-[13px] text-slate-400">Đang tải…</div>;

  return (
    <div className="flex h-full min-h-0">
      <div className="flex min-w-0 flex-1 flex-col border-r border-slate-200">
        <div className="border-b border-slate-200 bg-white px-6 py-4">
          <Link href="/admin/conversations" className="mb-1 flex items-center gap-1 text-[12px] text-slate-500 hover:text-primary">
            <ArrowLeft size={13} /> Danh sách hội thoại
          </Link>
          <h1 className="truncate text-[16px] font-semibold text-slate-900">{data.title}</h1>
          <p className="text-[12px] text-slate-500">{data.user_email || 'Ẩn danh'} · tạo {fmtDateTime(data.created_at)}</p>
        </div>
        <div className="flex-1 space-y-3 overflow-y-auto bg-slate-50 px-6 py-5">
          {data.messages.map((m) => {
            const isUser = m.role === 'user';
            const selected = m.turn_id && m.turn_id === turnId;
            return (
              <div key={m.id} className={`flex ${isUser ? 'justify-end' : 'justify-start'}`}>
                <button
                  type="button"
                  disabled={!m.turn_id}
                  onClick={() => m.turn_id && openTurn(m.turn_id)}
                  className={`max-w-[80%] rounded-2xl px-4 py-2.5 text-left text-[13px] ${
                    isUser ? 'bg-primary text-white' : 'border bg-white text-slate-800'
                  } ${selected ? 'ring-2 ring-primary ring-offset-2' : ''} ${m.turn_id ? 'cursor-pointer hover:border-primary/40' : 'cursor-default'}`}
                >
                  {isUser ? <p className="whitespace-pre-wrap">{m.content}</p> : <MarkdownRenderer content={m.content} />}
                  {!isUser && (
                    <div className="mt-2 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-2 text-[11px] text-slate-500">
                      {m.turn_id ? (
                        <>
                          <Badge outcome={m.outcome} />
                          <span>{fmtMs(m.latency_ms)}</span>
                          <span>{fmtUsd(m.cost_usd)}</span>
                          {(m.intents || []).map((i) => <span key={i}>{INTENT_LABELS[i] || i}</span>)}
                        </>
                      ) : <span>Không có trace (trước khi bật trang admin)</span>}
                      {m.feedback_rating != null && <span>{m.feedback_rating > 0 ? '👍' : '👎'}</span>}
                    </div>
                  )}
                </button>
              </div>
            );
          })}
        </div>
      </div>
      <aside className="w-[520px] shrink-0 overflow-y-auto bg-white">
        {turnId ? <TracePanel turnId={turnId} onNavigate={openTurn} /> : (
          <div className="p-6 text-[13px] text-slate-400">Bấm vào một câu trả lời của bot để xem trace.</div>
        )}
      </aside>
    </div>
  );
}

export default function ConversationDetailPage() {
  return (
    <Suspense>
      <ConversationDetail />
    </Suspense>
  );
}
