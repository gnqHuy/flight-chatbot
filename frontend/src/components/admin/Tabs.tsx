type Tab<T extends string> = { key: T; label: string; count?: number };

/** Nút chuyển tab dạng nhóm (cùng kiểu với trang Người dùng). */
export default function Tabs<T extends string>({
  tabs,
  value,
  onChange,
}: {
  tabs: Tab<T>[];
  value: T;
  onChange: (key: T) => void;
}) {
  return (
    <div className="border-border bg-card flex w-fit flex-wrap rounded-xl border p-0.5 shadow-sm">
      {tabs.map((tab) => (
        <button
          key={tab.key}
          type="button"
          onClick={() => onChange(tab.key)}
          className={`focus-visible:ring-ring rounded-lg px-3 py-1.5 text-[13px] font-medium transition-colors focus-visible:ring-2 focus-visible:outline-none ${
            value === tab.key
              ? 'bg-primary text-primary-foreground'
              : 'text-muted-foreground hover:bg-muted hover:text-foreground'
          }`}
        >
          {tab.label}
          {tab.count != null && (
            <span className={`ml-1.5 text-[11px] tabular-nums ${value === tab.key ? 'text-primary-foreground/80' : 'text-muted-foreground'}`}>
              {tab.count}
            </span>
          )}
        </button>
      ))}
    </div>
  );
}
