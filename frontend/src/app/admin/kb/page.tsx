'use client';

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

const PAGE_SIZE = 50;

type Filters = { airline: string; category: string; status: string; reason: string; active: string; locked: string; q: string };
const NO_FILTERS: Filters = { airline: '', category: '', status: '', reason: '', active: '', locked: '', q: '' };

export default function KbPage() {
  const [tab, setTab] = useState<'review' | 'all'>('review');
  const [adding, setAdding] = useState(false);
  const [notice, setNotice] = useState('');
  const review = useAsync(adminAPI.reviewQueue);

  return (
    <div className="mx-auto max-w-[1200px] space-y-4 p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">URL & hàng chờ xem lại</h1>
          <p className="text-[13px] text-slate-500">Trang web đã crawl của các hãng, trạng thái từng bước pipeline và các trang cần người xem.</p>
        </div>
        <div className="flex items-center gap-2">
          <Tabs
            tabs={[
              { key: 'review', label: 'Cần xem lại', count: review.data?.total },
              { key: 'all', label: 'Tất cả URL' },
            ]}
            value={tab}
            onChange={setTab}
          />
          <AdminButton variant="primary" onClick={() => setAdding(true)}>
            <Plus size={14} /> Thêm URL
          </AdminButton>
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
            onClick={() => setSelected(group.reason)}
            className={`rounded-2xl border p-3 text-left shadow-sm transition-colors ${
              current?.reason === group.reason ? 'border-primary bg-primary/5' : 'border-slate-200 bg-white hover:bg-slate-50'
            }`}
          >
            <p className="text-[22px] font-semibold text-slate-900 tabular-nums">{fmtInt(group.count)}</p>
            <p className="text-[12px] text-slate-600">{reviewReasonLabel(group.reason)}</p>
            <p className="font-mono text-[10.5px] text-slate-400">{group.reason}</p>
          </button>
        ))}
      </div>
      <UrlTable
        rows={current?.items}
        loading={loading}
        error={error}
        emptyText="Không có trang nào cần xem lại 🎉"
        footer={
          current && current.count > current.items.length ? (
            <p className="border-t border-slate-100 px-4 py-2.5 text-[12px] text-slate-500">
              Hiện {current.items.length}/{current.count} — xem đủ ở tab Tất cả URL với bộ lọc tương ứng.
            </p>
          ) : null
        }
      />
    </div>
  );
}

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
          className="flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 py-1.5 shadow-sm"
        >
          <Search size={15} className="text-slate-400" />
          <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Tìm trong URL / tiêu đề…" className="w-64 text-[13px] outline-none" />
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
            onClick={() => {
              setFilters(NO_FILTERS);
              setSearch('');
              setPage(1);
            }}
            className="text-[12px] text-slate-500 underline"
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
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      className={`rounded-xl border bg-white px-2.5 py-1.5 text-[13px] shadow-sm ${value ? 'border-primary text-primary' : 'border-slate-200 text-slate-600'}`}
    >
      <option value="">{label}: tất cả</option>
      {options.map(([key, text]) => (
        <option key={key} value={key}>
          {text}
        </option>
      ))}
    </select>
  );
}
