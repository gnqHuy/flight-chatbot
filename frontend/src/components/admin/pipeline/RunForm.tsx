'use client';
/** Form xếp hàng một lần chạy pipeline và nút đồng bộ khuyến mãi. */

import { useState } from 'react';
import { Play, Tag as TagIcon } from 'lucide-react';
import { adminAPI, errorText, runConflictOf } from '@/services/adminAPI';
import type { PipelineStage, RunConflict, RunRequest, RunSummary } from '@/types/Admin';
import Modal, { AdminButton } from '../Modal';
import { CATEGORY_LABELS, PIPELINE_AIRLINES, PIPELINE_STAGES, STAGE_LABELS } from '../format';

type Props = {
  /** đã xếp hàng thành công */
  onQueued: (run: RunSummary) => void;
  /** 409: đang có run khác */
  onConflict: (conflict: RunConflict) => void;
  onError: (message: string) => void;
};

// category chọn được ở form — không có exclude (URL loại bỏ không chạy pipeline)
const FORM_CATEGORIES = Object.keys(CATEGORY_LABELS).filter((category) => category !== 'exclude');

/** Thêm phần tử nếu chưa có, bỏ nếu đã có. */
const toggle = <T,>(list: T[], item: T) => (list.includes(item) ? list.filter((value) => value !== item) : [...list, item]);

/** Form "Chạy pipeline" → hộp tóm tắt → xếp hàng. Kèm nút nhanh "Đồng bộ khuyến mãi". */
export default function RunForm({ onQueued, onConflict, onError }: Props) {
  const [stages, setStages] = useState<PipelineStage[]>(['chunk', 'index']);
  const [airlines, setAirlines] = useState<string[]>([]);
  const [categories, setCategories] = useState<string[]>([]);
  const [force, setForce] = useState(false);
  const [includeReview, setIncludeReview] = useState(false);
  const [confirming, setConfirming] = useState<'stages' | 'promo' | null>(null);
  const [sending, setSending] = useState(false);

  // gửi theo thứ tự chạy, dù bấm chọn lộn xộn
  const orderedStages = PIPELINE_STAGES.filter((stage) => stages.includes(stage));
  const request: RunRequest = { stages: orderedStages, airlines, categories, force, include_review: includeReview };

  const send = async () => {
    setSending(true);
    try {
      const run = confirming === 'promo' ? await adminAPI.enqueuePromo(airlines) : await adminAPI.enqueueRun(request);
      setConfirming(null);
      onQueued(run);
    } catch (e) {
      setConfirming(null);
      const conflict = runConflictOf(e);
      if (conflict) onConflict(conflict);
      else onError(errorText(e));
    } finally {
      setSending(false);
    }
  };

  return (
    <section className="border-border bg-card space-y-3.5 rounded-2xl border p-4 shadow-sm">
      <div className="flex items-center justify-between">
        <h2 className="text-card-foreground text-[14px] font-semibold">Chạy pipeline</h2>
        <AdminButton
          onClick={() => setConfirming('promo')}
          title="Đọc trang danh sách khuyến mãi → thêm/tắt bài → tải lại, chỉ chuẩn hoá bài mới / đổi nội dung"
        >
          <TagIcon size={14} /> Đồng bộ khuyến mãi
        </AdminButton>
      </div>

      <Field label="Bước (chạy theo thứ tự)">
        {PIPELINE_STAGES.map((stage, index) => (
          <Check key={stage} checked={stages.includes(stage)} onChange={() => setStages(toggle(stages, stage))}>
            <span className="text-muted-foreground tabular-nums">{index + 1}.</span> {STAGE_LABELS[stage]}
          </Check>
        ))}
      </Field>
      <Field label="Hãng (không chọn = cả 3)">
        {PIPELINE_AIRLINES.map((code) => (
          <Check key={code} checked={airlines.includes(code)} onChange={() => setAirlines(toggle(airlines, code))}>
            {code}
          </Check>
        ))}
      </Field>
      <Field label="Category (không chọn = mặc định từng bước)">
        {FORM_CATEGORIES.map((category) => (
          <Check key={category} checked={categories.includes(category)} onChange={() => setCategories(toggle(categories, category))}>
            {CATEGORY_LABELS[category]}
          </Check>
        ))}
      </Field>
      <Field label="Tuỳ chọn">
        <Check checked={force} onChange={() => setForce(!force)}>
          force — làm lại cả trang đã qua bước đó
        </Check>
        <Check checked={includeReview} onChange={() => setIncludeReview(!includeReview)}>
          include_review — chunk cả trang NEEDS_REVIEW
        </Check>
      </Field>

      <div className="flex justify-end">
        <AdminButton variant="primary" disabled={!orderedStages.length} onClick={() => setConfirming('stages')}>
          <Play size={14} /> Chạy…
        </AdminButton>
      </div>

      <Modal
        open={confirming !== null}
        title={confirming === 'promo' ? 'Đồng bộ khuyến mãi?' : 'Xác nhận chạy pipeline'}
        onClose={() => setConfirming(null)}
        footer={
          <>
            <AdminButton onClick={() => setConfirming(null)}>Huỷ</AdminButton>
            <AdminButton variant="primary" disabled={sending} onClick={send}>
              {sending ? 'Đang gửi…' : 'Xếp hàng chạy'}
            </AdminButton>
          </>
        }
      >
        <dl className="grid grid-cols-[140px_1fr] gap-y-2 text-[13px]">
          {confirming === 'promo' ? (
            <>
              <dt className="text-muted-foreground">Luồng</dt>
              <dd className="text-foreground">
                Đọc trang danh sách khuyến mãi → thêm / tắt bài → tải lại → trích, so nội dung → chỉ bài mới / đổi mới
                chuẩn hoá → chunk → index → tắt bài hết hạn
              </dd>
            </>
          ) : (
            <>
              <dt className="text-muted-foreground">Bước</dt>
              <dd className="text-foreground">{orderedStages.map((stage) => STAGE_LABELS[stage]).join(' → ')}</dd>
              <dt className="text-muted-foreground">Category</dt>
              <dd className="text-foreground">
                {categories.length ? categories.map((category) => CATEGORY_LABELS[category]).join(', ') : 'mặc định'}
              </dd>
              <dt className="text-muted-foreground">force / include_review</dt>
              <dd className="text-foreground">
                {force ? 'có' : 'không'} / {includeReview ? 'có' : 'không'}
              </dd>
            </>
          )}
          <dt className="text-muted-foreground">Hãng</dt>
          <dd className="text-foreground">{airlines.length ? airlines.join(', ') : PIPELINE_AIRLINES.join(', ')}</dd>
        </dl>
        {(stages.includes('format') || confirming === 'promo') && (
          <p className="border-accent/25 bg-accent/10 text-accent mt-3 rounded-xl border px-3 py-2 text-[12px]">
            {confirming === 'promo'
              ? 'Bước format gọi LLM (tốn token) chỉ cho bài khuyến mãi mới hoặc đổi nội dung.'
              : `Bước format gọi LLM (tốn token) cho mọi trang chưa chuẩn hoá${force ? ' — có force: làm lại cả trang đã xong' : ''}.`}
          </p>
        )}
      </Modal>
    </section>
  );
}

/** Nhóm lựa chọn có nhãn. */
function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="space-y-1.5">
      <p className="text-muted-foreground text-[12px] font-medium">{label}</p>
      <div className="flex flex-wrap gap-x-4 gap-y-1.5">{children}</div>
    </div>
  );
}

/** Ô checkbox có nhãn. */
function Check({ checked, onChange, children }: { checked: boolean; onChange: () => void; children: React.ReactNode }) {
  return (
    <label className="text-foreground flex cursor-pointer items-center gap-1.5 text-[13px]">
      <input type="checkbox" checked={checked} onChange={onChange} className="accent-primary" />
      {children}
    </label>
  );
}
