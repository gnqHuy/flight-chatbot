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
    <div className="flex w-fit flex-wrap rounded-xl border border-slate-200 bg-white p-0.5 shadow-sm">
      {tabs.map((tab) => (
        <button
          key={tab.key}
          onClick={() => onChange(tab.key)}
          className={`rounded-lg px-3 py-1.5 text-[13px] font-medium ${
            value === tab.key ? 'bg-primary text-white' : 'text-slate-600 hover:bg-slate-100'
          }`}
        >
          {tab.label}
          {tab.count != null && (
            <span className={`ml-1.5 text-[11px] ${value === tab.key ? 'text-white/80' : 'text-slate-400'}`}>{tab.count}</span>
          )}
        </button>
      ))}
    </div>
  );
}
