'use client';

import { Fragment, useState } from 'react';
import Link from 'next/link';
import { ChevronDown, ChevronRight, ExternalLink } from 'lucide-react';
import type { PlaygroundCandidate } from '@/types/Admin';
import { Tag } from '../StatusBadge';
import { CATEGORY_LABELS } from '../format';

const COLUMNS = 8;
const SNIPPET_CHARS = 180;

/** Sắp như chatbot chọn: điểm rerank giảm dần; luồng khuyến mãi (không rerank) → theo điểm hybrid. */
export function sortCandidates(candidates: PlaygroundCandidate[]): PlaygroundCandidate[] {
  return [...candidates].sort((a, b) => (b.rerank ?? -Infinity) - (a.rerank ?? -Infinity) || b.hybrid - a.hybrid);
}

const score = (value: number | null) => (value == null ? '—' : value.toFixed(3));

type Props = {
  candidates: PlaygroundCandidate[];
  /** URL đã tick "đúng" (để lưu eval case) */
  selectedUrls: Set<string>;
  onToggleUrl: (url: string) => void;
};

/** Mọi ứng viên của 1 lần truy xuất: dòng xanh = chunk được đưa vào context cho LLM. */
export default function CandidateTable({ candidates, selectedUrls, onToggleUrl }: Props) {
  const [open, setOpen] = useState<string | null>(null);
  const rows = sortCandidates(candidates);
  return (
    <div className="overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm">
      <table className="w-full text-left text-[12.5px]">
        <thead className="bg-slate-50 text-[11.5px] text-slate-500">
          <tr>
            <th className="w-8 px-2 py-2" />
            <th className="px-2 py-2 font-medium">#</th>
            <th className="px-2 py-2 text-right font-medium">Rerank</th>
            <th className="px-2 py-2 text-right font-medium">Hybrid</th>
            <th className="px-2 py-2 font-medium">Hãng</th>
            <th className="px-2 py-2 font-medium">Trang › mục</th>
            <th className="px-2 py-2 font-medium">Nội dung</th>
            <th className="px-2 py-2 font-medium" title="Tick URL chứa đáp án đúng để lưu eval case">
              URL đúng
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {!rows.length && (
            <tr>
              <td colSpan={COLUMNS} className="px-4 py-8 text-center text-slate-400">
                Không có ứng viên nào
              </td>
            </tr>
          )}
          {rows.map((candidate, index) => {
            const expanded = open === candidate.chunk_id;
            return (
              <Fragment key={candidate.chunk_id}>
                <tr className={candidate.used ? 'bg-emerald-50/70' : 'hover:bg-slate-50'}>
                  <td className="px-2 py-2">
                    <button
                      onClick={() => setOpen(expanded ? null : candidate.chunk_id)}
                      className="text-slate-400 hover:text-slate-700"
                      aria-label={expanded ? 'Thu gọn' : 'Mở rộng'}
                    >
                      {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                    </button>
                  </td>
                  <td className="px-2 py-2 text-slate-500 tabular-nums">
                    {index + 1}
                    {candidate.used && (
                      <span className="ml-1">
                        <Tag tone="violet">dùng</Tag>
                      </span>
                    )}
                  </td>
                  <td className="px-2 py-2 text-right font-semibold tabular-nums">{score(candidate.rerank)}</td>
                  <td className="px-2 py-2 text-right text-slate-500 tabular-nums">{score(candidate.hybrid)}</td>
                  <td className="px-2 py-2">{candidate.airline}</td>
                  <td className="max-w-[240px] px-2 py-2">
                    <p className="truncate font-medium text-slate-700" title={candidate.title || ''}>
                      {candidate.title || '—'}
                    </p>
                    <p className="truncate text-[11.5px] text-slate-500" title={candidate.section || ''}>
                      {candidate.section || '—'} · {CATEGORY_LABELS[candidate.category || ''] || candidate.category}
                    </p>
                  </td>
                  <td className="max-w-[420px] px-2 py-2 text-slate-700">
                    {candidate.text.length > SNIPPET_CHARS ? `${candidate.text.slice(0, SNIPPET_CHARS)}…` : candidate.text}
                  </td>
                  <td className="px-2 py-2 text-center">
                    {candidate.url && (
                      <input
                        type="checkbox"
                        checked={selectedUrls.has(candidate.url)}
                        onChange={() => onToggleUrl(candidate.url!)}
                        className="accent-primary"
                        aria-label="URL đúng"
                      />
                    )}
                  </td>
                </tr>
                {expanded && (
                  <tr className="bg-slate-50/60">
                    <td />
                    <td colSpan={COLUMNS - 1} className="space-y-2 px-2 py-3">
                      <p className="text-[11.5px] font-medium text-slate-500">Chunk ({candidate.text.length} ký tự)</p>
                      <p className="whitespace-pre-wrap text-slate-800">{candidate.text}</p>
                      {candidate.parent_text && candidate.parent_text !== candidate.text && (
                        <>
                          <p className="text-[11.5px] font-medium text-slate-500">
                            Đoạn cha — chatbot đưa đoạn này cho LLM ({candidate.parent_text.length} ký tự)
                          </p>
                          <p className="whitespace-pre-wrap text-slate-700">{candidate.parent_text}</p>
                        </>
                      )}
                      <p className="flex flex-wrap items-center gap-3 text-[11.5px] text-slate-500">
                        {candidate.url && (
                          <a href={candidate.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-primary hover:underline">
                            {candidate.url} <ExternalLink size={11} />
                          </a>
                        )}
                        {candidate.url_id != null && (
                          <Link href={`/admin/kb/urls/${candidate.url_id}`} className="text-primary hover:underline">
                            trace URL #{candidate.url_id}
                          </Link>
                        )}
                        <span className="font-mono">{candidate.chunk_id}</span>
                      </p>
                    </td>
                  </tr>
                )}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
