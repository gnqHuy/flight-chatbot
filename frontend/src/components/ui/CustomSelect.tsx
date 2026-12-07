'use client';
/** Ô chọn tự dựng (dropdown) dùng chung. */

import React, { useEffect, useId, useRef, useState } from 'react';
import { Check, ChevronDown } from 'lucide-react';

export interface SelectOption<T extends string | number = string> {
  value: T;
  label: string;
}

export interface CustomSelectProps<T extends string | number = string> {
  value: T;
  onChange: (value: T) => void;
  options: SelectOption<T>[];
  /** Nhãn tiền tố bên trong nút trigger (ví dụ: "Sắp xếp:") */
  prefix?: React.ReactNode;
  /** Icon bên trái bên trong nút trigger */
  icon?: React.ReactNode;
  /** Aria-label cho nút trigger */
  ariaLabel?: string;
  /** Kiểu bo góc của nút trigger: 'xl' (mặc định) hoặc 'full' (viên thuốc) hoặc 'lg' */
  rounded?: 'lg' | 'xl' | 'full';
  /** Kích thước padding & chữ: 'sm' | 'md' */
  size?: 'sm' | 'md';
  /** Nổi bật viền/chữ màu primary khi đang có giá trị khác rỗng */
  highlightActive?: boolean;
  /** Vô hiệu hóa */
  disabled?: boolean;
  /** Căn lề menu xổ xuống */
  align?: 'left' | 'right';
  /** Class bổ sung cho wrapper ngoài cùng */
  className?: string;
  /** Class bổ sung cho nút trigger */
  triggerClassName?: string;
  /** Độ rộng tối thiểu của popover menu */
  menuMinWidth?: string;
}

/** Dropdown chọn một giá trị, đóng khi bấm ra ngoài. */
export default function CustomSelect<T extends string | number = string>({
  value,
  onChange,
  options,
  prefix,
  icon,
  ariaLabel,
  rounded = 'xl',
  size = 'md',
  highlightActive = false,
  disabled = false,
  align = 'left',
  className = '',
  triggerClassName = '',
  menuMinWidth = 'min-w-[180px]',
}: CustomSelectProps<T>) {
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState<number>(-1);
  const containerRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const listboxId = useId();

  const selectedIndex = options.findIndex((opt) => opt.value === value);
  const selectedOption = selectedIndex >= 0 ? options[selectedIndex] : options[0];

  useEffect(() => {
    if (!open) return;
    setActiveIndex(selectedIndex >= 0 ? selectedIndex : 0);

    const handleOutside = (event: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', handleOutside);
    return () => document.removeEventListener('mousedown', handleOutside);
  }, [open, selectedIndex]);

  useEffect(() => {
    if (!open || activeIndex < 0 || !listRef.current) return;
    const item = listRef.current.querySelector<HTMLElement>(`[data-index="${activeIndex}"]`);
    item?.scrollIntoView({ block: 'nearest' });
  }, [open, activeIndex]);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (disabled) return;
    if (!open) {
      if (e.key === 'Enter' || e.key === ' ' || e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        setOpen(true);
      }
      return;
    }

    if (e.key === 'Escape') {
      e.preventDefault();
      setOpen(false);
      return;
    }

    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActiveIndex((prev) => (prev + 1) % options.length);
      return;
    }

    if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActiveIndex((prev) => (prev - 1 + options.length) % options.length);
      return;
    }

    if (e.key === 'Home') {
      e.preventDefault();
      setActiveIndex(0);
      return;
    }

    if (e.key === 'End') {
      e.preventDefault();
      setActiveIndex(options.length - 1);
      return;
    }

    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      const target = options[activeIndex];
      if (target) {
        onChange(target.value);
        setOpen(false);
      }
    }
  };

  const roundedCls =
    rounded === 'full' ? 'rounded-full' : rounded === 'lg' ? 'rounded-lg' : 'rounded-xl';

  const sizeCls =
    size === 'sm' ? 'px-2.5 py-1 text-[12px]' : 'px-3 py-1.5 text-[13px]';

  const isHighlighted = highlightActive && value !== '' && value !== null && value !== undefined;

  return (
    <div ref={containerRef} className={`relative inline-block ${className}`}>
      <button
        type="button"
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listboxId : undefined}
        aria-label={ariaLabel}
        onClick={() => !disabled && setOpen((prev) => !prev)}
        onKeyDown={handleKeyDown}
        className={`bg-card focus-visible:border-primary/60 focus-visible:ring-primary/20 inline-flex w-full items-center justify-between gap-2 border shadow-2xs transition-colors focus-visible:ring-2 focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-55 ${roundedCls} ${sizeCls} ${
          open
            ? 'border-primary/60 ring-primary/15 ring-2'
            : isHighlighted
              ? 'border-primary/50 text-primary hover:border-primary/70 hover:bg-muted/30 font-medium'
              : 'border-border/80 text-foreground hover:border-foreground/25 hover:bg-muted/40'
        } ${triggerClassName}`}
      >
        <span className="flex min-w-0 items-center gap-1.5 truncate">
          {icon && <span className="text-muted-foreground shrink-0">{icon}</span>}
          {prefix && <span className="text-muted-foreground shrink-0 font-normal">{prefix}</span>}
          <span className={`truncate ${prefix ? 'text-foreground font-semibold' : 'font-medium'}`}>
            {selectedOption?.label ?? ''}
          </span>
        </span>
        <ChevronDown
          size={13.5}
          className={`text-muted-foreground shrink-0 transition-transform duration-150 ${open ? 'rotate-180' : ''}`}
        />
      </button>

      {open && (
        <div
          id={listboxId}
          ref={listRef}
          role="listbox"
          aria-label={ariaLabel}
          className={`bg-popover text-popover-foreground border-border/70 absolute z-50 mt-1.5 max-h-64 overflow-y-auto rounded-xl border p-1.5 shadow-lg ${menuMinWidth} ${
            align === 'right' ? 'right-0' : 'left-0'
          }`}
        >
          {options.map((opt, idx) => {
            const isSelected = opt.value === value;
            const isFocused = idx === activeIndex;
            return (
              <button
                key={String(opt.value)}
                type="button"
                role="option"
                data-index={idx}
                aria-selected={isSelected}
                onMouseEnter={() => setActiveIndex(idx)}
                onClick={() => {
                  onChange(opt.value);
                  setOpen(false);
                }}
                className={`flex w-full items-center justify-between gap-2 rounded-lg px-3 py-2 text-left text-[13px] transition-colors ${
                  isSelected
                    ? 'bg-primary/8 text-primary font-medium'
                    : isFocused
                      ? 'bg-muted/70 text-foreground'
                      : 'text-foreground hover:bg-muted/70'
                }`}
              >
                <span className="truncate">{opt.label}</span>
                {isSelected && <Check size={14} className="text-primary shrink-0" strokeWidth={2.4} />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
