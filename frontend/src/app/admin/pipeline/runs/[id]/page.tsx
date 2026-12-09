'use client';
/** Trang admin chi tiết một lần chạy pipeline: thông tin, số liệu từng bước, log trực tiếp. */

import { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { ArrowLeft, XCircle } from 'lucide-react';
import { adminAPI, errorText } from '@/services/adminAPI';
import type { PipelineEvent, RunDetail } from '@/types/Admin';
import EventLog from '@/components/admin/pipeline/EventLog';
import { describeRun } from '@/components/admin/pipeline/RunsTable';
import Notice from '@/components/admin/Notice';
import ProgressBar from '@/components/admin/ProgressBar';
import StatusBadge from '@/components/admin/StatusBadge';
import { AdminButton } from '@/components/admin/Modal';
import { usePolling } from '@/components/admin/useAsync';
import {
  ACTIVE_RUN_STATUSES,
  PROMO_METRIC_LABELS,
  PROMO_URL_GROUP_LABELS,
  RUN_STATUS_STYLE,
  STAGE_LABELS,
  fmtDateTime,
  fmtDuration,
  fmtInt,
  fmtUsd,
} from '@/components/admin/format';

const POLL_MS = 2500;             // run đang chờ / chạy → hỏi run + log mới 2,5 s/lần; xong thì thôi
const EVENTS_PAGE = 500;          // = limit mỗi lần đọc log; đủ trang → đọc tiếp ngay

/** Tải lần chạy và log mới theo chu kỳ khi còn đang chạy; nút huỷ. */
export default function RunDetailPage() {
  const { id } = useParams<{ id: string }>();
  const [run, setRun] = useState<RunDetail>();
  const [events, setEvents] = useState<PipelineEvent[]>([]);
  const [error, setError] = useState('');
  const lastEventId = useRef(0);

  /** Đọc log mới (sau lastEventId), đọc tiếp tới khi hết. */
  const fetchNewEvents = useCallback(async () => {
    for (;;) {
      const page = await adminAPI.runEvents(id, lastEventId.current, EVENTS_PAGE);
      if (!page.items.length) return;
      lastEventId.current = page.last_id;
      setEvents((previous) => [...previous, ...page.items]);
      if (page.items.length < EVENTS_PAGE) return;
    }
  }, [id]);

  const refresh = useCallback(async () => {
    try {
      setRun(await adminAPI.run(id));
      await fetchNewEvents();          // sau khi đọc run: run vừa xong vẫn lấy được log cuối
      setError('');
    } catch (e) {
      setError(errorText(e));
    }
  }, [id, fetchNewEvents]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const active = !!run && ACTIVE_RUN_STATUSES.includes(run.status);
  usePolling(refresh, POLL_MS, active);

  const cancel = async () => {
    if (!run || !window.confirm('Huỷ lần chạy này? (đang chạy: dừng sau lô hiện tại, phần đã xong được giữ)')) return;
    try {
      await adminAPI.cancelRun(run.id);
      refresh();
    } catch (e) {
      setError(errorText(e));
    }
  };

  return (
    <div className="mx-auto max-w-[1200px] space-y-4 p-4 sm:p-6">
      <Link href="/admin/pipeline" className="text-muted-foreground hover:text-foreground inline-flex items-center gap-1 text-[13px] font-medium transition-colors">
        <ArrowLeft size={14} /> Pipeline
      </Link>
      <Notice text={error} />

      {!run ? (
        !error && <div className="border-border bg-card h-40 animate-pulse rounded-2xl border" />
      ) : (
        <>
          <header className="flex flex-wrap items-center gap-3">
            <h1 className="text-foreground font-mono text-lg font-semibold">{run.id.slice(0, 8)}</h1>
            <StatusBadge value={run.status} styles={RUN_STATUS_STYLE} />
            <span className="text-muted-foreground text-[13px]">{describeRun(run)}</span>
            {active && (
              <AdminButton variant="danger" className="ml-auto" disabled={run.cancel_requested} onClick={cancel}>
                <XCircle size={14} /> {run.cancel_requested ? 'Đã yêu cầu huỷ…' : 'Huỷ'}
              </AdminButton>
            )}
          </header>

          {run.status === 'running' && (
            <div className="border-border bg-card rounded-2xl border p-4 shadow-sm">
              <ProgressBar progress={run.progress} />
            </div>
          )}

          <div className="grid gap-4 lg:grid-cols-2">
            <InfoCard run={run} />
            <StageStats stats={run.stage_stats} />
          </div>

          <PromoUrls reports={run.stage_stats?.promo as PromoReports | undefined} />

          {run.error_message && (
            <pre className="border-destructive/30 bg-destructive/10 text-destructive max-h-64 overflow-auto rounded-2xl border p-4 font-mono text-[12px] whitespace-pre-wrap">
              {run.error_message}
            </pre>
          )}

          <EventLog events={events} live={active} />
        </>
      )}
    </div>
  );
}

/** Bảng thông tin lần chạy: người chạy, thời gian, tham số, token, chi phí. */
function InfoCard({ run }: { run: RunDetail }) {
  const params = run.params;
  const rows: [string, React.ReactNode][] = [
    ['Người chạy', run.requester?.email || (params?.source === 'cli' || !params ? 'CLI (terminal)' : '—')],
    ['Xếp hàng lúc', fmtDateTime(run.queued_at)],
    // started_at được ghi = lúc xếp hàng (runs.enqueue), worker ghi lại khi nhận run → run còn chờ chưa thật sự bắt đầu
    ['Bắt đầu', run.status === 'queued' ? '—' : fmtDateTime(run.started_at)],
    ['Kết thúc', fmtDateTime(run.finished_at)],
    ['Thời lượng', run.status === 'queued' ? '—' : fmtDuration(run.started_at, run.finished_at)],
    ['Token LLM / chi phí', `${fmtInt(run.llm_tokens_used)} / ${fmtUsd(run.llm_cost_usd)}`],
    ['URL tải / nạp', `${fmtInt(run.urls_crawled)} / ${fmtInt(run.urls_ingested)}`],
  ];
  if (params) {
    rows.push(
      ['Hãng', params.airlines.join(', ')],
      ['Category', params.categories?.join(', ') || 'mặc định'],
      ['URL', params.url_ids?.join(', ') || 'tất cả'],
      ['force / include_review', `${params.force ? 'có' : 'không'} / ${params.include_review ? 'có' : 'không'}`],
    );
  }
  return (
    <section className="border-border bg-card rounded-2xl border p-4 shadow-sm">
      <h3 className="text-foreground mb-2 text-[13px] font-semibold">Thông tin</h3>
      <dl className="grid grid-cols-[160px_1fr] gap-y-1.5 text-[13px]">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="text-foreground min-w-0 break-words tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

/** stage_stats: bước → {chỉ số: số}. Giá trị không phải số (vd thống kê promo theo hãng) in dạng JSON. */
function StageStats({ stats }: { stats: RunDetail['stage_stats'] }) {
  const stages = Object.entries(stats || {});
  return (
    <section className="border-border bg-card rounded-2xl border p-4 shadow-sm">
      <h3 className="text-foreground mb-2 text-[13px] font-semibold">Kết quả từng bước</h3>
      {!stages.length ? (
        <p className="text-muted-foreground text-[13px]">Chưa có bước nào xong</p>
      ) : (
        <div className="space-y-2.5">
          {stages.map(([stage, values]) =>
            stage === 'promo' ? (
              <PromoStats key={stage} reports={values as Record<string, Record<string, unknown>>} />
            ) : (
              <div key={stage}>
                <p className="text-muted-foreground text-[12px] font-medium">{STAGE_LABELS[stage] || stage}</p>
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {Object.entries(values || {}).map(([key, value]) => (
                    <span key={key} className="bg-muted text-foreground rounded-md px-2 py-0.5 text-[12px]">
                      {key}: <b className="font-mono tabular-nums">{typeof value === 'number' ? fmtInt(value) : JSON.stringify(value)}</b>
                    </span>
                  ))}
                </div>
              </div>
            ),
          )}
        </div>
      )}
    </section>
  );
}

type PromoUrlEntry = { id: number; url: string; title: string };
type PromoReports = Record<string, { urls?: Record<string, PromoUrlEntry[]> }>;

/** Danh sách URL mới / bật lại / đổi nội dung / bị tắt của lượt đồng bộ khuyến mãi (run cũ trước 08/12/2026 không
 *  có trường urls → không hiện). Tiêu đề mở trang chi tiết URL, "↗" mở trang gốc. */
function PromoUrls({ reports }: { reports?: PromoReports }) {
  const rows = Object.entries(reports || {}).flatMap(([code, report]) =>
    Object.keys(PROMO_URL_GROUP_LABELS).flatMap((group) =>
      (report.urls?.[group] || []).map((entry) => ({ code, group, entry })),
    ),
  );
  if (!reports || !Object.values(reports).some((report) => report.urls)) return null;
  return (
    <section className="border-border bg-card rounded-2xl border p-4 shadow-sm">
      <h3 className="text-foreground mb-2 text-[13px] font-semibold">URL khuyến mãi trong lượt này ({rows.length})</h3>
      {!rows.length ? (
        <p className="text-muted-foreground text-[13px]">Không có bài mới, đổi nội dung hay bị tắt — mọi bài giữ nguyên.</p>
      ) : (
        <table className="w-full text-[13px]">
          <thead>
            <tr className="text-muted-foreground text-left text-[12px]">
              <th className="w-14 pb-1.5 font-medium">Hãng</th>
              <th className="w-32 pb-1.5 font-medium">Nhóm</th>
              <th className="pb-1.5 font-medium">Bài</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ code, group, entry }) => (
              <tr key={`${group}-${entry.id}`} className="border-border border-t">
                <td className="py-1.5 font-mono">{code}</td>
                <td className="py-1.5">{PROMO_URL_GROUP_LABELS[group]}</td>
                <td className="py-1.5">
                  <Link href={`/admin/kb/urls/${entry.id}`} className="text-foreground hover:underline">
                    {entry.title || entry.url}
                  </Link>{' '}
                  <a href={entry.url} target="_blank" rel="noreferrer" className="text-primary text-[12px] hover:underline" title={entry.url}>
                    ↗
                  </a>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

/** Luồng khuyến mãi: mỗi hãng 1 dòng chỉ số (PROMO_METRIC_LABELS) + lý do loại + lỗi trang danh sách. */
function PromoStats({ reports }: { reports: Record<string, Record<string, unknown>> }) {
  return (
    <div>
      <p className="text-muted-foreground text-[12px] font-medium">{STAGE_LABELS.promo}</p>
      {Object.entries(reports || {}).map(([code, report]) => {
        const excluded = (report.excluded || {}) as Record<string, number>;
        const errors = (report.errors || []) as string[];
        return (
          <div key={code} className="pt-1.5">
            <div className="flex flex-wrap items-center gap-1.5">
              <b className="text-foreground text-[12px]">{code}</b>
              {Object.entries(PROMO_METRIC_LABELS).map(([key, label]) =>
                typeof report[key] === 'number' ? (
                  <span key={key} className="bg-muted text-foreground rounded-md px-2 py-0.5 text-[12px]">
                    {label}: <b className="font-mono tabular-nums">{fmtInt(report[key] as number)}</b>
                  </span>
                ) : null,
              )}
            </div>
            {Object.keys(excluded).length > 0 && (
              <p className="text-muted-foreground pt-1 text-[12px] tabular-nums">
                Loại: {Object.entries(excluded).map(([reason, count]) => `${reason} ${count}`).join(' · ')}
              </p>
            )}
            {errors.map((error) => (
              <p key={error} className="text-accent pt-1 text-[12px]">
                Trang danh sách lỗi (không tắt bài nào): {error}
              </p>
            ))}
          </div>
        );
      })}
    </div>
  );
}
