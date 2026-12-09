'use client';
/** Trang admin Kho tri thức: hàng chờ duyệt NEEDS_REVIEW và danh sách mọi URL. */

import { useCallback, useState } from 'react';
import { Plus, Search } from 'lucide-react';
import { adminAPI } from '@/services/adminAPI';
import type { ReviewGroup } from '@/types/Admin';
import AddUrlsModal from '@/components/admin/kb/AddUrlsModal';
import UrlTable from '@/components/admin/kb/UrlTable';
import Notice from '@/components/admin/Notice';
import Pager from '@/components/admin/Pager';
import Tabs from '@/components/admin/Tabs';
import { AdminButton } from '@/components/admin/Modal';
import { useAsync } from '@/components/admin/useAsync';
import {
  CATEGORY_LABELS,
  PIPELINE_AIRLINES,
  REVIEW_REASON_LABELS,
  STAGING_STATUS_STYLE,
  fmtInt,
  reviewReasonLabel,
} from '@/components/admin/format';
import CustomSelect from '@/components/ui/CustomSelect';

const PAGE_SIZE = 50;

type Filters = { airline: string; category: string; status: string; reason: string; active: string; locked: string; q: string };
const NO_FILTERS: Filters = { airline: '', category: '', status: '', reason: '', active: '', locked: '', q: '' };

/** Hai tab "Cần xem lại" và "Tất cả URL", kèm nút thêm URL. */
export default function KbPage() {
  const [tab, setTab] = useState<'review' | 'all'>('review');
  const [adding, setAdding] = useState(false);
  const [notice, setNotice] = useState('');
  const review = useAsync(adminAPI.reviewQueue);
  // khoá chạy lại pipeline kho tri thức → URL mới không bao giờ vào kho → ẩn "Thêm URL"
  const settings = useAsync(adminAPI.pipelineSettings);

  return (
    <div className="mx-auto max-w-[1200px] space-y-5 p-4 sm:p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-foreground text-xl font-semibold tracking-tight">URL & hàng chờ xem lại</h1>
          <p className="text-muted-foreground mt-0.5 text-[13px]">
            Trang web đã crawl của các hãng, trạng thái từng bước pipeline và các trang cần người xem.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Tabs
            tabs={[
              { key: 'review', label: 'Cần xem lại', count: review.data?.total },
              { key: 'all', label: 'Tất cả URL' },
            ]}
            value={tab}
            onChange={setTab}
          />
          {settings.data?.kb_rerun_enabled && (
            <AdminButton variant="primary" onClick={() => setAdding(true)}>
              <Plus size={14} /> Thêm URL
            </AdminButton>
          )}
        </div>
      </header>

      <Notice text={notice} tone="success" onClose={() => setNotice('')} />
      {tab === 'review' ? (
        <ReviewTab groups={review.data?.groups} loading={review.loading} error={review.error} />
      ) : (
        <AllUrlsTab />
      )}
      <AddUrlsModal open={adding} onClose={() => setAdding(false)} onAdded={setNotice} />
    </div>
  );
}

/** Nhóm theo lý do + số lượng; bấm 1 nhóm → bảng URL của nhóm đó. */
function ReviewTab({ groups, loading, error }: { groups: ReviewGroup[] | undefined; loading: boolean; error?: string }) {
  const [selected, setSelected] = useState<string | null>(null);
  const current = groups?.find((group) => group.reason === (selected ?? groups[0]?.reason));

  return (
    <div className="space-y-3">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        {groups?.map((group) => (
          <button
            key={group.reason}
            type="button"
            onClick={() => setSelected(group.reason)}
            className={`focus-visible:ring-ring rounded-2xl border p-3.5 text-left shadow-sm transition-colors focus-visible:ring-2 focus-visible:outline-none ${
              current?.reason === group.reason
                ? 'border-primary bg-primary/10'
                : 'border-border bg-card hover:bg-muted/50'
            }`}
          >
            <p className="text-foreground text-[22px] font-semibold tabular-nums">{fmtInt(group.count)}</p>
            <p className="text-foreground/85 text-[12px] font-medium">{reviewReasonLabel(group.reason)}</p>
            <p className="text-muted-foreground font-mono text-[10.5px]">{group.reason}</p>
          </button>
        ))}
      </div>
      <UrlTable
        rows={current?.items}
        loading={loading}
        error={error}
        emptyText="Không có trang nào cần xem lại"
        footer={
          current && current.count > current.items.length ? (
            <p className="border-border/60 text-muted-foreground border-t px-4 py-2.5 text-[12px] tabular-nums">
              Hiện {current.items.length}/{current.count} — xem đủ ở tab Tất cả URL với bộ lọc tương ứng.
            </p>
          ) : null
        }
      />
    </div>
  );
}

/** Bảng mọi URL của kho tri thức có lọc và tìm kiếm. */
function AllUrlsTab() {
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const load = useCallback(
    () =>
      adminAPI.kbUrls({
        ...filters,
        active: filters.active || undefined,
        locked: filters.locked || undefined,
        page,
        size: PAGE_SIZE,
      }),
    [filters, page],
  );
  const urls = useAsync(load);
  const setFilter = (key: keyof Filters, value: string) => {
    setFilters({ ...filters, [key]: value });
    setPage(1);
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setFilter('q', search.trim());
          }}
          className="border-border bg-card focus-within:border-primary flex items-center gap-2 rounded-xl border px-3 py-1.5 shadow-sm transition-colors"
        >
          <Search size={15} className="text-muted-foreground" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Tìm trong URL / tiêu đề…"
            className="text-foreground placeholder:text-muted-foreground w-64 bg-transparent text-[13px] outline-none"
          />
        </form>
        <Select value={filters.airline} onChange={(v) => setFilter('airline', v)} label="Hãng" options={PIPELINE_AIRLINES.map((code) => [code, code])} />
        <Select value={filters.category} onChange={(v) => setFilter('category', v)} label="Category" options={Object.entries(CATEGORY_LABELS)} />
        <Select
          value={filters.status}
          onChange={(v) => setFilter('status', v)}
          label="Trạng thái"
          options={[['NONE', 'Chưa tải'], ...Object.entries(STAGING_STATUS_STYLE).map(([key, style]) => [key, style.label] as [string, string])]}
        />
        <Select value={filters.reason} onChange={(v) => setFilter('reason', v)} label="Lý do bỏ" options={Object.entries(REVIEW_REASON_LABELS).filter(([key]) => key !== 'NEEDS_REVIEW')} />
        <Select value={filters.active} onChange={(v) => setFilter('active', v)} label="Bật / tắt" options={[['true', 'Đang bật'], ['false', 'Đã tắt']]} />
        <Select value={filters.locked} onChange={(v) => setFilter('locked', v)} label="Khoá" options={[['true', 'Đã khoá'], ['false', 'Chưa khoá']]} />
        {JSON.stringify(filters) !== JSON.stringify(NO_FILTERS) && (
          <button
            type="button"
            onClick={() => {
              setFilters(NO_FILTERS);
              setSearch('');
              setPage(1);
            }}
            className="text-muted-foreground hover:text-foreground text-[12px] underline"
          >
            Bỏ lọc
          </button>
        )}
      </div>
      <UrlTable
        rows={urls.data?.items}
        loading={urls.loading}
        error={urls.error}
        emptyText="Không có URL nào khớp bộ lọc"
        footer={<Pager page={page} size={PAGE_SIZE} total={urls.data?.total} onPage={setPage} unit="URL" />}
      />
    </div>
  );
}

/** Ô chọn có nhãn dùng trong bộ lọc. */
function Select({
  value,
  onChange,
  label,
  options,
}: {
  value: string;
  onChange: (value: string) => void;
  label: string;
  options: [string, string][];
}) {
  return (
    <CustomSelect
      value={value}
      onChange={onChange}
      options={[
        { value: '', label: `${label}: tất cả` },
        ...options.map(([key, text]) => ({ value: key, label: text })),
      ]}
      ariaLabel={label}
      rounded="xl"
      highlightActive
    />
  );
}
