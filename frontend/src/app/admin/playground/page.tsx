'use client';
/** Trang admin Thử truy vấn: chạy truy xuất như chatbot và (tuỳ chọn) soạn câu trả lời. */

import { useState } from 'react';
import { MessageSquareText, Search } from 'lucide-react';
import { adminAPI, errorText } from '@/services/adminAPI';
import type { PlaygroundRequest, PlaygroundResult, PlaygroundScope } from '@/types/Admin';
import CandidateTable from '@/components/admin/playground/CandidateTable';
import MarkdownRenderer from '@/components/ui/MarkdownRenderer';
import { AdminButton } from '@/components/admin/Modal';
import Notice from '@/components/admin/Notice';
import { CATEGORY_LABELS, PIPELINE_AIRLINES, fmtInt, fmtMs, fmtUsd } from '@/components/admin/format';
import CustomSelect from '@/components/ui/CustomSelect';

// = rag/kb_search.POLICY_CATEGORIES — loại node chính sách tìm khi admin không chọn
const POLICY_CATEGORIES = ['policy', 'service', 'travel_tip', 'notice', 'loyalty', 'airport_guide'];
const SCOPE_LABELS: Record<PlaygroundScope, string> = {
  auto: 'Tự đoán (như chatbot)',
  none: 'Không lọc',
  domestic: 'Nội địa',
  international: 'Quốc tế',
};
type Mode = 'policy' | 'promotion';
const STATUS_TEXT: Record<string, string> = { ok: 'Tìm thấy', not_found: 'Không tìm thấy', error: 'Lỗi truy xuất' };

/** Thêm phần tử nếu chưa có, bỏ nếu đã có. */
const toggle = <T,>(list: T[], item: T) => (list.includes(item) ? list.filter((value) => value !== item) : [...list, item]);

/** Form câu hỏi, hãng, loại trang, phạm vi; hiện context, ứng viên và câu trả lời. */
export default function PlaygroundPage() {
  const [query, setQuery] = useState('');
  const [airlines, setAirlines] = useState<string[]>([]);
  const [mode, setMode] = useState<Mode>('policy');
  const [categories, setCategories] = useState<string[]>([]);
  const [scope, setScope] = useState<PlaygroundScope>('auto');
  const [topK, setTopK] = useState('');
  const [result, setResult] = useState<PlaygroundResult | null>(null);
  const [loading, setLoading] = useState<'search' | 'answer' | null>(null);
  const [error, setError] = useState('');

  const request = (withAnswer: boolean): PlaygroundRequest => ({
    query: query.trim(),
    airlines,
    categories: mode === 'promotion' ? ['promotion'] : categories,
    scope,
    top_k: topK ? Number(topK) : undefined,
    with_answer: withAnswer,
  });

  const run = async (withAnswer: boolean) => {
    if (!query.trim()) return;
    if (withAnswer && !window.confirm('Gọi LLM của chatbot để soạn câu trả lời (tốn token)?')) return;
    setLoading(withAnswer ? 'answer' : 'search');
    setError('');
    try {
      const next = await adminAPI.playgroundSearch(request(withAnswer));
      setResult(next);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(null);
    }
  };

  return (
    <div className="mx-auto max-w-[1280px] space-y-5 p-4 sm:p-6">
      <header>
        <h1 className="text-foreground text-xl font-semibold tracking-tight">Thử truy vấn</h1>
        <p className="text-muted-foreground mt-0.5 text-[13px]">
          Chạy đúng phần truy xuất của chatbot (hybrid → rerank → chọn chunk) với câu hỏi bất kỳ. Câu hỏi đi thẳng vào truy xuất —
          không qua bước tách ý định, nên hãng / phạm vi chọn ở đây thay cho phần chatbot tự đoán.
        </p>
      </header>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          run(false);
        }}
        className="border-border bg-card space-y-3.5 rounded-2xl border p-4 shadow-sm"
      >
        <div className="flex gap-2">
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="vd: Hành lý xách tay của Vietjet được bao nhiêu kg?"
            className="border-border bg-card text-foreground placeholder:text-muted-foreground focus:border-primary focus:ring-ring/20 flex-1 rounded-xl border px-3.5 py-2 text-[14px] shadow-2xs outline-none focus:ring-2"
          />
          <AdminButton type="submit" variant="primary" disabled={!query.trim() || loading !== null}>
            <Search size={14} /> {loading === 'search' ? 'Đang tìm…' : 'Tìm'}
          </AdminButton>
        </div>
        <div className="text-foreground flex flex-wrap items-center gap-x-5 gap-y-2 text-[13px]">
          <span className="flex items-center gap-2">
            <span className="text-muted-foreground text-[12px] font-medium">Hãng:</span>
            {PIPELINE_AIRLINES.map((code) => (
              <label key={code} className="flex cursor-pointer items-center gap-1">
                <input type="checkbox" checked={airlines.includes(code)} onChange={() => setAirlines(toggle(airlines, code))} className="accent-primary" />
                {code}
              </label>
            ))}
          </span>
          <span className="flex items-center gap-2">
            <span className="text-muted-foreground text-[12px] font-medium">Luồng:</span>
            {(['policy', 'promotion'] as Mode[]).map((value) => (
              <label key={value} className="flex cursor-pointer items-center gap-1">
                <input type="radio" checked={mode === value} onChange={() => setMode(value)} className="accent-primary" />
                {value === 'policy' ? 'Chính sách' : 'Khuyến mãi'}
              </label>
            ))}
          </span>
          {mode === 'policy' && (
            <div className="flex items-center gap-1.5">
              <span className="text-muted-foreground text-[12px] font-medium">Phạm vi:</span>
              <CustomSelect<PlaygroundScope>
                value={scope}
                onChange={(val) => setScope(val)}
                options={Object.entries(SCOPE_LABELS).map(([value, label]) => ({
                  value: value as PlaygroundScope,
                  label,
                }))}
                ariaLabel="Phạm vi chính sách"
                rounded="xl"
              />
            </div>
          )}
          <label className="flex items-center gap-1.5">
            <span className="text-muted-foreground text-[12px] font-medium">top_k:</span>
            <input
              type="number"
              min={1}
              max={30}
              value={topK}
              onChange={(e) => setTopK(e.target.value)}
              placeholder={mode === 'policy' ? '6' : '5'}
              className="border-border bg-card text-foreground focus:border-primary focus:ring-ring/20 w-16 rounded-xl border px-2.5 py-1 text-[13px] tabular-nums outline-none focus:ring-2"
            />
          </label>
        </div>
        {mode === 'policy' && (
          <div className="text-foreground flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[13px]">
            <span className="text-muted-foreground text-[12px] font-medium">Category (không chọn = như chatbot):</span>
            {POLICY_CATEGORIES.map((category) => (
              <label key={category} className="flex cursor-pointer items-center gap-1">
                <input type="checkbox" checked={categories.includes(category)} onChange={() => setCategories(toggle(categories, category))} className="accent-primary" />
                {CATEGORY_LABELS[category]}
              </label>
            ))}
          </div>
        )}
      </form>

      <Notice text={error} onClose={() => setError('')} />

      {loading === 'search' && !result && <div className="border-border bg-card h-48 animate-pulse rounded-2xl border" />}

      {result && (
        <>
          <div className="text-muted-foreground flex flex-wrap items-center gap-3 text-[12.5px] tabular-nums">
            <span
              className={`font-semibold ${
                result.status === 'ok' ? 'text-primary' : result.status === 'error' ? 'text-destructive' : 'text-accent'
              }`}
            >
              {STATUS_TEXT[result.status]}
            </span>
            <span>
              {result.candidates.length} ứng viên · {result.candidates.filter((c) => c.used).length} được dùng
            </span>
            <span>Phạm vi lọc: {result.scope || 'không'}</span>
            <span>Truy xuất: {fmtMs(result.retrieval_ms)}</span>
            <span className="ml-auto flex gap-2">
              <AdminButton disabled={loading !== null} onClick={() => run(true)}>
                <MessageSquareText size={14} /> {loading === 'answer' ? 'Đang soạn…' : 'Xem câu trả lời'}
              </AdminButton>
            </span>
          </div>

          <CandidateTable candidates={result.candidates} />

          <div className="grid gap-4 lg:grid-cols-2">
            <section className="border-border bg-card rounded-2xl border p-4 shadow-sm">
              <h3 className="text-foreground mb-2 text-[13px] font-semibold">
                Context gửi LLM (<span className="tabular-nums">{fmtInt(result.context.length)}</span> ký tự)
              </h3>
              <pre className="bg-muted/60 text-foreground max-h-[520px] overflow-auto rounded-xl p-3 font-mono text-[12px] leading-relaxed whitespace-pre-wrap">
                {result.context}
              </pre>
            </section>
            <section className="border-border bg-card rounded-2xl border p-4 shadow-sm">
              <h3 className="text-foreground mb-2 text-[13px] font-semibold">Câu trả lời</h3>
              {result.answer ? (
                <>
                  <div className="text-[13.5px]">
                    <MarkdownRenderer content={result.answer.text} />
                  </div>
                  <p className="border-border/60 text-muted-foreground mt-3 border-t pt-2 font-mono text-[12px] tabular-nums">
                    {result.answer.model} · {fmtInt(result.answer.tokens_in)} token vào / {fmtInt(result.answer.tokens_out)} ra ·{' '}
                    {fmtUsd(result.answer.cost_usd)} · {fmtMs(result.answer.latency_ms)}
                  </p>
                </>
              ) : (
                <p className="text-muted-foreground text-[13px]">
                  Bấm “Xem câu trả lời” để LLM của chatbot soạn trả lời trên đúng context này.
                </p>
              )}
            </section>
          </div>
        </>
      )}
    </div>
  );
}
