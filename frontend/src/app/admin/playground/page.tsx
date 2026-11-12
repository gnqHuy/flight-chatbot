'use client';

import { useState } from 'react';
import { MessageSquareText, Save, Search } from 'lucide-react';
import { adminAPI, errorText } from '@/services/adminAPI';
import type { PlaygroundRequest, PlaygroundResult, PlaygroundScope } from '@/types/Admin';
import CandidateTable from '@/components/admin/playground/CandidateTable';
import MarkdownRenderer from '@/components/ui/MarkdownRenderer';
import Modal, { AdminButton } from '@/components/admin/Modal';
import Notice from '@/components/admin/Notice';
import { CATEGORY_LABELS, PIPELINE_AIRLINES, fmtInt, fmtMs, fmtUsd } from '@/components/admin/format';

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

const toggle = <T,>(list: T[], item: T) => (list.includes(item) ? list.filter((value) => value !== item) : [...list, item]);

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
  const [success, setSuccess] = useState('');
  const [selectedUrls, setSelectedUrls] = useState<Set<string>>(new Set());
  const [saving, setSaving] = useState(false);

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
    setSuccess('');
    try {
      const next = await adminAPI.playgroundSearch(request(withAnswer));
      setResult(next);
      if (!withAnswer) setSelectedUrls(new Set());
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(null);
    }
  };

  const toggleUrl = (url: string) => {
    const next = new Set(selectedUrls);
    if (next.has(url)) next.delete(url);
    else next.add(url);
    setSelectedUrls(next);
  };

  return (
    <div className="mx-auto max-w-[1280px] space-y-4 p-6">
      <header>
        <h1 className="text-xl font-semibold text-slate-900">Thử truy vấn</h1>
        <p className="text-[13px] text-slate-500">
          Chạy đúng phần truy xuất của chatbot (hybrid → rerank → chọn chunk) với câu hỏi bất kỳ. Câu hỏi đi thẳng vào truy xuất —
          không qua bước tách ý định, nên hãng / phạm vi chọn ở đây thay cho phần chatbot tự đoán.
        </p>
      </header>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          run(false);
        }}
        className="space-y-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm"
      >
        <div className="flex gap-2">
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="vd: Hành lý xách tay của Vietjet được bao nhiêu kg?"
            className="flex-1 rounded-xl border border-slate-200 px-3 py-2 text-[14px] outline-none focus:border-primary"
          />
          <AdminButton type="submit" variant="primary" disabled={!query.trim() || loading !== null}>
            <Search size={14} /> {loading === 'search' ? 'Đang tìm…' : 'Tìm'}
          </AdminButton>
        </div>
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-[13px] text-slate-700">
          <span className="flex items-center gap-2">
            <span className="text-[12px] text-slate-500">Hãng:</span>
            {PIPELINE_AIRLINES.map((code) => (
              <label key={code} className="flex items-center gap-1">
                <input type="checkbox" checked={airlines.includes(code)} onChange={() => setAirlines(toggle(airlines, code))} className="accent-primary" />
                {code}
              </label>
            ))}
          </span>
          <span className="flex items-center gap-2">
            <span className="text-[12px] text-slate-500">Luồng:</span>
            {(['policy', 'promotion'] as Mode[]).map((value) => (
              <label key={value} className="flex items-center gap-1">
                <input type="radio" checked={mode === value} onChange={() => setMode(value)} className="accent-primary" />
                {value === 'policy' ? 'Chính sách' : 'Khuyến mãi'}
              </label>
            ))}
          </span>
          {mode === 'policy' && (
            <label className="flex items-center gap-1.5">
              <span className="text-[12px] text-slate-500">Phạm vi:</span>
              <select value={scope} onChange={(e) => setScope(e.target.value as PlaygroundScope)} className="rounded-lg border border-slate-200 px-2 py-1 text-[13px]">
                {Object.entries(SCOPE_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label className="flex items-center gap-1.5">
            <span className="text-[12px] text-slate-500">top_k:</span>
            <input
              type="number"
              min={1}
              max={30}
              value={topK}
              onChange={(e) => setTopK(e.target.value)}
              placeholder={mode === 'policy' ? '6' : '5'}
              className="w-16 rounded-lg border border-slate-200 px-2 py-1 text-[13px]"
            />
          </label>
        </div>
        {mode === 'policy' && (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[13px] text-slate-700">
            <span className="text-[12px] text-slate-500">Category (không chọn = như chatbot):</span>
            {POLICY_CATEGORIES.map((category) => (
              <label key={category} className="flex items-center gap-1">
                <input type="checkbox" checked={categories.includes(category)} onChange={() => setCategories(toggle(categories, category))} className="accent-primary" />
                {CATEGORY_LABELS[category]}
              </label>
            ))}
          </div>
        )}
      </form>

      <Notice text={error} onClose={() => setError('')} />
      <Notice text={success} tone="success" onClose={() => setSuccess('')} />

      {loading === 'search' && !result && <div className="h-48 animate-pulse rounded-2xl border border-slate-200 bg-white" />}

      {result && (
        <>
          <div className="flex flex-wrap items-center gap-3 text-[12.5px] text-slate-600">
            <span className={`font-semibold ${result.status === 'ok' ? 'text-emerald-700' : result.status === 'error' ? 'text-red-600' : 'text-amber-700'}`}>
              {STATUS_TEXT[result.status]}
            </span>
            <span>{result.candidates.length} ứng viên · {result.candidates.filter((c) => c.used).length} được dùng</span>
            <span>Phạm vi lọc: {result.scope || 'không'}</span>
            <span>Truy xuất: {fmtMs(result.retrieval_ms)}</span>
            <span className="ml-auto flex gap-2">
              <AdminButton disabled={loading !== null} onClick={() => run(true)}>
                <MessageSquareText size={14} /> {loading === 'answer' ? 'Đang soạn…' : 'Xem câu trả lời'}
              </AdminButton>
              <SaveEvalButton result={result} selectedUrls={selectedUrls} saving={saving} setSaving={setSaving} onSaved={setSuccess} onError={setError} />
            </span>
          </div>

          <CandidateTable candidates={result.candidates} selectedUrls={selectedUrls} onToggleUrl={toggleUrl} />

          <div className="grid gap-4 lg:grid-cols-2">
            <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
              <h3 className="mb-2 text-[13px] font-semibold text-slate-700">Context gửi LLM ({fmtInt(result.context.length)} ký tự)</h3>
              <pre className="max-h-[520px] overflow-auto rounded-xl bg-slate-50 p-3 text-[12px] leading-relaxed whitespace-pre-wrap text-slate-800">
                {result.context}
              </pre>
            </section>
            <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
              <h3 className="mb-2 text-[13px] font-semibold text-slate-700">Câu trả lời</h3>
              {result.answer ? (
                <>
                  <div className="text-[13.5px]">
                    <MarkdownRenderer content={result.answer.text} />
                  </div>
                  <p className="mt-3 border-t border-slate-100 pt-2 text-[12px] text-slate-500">
                    {result.answer.model} · {fmtInt(result.answer.tokens_in)} token vào / {fmtInt(result.answer.tokens_out)} ra ·{' '}
                    {fmtUsd(result.answer.cost_usd)} · {fmtMs(result.answer.latency_ms)}
                  </p>
                </>
              ) : (
                <p className="text-[13px] text-slate-400">Bấm “Xem câu trả lời” để LLM của chatbot soạn trả lời trên đúng context này.</p>
              )}
            </section>
          </div>
        </>
      )}
    </div>
  );
}

type SaveProps = {
  result: PlaygroundResult;
  selectedUrls: Set<string>;
  saving: boolean;
  setSaving: (value: boolean) => void;
  onSaved: (message: string) => void;
  onError: (message: string) => void;
};

/** Lưu câu hỏi + URL đã tick là "đúng" thành eval case (source = playground). */
function SaveEvalButton({ result, selectedUrls, saving, setSaving, onSaved, onError }: SaveProps) {
  const [open, setOpen] = useState(false);
  const [reference, setReference] = useState('');
  const urls = [...selectedUrls];

  const save = async () => {
    setSaving(true);
    try {
      await adminAPI.createEvalCase({
        question: result.query,
        airline: result.airlines.length === 1 ? result.airlines[0] : null,
        category: result.categories.length === 1 ? result.categories[0] : null,
        expected_urls: urls,
        reference_answer: reference.trim() || null,
      });
      setOpen(false);
      setReference('');
      onSaved(`Đã lưu eval case với ${urls.length} URL đúng.`);
    } catch (e) {
      onError(errorText(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <AdminButton disabled={!urls.length} title={urls.length ? '' : 'Tick cột "URL đúng" ở bảng trước'} onClick={() => setOpen(true)}>
        <Save size={14} /> Lưu thành eval case{urls.length ? ` (${urls.length})` : ''}
      </AdminButton>
      <Modal
        open={open}
        title="Lưu thành eval case"
        onClose={() => setOpen(false)}
        footer={
          <>
            <AdminButton onClick={() => setOpen(false)}>Huỷ</AdminButton>
            <AdminButton variant="primary" disabled={saving} onClick={save}>
              {saving ? 'Đang lưu…' : 'Lưu'}
            </AdminButton>
          </>
        }
      >
        <div className="space-y-3 text-[13px]">
          <p>
            <span className="text-slate-500">Câu hỏi:</span> {result.query}
          </p>
          <div>
            <p className="text-slate-500">URL chứa đáp án đúng:</p>
            <ul className="list-disc pl-5 text-[12px] break-all">
              {urls.map((url) => (
                <li key={url}>{url}</li>
              ))}
            </ul>
          </div>
          <label className="block">
            <span className="text-slate-500">Câu trả lời mẫu (tuỳ chọn — dùng cho chấm điểm bằng LLM):</span>
            <textarea
              value={reference}
              onChange={(e) => setReference(e.target.value)}
              rows={4}
              placeholder={result.answer?.text.slice(0, 200)}
              className="mt-1 w-full rounded-lg border border-slate-200 p-2 text-[13px] outline-none focus:border-primary"
            />
          </label>
        </div>
      </Modal>
    </>
  );
}
