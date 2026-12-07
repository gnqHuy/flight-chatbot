'use client';
/** Bảng ứng viên truy xuất trên trang Thử truy vấn. */

import { Fragment, useState } from 'react';
import Link from 'next/link';
import { ChevronDown, ChevronRight, ExternalLink } from 'lucide-react';
import type { PlaygroundCandidate } from '@/types/Admin';
import { Tag } from '../StatusBadge';
import { CATEGORY_LABELS } from '../format';

const COLUMNS = 7;
const SNIPPET_CHARS = 180;

/** Sắp như chatbot chọn: điểm rerank giảm dần; luồng khuyến mãi (không rerank) → theo điểm hybrid. */
export function sortCandidates(candidates: PlaygroundCandidate[]): PlaygroundCandidate[] {
  return [...candidates].sort((a, b) => (b.rerank ?? -Infinity) - (a.rerank ?? -Infinity) || b.hybrid - a.hybrid);
}

/** Điểm làm tròn 3 chữ số, không có thì "—". */
const score = (value: number | null) => (value == null ? '—' : value.toFixed(3));

type Props = {
  candidates: PlaygroundCandidate[];
};

/** Mọi ứng viên của 1 lần truy xuất: dòng xanh = chunk được đưa vào context cho LLM. */
export default function CandidateTable({ candidates }: Props) {
  const [open, setOpen] = useState<string | null>(null);
  const rows = sortCandidates(candidates);
  return (
    <div className="border-border bg-card overflow-x-auto rounded-2xl border shadow-sm">
      <table className="w-full text-left text-[12.5px]">
        <thead className="border-border bg-muted/60 text-muted-foreground border-b text-[11.5px] uppercase tracking-wider">
          <tr>
            <th className="w-8 px-2 py-2.5" />
            <th className="px-2 py-2.5 font-semibold">#</th>
            <th className="px-2 py-2.5 text-right font-semibold">Rerank</th>
            <th className="px-2 py-2.5 text-right font-semibold">Hybrid</th>
            <th className="px-2 py-2.5 font-semibold">Hãng</th>
            <th className="px-2 py-2.5 font-semibold">Trang › mục</th>
            <th className="px-2 py-2.5 font-semibold">Nội dung</th>
          </tr>
        </thead>
        <tbody className="divide-border/50 divide-y">
          {!rows.length && (
            <tr>
              <td colSpan={COLUMNS} className="text-muted-foreground px-4 py-8 text-center">
                Không có ứng viên nào
              </td>
            </tr>
          )}
          {rows.map((candidate, index) => {
            const expanded = open === candidate.chunk_id;
            return (
              <Fragment key={candidate.chunk_id}>
                <tr className={`transition-colors ${candidate.used ? 'bg-secondary/70' : 'hover:bg-muted/40'}`}>
                  <td className="px-2 py-2">
                    <button
                      onClick={() => setOpen(expanded ? null : candidate.chunk_id)}
                      className="text-muted-foreground hover:text-foreground"
                      aria-label={expanded ? 'Thu gọn' : 'Mở rộng'}
                    >
                      {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                    </button>
                  </td>
                  <td className="text-muted-foreground px-2 py-2 font-mono tabular-nums">
                    {index + 1}
                    {candidate.used && (
                      <span className="ml-1 font-sans">
                        <Tag tone="violet">dùng</Tag>
                      </span>
                    )}
                  </td>
                  <td className="text-foreground px-2 py-2 text-right font-mono font-semibold tabular-nums">{score(candidate.rerank)}</td>
                  <td className="text-muted-foreground px-2 py-2 text-right font-mono tabular-nums">{score(candidate.hybrid)}</td>
                  <td className="text-foreground px-2 py-2 font-medium">{candidate.airline}</td>
                  <td className="max-w-[240px] px-2 py-2">
                    <p className="text-foreground truncate font-medium" title={candidate.title || ''}>
                      {candidate.title || '—'}
                    </p>
                    <p className="text-muted-foreground truncate text-[11.5px]" title={candidate.section || ''}>
                      {candidate.section || '—'} · {CATEGORY_LABELS[candidate.category || ''] || candidate.category}
                    </p>
                  </td>
                  <td className="text-foreground/90 max-w-[420px] px-2 py-2">
                    {candidate.text.length > SNIPPET_CHARS ? `${candidate.text.slice(0, SNIPPET_CHARS)}…` : candidate.text}
                  </td>
                </tr>
                {expanded && (
                  <tr className="bg-muted/40">
                    <td />
                    <td colSpan={COLUMNS - 1} className="space-y-2 px-2 py-3">
                      <p className="text-muted-foreground text-[11.5px] font-medium">Chunk ({candidate.text.length} ký tự)</p>
                      <p className="text-foreground whitespace-pre-wrap">{candidate.text}</p>
                      {candidate.parent_text && candidate.parent_text !== candidate.text && (
                        <>
                          <p className="text-muted-foreground text-[11.5px] font-medium">
                            Đoạn cha — chatbot đưa đoạn này cho LLM ({candidate.parent_text.length} ký tự)
                          </p>
                          <p className="text-foreground/90 whitespace-pre-wrap">{candidate.parent_text}</p>
                        </>
                      )}
                      <p className="text-muted-foreground flex flex-wrap items-center gap-3 text-[11.5px]">
                        {candidate.url && (
                          <a href={candidate.url} target="_blank" rel="noreferrer" className="text-primary inline-flex items-center gap-1 hover:underline">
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
