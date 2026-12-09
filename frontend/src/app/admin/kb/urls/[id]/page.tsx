'use client';
/** Trang admin chi tiết một URL của kho tri thức: dữ liệu từng bước pipeline và các thao tác tay. */

import { useCallback, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { ArrowLeft, Check, ExternalLink, Lock, LockOpen, PencilLine, Power, RotateCcw } from 'lucide-react';
import { adminAPI, errorText, runConflictOf } from '@/services/adminAPI';
import type { KbChunkRow, RerunStage, RunConflict, RunSummary, UrlTrace } from '@/types/Admin';
import ManualTextModal from '@/components/admin/kb/ManualTextModal';
import Notice, { RunConflictNotice } from '@/components/admin/Notice';
import StatusBadge, { Tag } from '@/components/admin/StatusBadge';
import Tabs from '@/components/admin/Tabs';
import { AdminButton } from '@/components/admin/Modal';
import { useAsync } from '@/components/admin/useAsync';
import {
  CATEGORY_LABELS,
  STAGE_LABELS,
  STAGING_STATUS_STYLE,
  fmtDateTime,
  fmtInt,
  reviewReasonLabel,
  workerLaunchText,
} from '@/components/admin/format';
import CustomSelect from '@/components/ui/CustomSelect';
import { notify } from '@/lib/notify';

const SHORT_CHUNK_CHARS = 100;      // chunk ngắn hơn thường là mảnh tiêu đề / nhãn bị tách lẻ → đánh dấu để soát
const RERUN_STAGES: RerunStage[] = ['fetch', 'extract', 'format', 'chunk'];
type ContentTab = 'raw' | 'extracted' | 'formatted' | 'chunks';
type Message = { text: React.ReactNode; tone: 'error' | 'success' | 'warn' } | null;

/** Trace của URL theo tab (HTML gốc, văn bản extract, format, chunk) và các thao tác. */
export default function UrlDetailPage() {
  const { id } = useParams<{ id: string }>();
  const urlId = Number(id);
  const load = useCallback(() => adminAPI.kbUrl(urlId), [urlId]);
  const trace = useAsync(load);
  const settings = useAsync(adminAPI.pipelineSettings);
  const [tab, setTab] = useState<ContentTab>('extracted');
  const [message, setMessage] = useState<Message>(null);
  const [conflict, setConflict] = useState<RunConflict | null>(null);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);

  /** Chạy 1 thao tác ghi (đã xác nhận) → báo kết quả → tải lại trang. */
  const act = async (confirmText: string, action: () => Promise<React.ReactNode>) => {
    if (!window.confirm(confirmText)) return;
    setBusy(true);
    setConflict(null);
    try {
      const text = await action();
      setMessage(text ? { text, tone: 'success' } : null);
      notify.success(typeof text === 'string' ? text : 'Đã thực hiện thao tác thành công');
      trace.reload();
    } catch (e) {
      const runConflict = runConflictOf(e);
      if (runConflict) {
        setConflict(runConflict);
        notify.warning('Đang có tiến trình pipeline khác chạy');
      } else {
        const err = errorText(e);
        setMessage({ text: err, tone: 'error' });
        notify.error('Thao tác thất bại', { description: err });
      }
    } finally {
      setBusy(false);
    }
  };

  const queuedText = (run: RunSummary) => (
    <>
      Đã xếp hàng{' '}
      <Link href={`/admin/pipeline/runs/${run.id}`} className="font-mono font-semibold underline">
        {run.id.slice(0, 8)}
      </Link>{' '}
      ({run.params?.stages.map((stage) => STAGE_LABELS[stage]).join(' → ')}). {workerLaunchText(run.worker)}
    </>
  );

  const data = trace.data;
  return (
    <div className="mx-auto max-w-[1200px] space-y-4 p-4 sm:p-6">
      <Link href="/admin/kb" className="text-muted-foreground hover:text-foreground inline-flex items-center gap-1 text-[13px] font-medium transition-colors">
        <ArrowLeft size={14} /> URL & hàng chờ
      </Link>
      <RunConflictNotice conflict={conflict} onClose={() => setConflict(null)} />
      <Notice text={message?.text} tone={message?.tone} onClose={() => setMessage(null)} />
      <Notice text={trace.error} />

      {!data ? (
        !trace.error && <div className="border-border bg-card h-48 animate-pulse rounded-2xl border" />
      ) : (
        <>
          <Header trace={data} />
          <Actions
            trace={data}
            busy={busy}
            // khoá chạy lại pipeline kho tri thức → chỉ URL khuyến mãi còn chạy lại / sửa text tay / duyệt được
            editable={!!settings.data?.kb_rerun_enabled || data.url.category === (settings.data?.promotion_category ?? 'promotion')}
            onToggleActive={() =>
              act(`${data.url.is_active ? 'TẮT' : 'BẬT'} URL này? ${data.url.is_active ? 'Chatbot sẽ không dùng nội dung của nó nữa (không xoá dữ liệu).' : ''}`, async () => {
                const result = await adminAPI.patchKbUrl(urlId, { is_active: !data.url.is_active });
                return `Đã ${result.is_active ? 'bật' : 'tắt'} URL.${result.qdrant_synced === false ? ' (Chưa cập nhật được Qdrant — chạy lại từ chunk để áp dụng.)' : ''}`;
              })
            }
            onCategory={(category) =>
              act(`Đổi category thành "${CATEGORY_LABELS[category]}"?`, async () => {
                const result = await adminAPI.patchKbUrl(urlId, { category });
                return result.note || 'Đã đổi category.';
              })
            }
            onRerun={(stage) =>
              act(`Chạy lại URL này từ bước "${STAGE_LABELS[stage]}" tới nạp Qdrant?${stage === 'format' || stage === 'fetch' || stage === 'extract' ? ' Bước format sẽ gọi LLM.' : ''}`, async () =>
                queuedText(await adminAPI.rerunKbUrl(urlId, stage)),
              )
            }
            onApprove={() =>
              act('Chấp nhận kết quả format của trang NEEDS_REVIEW này (chunk + nạp Qdrant)?', async () => queuedText(await adminAPI.approveReview(urlId)))
            }
            onEdit={() => setEditing(true)}
            onUnlock={() =>
              act('Mở khoá? Lần fetch / extract --force sau sẽ ghi đè text tay bằng nội dung trang.', async () => {
                await adminAPI.unlockKbUrl(urlId);
                return 'Đã mở khoá.';
              })
            }
          />
          {data.review && <ReviewBox review={data.review} />}

          <Tabs
            tabs={[
              { key: 'raw', label: 'Raw HTML' },
              { key: 'extracted', label: 'Extracted' },
              { key: 'formatted', label: 'Formatted' },
              { key: 'chunks', label: 'Chunks', count: data.chunks.length },
            ]}
            value={tab}
            onChange={setTab}
          />
          {tab === 'raw' && <RawTab raw={data.raw_html} />}
          {tab === 'extracted' && <TextBlock text={data.extracted_text} empty="Chưa có text trích (chưa extract / bị bỏ)" />}
          {tab === 'formatted' && (
            <TextBlock text={data.formatted ? JSON.stringify(data.formatted, null, 2) : null} empty="Chưa format (LLM)" />
          )}
          {tab === 'chunks' && <ChunksTab chunks={data.chunks} />}
          <EventsBox events={data.events} />

          {editing && (
            <ManualTextModal
              open
              urlId={urlId}
              initialText={data.extracted_text || ''}
              onClose={() => setEditing(false)}
              onSaved={() => {
                setMessage({ text: 'Đã lưu text tay và khoá URL. Bấm "Chạy lại từ: Chuẩn hoá (LLM)" để nạp nội dung mới vào kho.', tone: 'success' });
                trace.reload();
              }}
            />
          )}
        </>
      )}
    </div>
  );
}

/** Tiêu đề, URL, trạng thái và lý do bỏ trang. */
function Header({ trace }: { trace: UrlTrace }) {
  const { url, staging } = trace;
  return (
    <header className="space-y-1">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="text-foreground text-lg font-semibold tracking-tight">{url.title || url.url}</h1>
        <StatusBadge value={staging?.status} styles={STAGING_STATUS_STYLE} empty="Chưa tải" />
        {staging?.skip_reason && <Tag>{reviewReasonLabel(staging.skip_reason)}</Tag>}
        {staging?.locked && (
          <Tag tone="violet">
            <Lock size={10} className="mr-0.5 inline" /> Đã khoá
          </Tag>
        )}
        {!url.is_active && <Tag tone="red">Đã tắt</Tag>}
      </div>
      <a href={url.url} target="_blank" rel="noreferrer" className="text-primary inline-flex items-center gap-1 text-[12.5px] break-all hover:underline">
        {url.url} <ExternalLink size={12} />
      </a>
      <p className="text-muted-foreground text-[12px] tabular-nums">
        #{url.id} · {url.airline} · {CATEGORY_LABELS[url.category] || url.category} · {url.kind}
        {staging?.updated_at ? ` · cập nhật ${fmtDateTime(String(staging.updated_at))}` : ''}
        {staging?.error_message ? ` · lỗi: ${String(staging.error_message).slice(0, 200)}` : ''}
      </p>
    </header>
  );
}

type ActionsProps = {
  trace: UrlTrace;
  busy: boolean;
  /** false = đang khoá chạy lại và URL không phải khuyến mãi → chỉ còn Bật / Tắt */
  editable: boolean;
  onToggleActive: () => void;
  onCategory: (category: string) => void;
  onRerun: (stage: RerunStage) => void;
  onApprove: () => void;
  onEdit: () => void;
  onUnlock: () => void;
};

/** Các thao tác: bật / tắt, đổi loại trang, chạy lại, duyệt, sửa / mở khoá text tay. */
function Actions({ trace, busy, editable, onToggleActive, onCategory, onRerun, onApprove, onEdit, onUnlock }: ActionsProps) {
  return (
    <section className="border-border bg-card flex flex-wrap items-center gap-2 rounded-2xl border p-3 shadow-sm">
      <AdminButton disabled={busy} onClick={onToggleActive}>
        <Power size={14} /> {trace.url.is_active ? 'Tắt' : 'Bật'}
      </AdminButton>
      {editable ? (
        <EditActions
          trace={trace}
          busy={busy}
          onCategory={onCategory}
          onRerun={onRerun}
          onApprove={onApprove}
          onEdit={onEdit}
          onUnlock={onUnlock}
        />
      ) : (
        <span className="text-muted-foreground text-[12.5px]">
          Chạy lại pipeline kho tri thức đã khoá — chỉ URL khuyến mãi còn chạy lại / sửa được.
        </span>
      )}
    </section>
  );
}

/** Đổi category, chạy lại, duyệt, sửa / mở khoá text tay — khi mở khoá chạy lại, hoặc URL khuyến mãi. */
function EditActions({ trace, busy, onCategory, onRerun, onApprove, onEdit, onUnlock }: Omit<ActionsProps, 'editable' | 'onToggleActive'>) {
  const [category, setCategory] = useState(trace.url.category);
  const [stage, setStage] = useState<RerunStage>('format');
  const locked = !!trace.staging?.locked;
  return (
    <>
      <span className="flex items-center gap-1.5">
        <CustomSelect
          value={category}
          onChange={setCategory}
          options={Object.entries(CATEGORY_LABELS).map(([value, label]) => ({ value, label }))}
          ariaLabel="Category"
          rounded="xl"
        />
        <AdminButton disabled={busy || category === trace.url.category} onClick={() => onCategory(category)}>
          Đổi category
        </AdminButton>
      </span>
      <span className="flex items-center gap-1.5">
        <CustomSelect<RerunStage>
          value={stage}
          onChange={(val) => setStage(val)}
          options={RERUN_STAGES.map((value) => ({ value, label: `Từ: ${STAGE_LABELS[value]}` }))}
          ariaLabel="Chạy lại từ bước"
          rounded="xl"
        />
        <AdminButton disabled={busy} onClick={() => onRerun(stage)}>
          <RotateCcw size={14} /> Chạy lại
        </AdminButton>
      </span>
      {trace.staging?.status === 'NEEDS_REVIEW' && (
        <AdminButton variant="primary" disabled={busy} onClick={onApprove}>
          <Check size={14} /> Chấp nhận
        </AdminButton>
      )}
      <span className="ml-auto flex gap-2">
        <AdminButton disabled={busy} onClick={onEdit}>
          <PencilLine size={14} /> Sửa text tay
        </AdminButton>
        {locked && (
          <AdminButton disabled={busy} onClick={onUnlock}>
            <LockOpen size={14} /> Mở khoá
          </AdminButton>
        )}
      </span>
    </>
  );
}

/** Kết quả kiểm tra lại trang đã format (vấn đề, độ dài, dòng bị mất). */
function ReviewBox({ review }: { review: NonNullable<UrlTrace['review']> }) {
  return (
    <section className="border-accent/30 bg-accent/10 text-foreground space-y-2 rounded-2xl border p-4 text-[13px]">
      <p className="text-accent font-semibold">Kiểm tra kết quả format</p>
      <p className="tabular-nums">
        Vấn đề: {review.issues.length ? review.issues.join(', ') : 'không có'} · Độ dài gốc / sau format: {fmtInt(review.src_len)} /{' '}
        {fmtInt(review.out_len)}
        {review.length_ratio != null && ` (tỉ lệ ${review.length_ratio})`}
        {review.prompt && ` · prompt ${review.prompt}`}
      </p>
      {review.lost_lines.length > 0 && (
        <details>
          <summary className="text-accent cursor-pointer font-medium">{review.lost_lines.length} dòng gốc có vẻ bị LLM bỏ</summary>
          <ul className="text-foreground/85 mt-1.5 list-disc space-y-0.5 pl-5 text-[12px]">
            {review.lost_lines.map((line, index) => (
              <li key={index}>{line}</li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

/** HTML gốc dạng mã hoặc xem như trang. */
function RawTab({ raw }: { raw: UrlTrace['raw_html'] }) {
  const [rendered, setRendered] = useState(false);
  if (raw.error) return <Notice text={`Không đọc được file HTML: ${raw.error}`} />;
  if (!raw.html) return <EmptyBox text="Chưa có HTML gốc (chưa tải, hoặc text nhập tay)" />;
  return (
    <div className="space-y-2">
      <div className="text-muted-foreground flex items-center gap-3 text-[12px] tabular-nums">
        <span>
          {fmtInt(raw.size)} byte{raw.truncated && ' — chỉ hiện ~200 KB đầu'}
        </span>
        <a href={raw.source_url} target="_blank" rel="noreferrer" className="text-primary hover:underline">
          Mở trang gốc
        </a>
        <button onClick={() => setRendered(!rendered)} className="hover:text-foreground ml-auto underline">
          {rendered ? 'Xem mã nguồn' : 'Xem dạng trang (không chạy script)'}
        </button>
      </div>
      {rendered ? (
        // sandbox rỗng: không chạy script, không gửi form, không điều hướng — HTML trang ngoài chỉ để xem
        <iframe sandbox="" srcDoc={raw.html} title="HTML gốc" className="border-border bg-card h-[70vh] w-full rounded-2xl border" />
      ) : (
        <TextBlock text={raw.html} empty="" />
      )}
    </div>
  );
}

/** Danh sách chunk của URL, đánh dấu chunk ngắn. */
function ChunksTab({ chunks }: { chunks: KbChunkRow[] }) {
  const [showEmbed, setShowEmbed] = useState(false);
  if (!chunks.length) return <EmptyBox text="Chưa có chunk" />;
  const short = chunks.filter((chunk) => chunk.text.length < SHORT_CHUNK_CHARS).length;
  return (
    <div className="space-y-2">
      <div className="text-muted-foreground flex items-center gap-3 text-[12px] tabular-nums">
        <span>
          {chunks.length} chunk{short > 0 && <span className="text-accent font-medium"> · {short} chunk ngắn (&lt; {SHORT_CHUNK_CHARS} ký tự)</span>}
        </span>
        <label className="text-foreground ml-auto flex cursor-pointer items-center gap-1.5">
          <input type="checkbox" checked={showEmbed} onChange={() => setShowEmbed(!showEmbed)} className="accent-primary" /> Hiện embed_text
        </label>
      </div>
      {chunks.map((chunk) => {
        const isShort = chunk.text.length < SHORT_CHUNK_CHARS;
        return (
          <article
            key={chunk.id}
            className={`bg-card rounded-2xl border p-3.5 shadow-sm ${isShort ? 'border-accent/40' : 'border-border'}`}
          >
            <header className="mb-1.5 flex flex-wrap items-center gap-2 text-[12px]">
              <span className="text-muted-foreground font-mono tabular-nums">#{chunk.chunk_index}</span>
              <span className="text-foreground font-semibold">{chunk.section_path || '(không có mục)'}</span>
              <span className="text-muted-foreground tabular-nums">{fmtInt(chunk.text.length)} ký tự</span>
              {isShort && <Tag tone="amber">Ngắn</Tag>}
              {chunk.hidden && <Tag tone="red">Ẩn với chatbot</Tag>}
              {chunk.valid_until && <Tag>hạn {chunk.valid_until}</Tag>}
              <span className="text-muted-foreground ml-auto tabular-nums">
                {chunk.indexed_at ? `nạp ${fmtDateTime(chunk.indexed_at)}` : 'chưa nạp Qdrant'}
              </span>
            </header>
            <p className="text-foreground text-[13px] whitespace-pre-wrap">{chunk.text}</p>
            {showEmbed && (
              <p className="border-border/60 text-muted-foreground mt-2 border-t pt-2 text-[12px] whitespace-pre-wrap">
                {chunk.embed_text}
              </p>
            )}
          </article>
        );
      })}
    </div>
  );
}

/** Log pipeline nhắc tới URL. */
function EventsBox({ events }: { events: UrlTrace['events'] }) {
  if (!events.length) return null;
  return (
    <section className="border-border bg-card rounded-2xl border p-4 shadow-sm">
      <h3 className="text-foreground mb-2 text-[13px] font-semibold">Log nhắc tới URL này (mới nhất trước)</h3>
      <ul className="space-y-1 text-[12px]">
        {events.map((event) => (
          <li key={event.id} className="flex gap-2">
            <span className="text-muted-foreground shrink-0 tabular-nums">{fmtDateTime(event.ts)}</span>
            <span className={`shrink-0 font-mono ${event.level === 'INFO' ? 'text-muted-foreground' : 'text-destructive font-semibold'}`}>
              {event.level}
            </span>
            <Link href={`/admin/pipeline/runs/${event.run_id}`} className="text-primary shrink-0 font-mono hover:underline">
              {event.run_id.slice(0, 8)}
            </Link>
            <span className="text-foreground min-w-0 break-words">{event.message}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Khối văn bản dài kèm số ký tự. */
function TextBlock({ text, empty }: { text: string | null; empty: string }) {
  if (!text) return <EmptyBox text={empty} />;
  return (
    <div>
      <p className="text-muted-foreground mb-1 text-[12px] tabular-nums">{fmtInt(text.length)} ký tự</p>
      <pre className="border-border bg-card text-foreground max-h-[70vh] overflow-auto rounded-2xl border p-4 font-mono text-[12.5px] leading-relaxed whitespace-pre-wrap">
        {text}
      </pre>
    </div>
  );
}

/** Ô báo chưa có dữ liệu. */
function EmptyBox({ text }: { text: string }) {
  return <p className="border-border bg-card text-muted-foreground rounded-2xl border border-dashed p-8 text-center text-[13px]">{text}</p>;
}
