'use client';
/** Thanh lọc khoảng thời gian và hãng dùng chung cho các trang admin. */

import CustomSelect from '@/components/ui/CustomSelect';
import { presetRange, useAdminFilters } from './useAdminFilters';

const PRESETS = [
  { days: 7, label: '7 ngày' },
  { days: 30, label: '30 ngày' },
  { days: 90, label: '90 ngày' },
];

/** Khoảng thời gian + hãng. Mặc định (không có tham số) = backend tự chọn 7 ngày gần nhất. */
export default function FilterBar({ showAirline = true }: { showAirline?: boolean }) {
  const { period, set } = useAdminFilters();
  const activeDays = PRESETS.find((p) => {
    const r = presetRange(p.days);
    return r.from === period.from && r.to === period.to;
  })?.days;

  return (
    <div className="flex flex-wrap items-center gap-2">
      <div className="border-border bg-card flex rounded-xl border p-0.5 shadow-sm">
        {PRESETS.map((p) => (
          <button
            key={p.days}
            onClick={() => set(presetRange(p.days))}
            className={`rounded-lg px-3 py-1.5 text-[13px] font-medium transition-colors ${
              activeDays === p.days || (!period.from && p.days === 7)
                ? 'bg-primary text-primary-foreground'
                : 'text-muted-foreground hover:bg-muted hover:text-foreground'
            }`}
          >
            {p.label}
          </button>
        ))}
      </div>
      <input
        type="date"
        value={period.from || ''}
        onChange={(e) => set({ from: e.target.value })}
        className="border-border bg-card text-foreground focus:border-primary rounded-xl border px-3 py-1.5 text-[13px] shadow-sm outline-none"
        aria-label="Từ ngày"
      />
      <span className="text-muted-foreground">→</span>
      <input
        type="date"
        value={period.to || ''}
        onChange={(e) => set({ to: e.target.value })}
        className="border-border bg-card text-foreground focus:border-primary rounded-xl border px-3 py-1.5 text-[13px] shadow-sm outline-none"
        aria-label="Đến ngày"
      />
      {showAirline && (
        <CustomSelect
          value={period.airline || ''}
          onChange={(val) => set({ airline: val || undefined })}
          options={[
            { value: '', label: 'Tất cả hãng' },
            { value: 'VN', label: 'Vietnam Airlines' },
            { value: 'VJ', label: 'Vietjet Air' },
          ]}
          ariaLabel="Hãng"
          rounded="xl"
          // nút nằm sát mép phải trang → menu canh phải; canh trái thì menu tràn ra ngoài, kéo cả trang cuộn ngang
          align="right"
          highlightActive
        />
      )}
    </div>
  );
}
