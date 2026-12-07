/** Ô nhập có nhãn và icon dùng chung. */
import { forwardRef, InputHTMLAttributes, ReactNode } from 'react';

interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  label: string;
  icon?: ReactNode;
  onIconClick?: () => void;
}

/** Ô nhập có nhãn, icon bấm được (vd hiện mật khẩu). */
export const Input = forwardRef<HTMLInputElement, InputProps>(
  ({ label, id, icon, onIconClick, className = '', ...props }, ref) => {
    return (
      <div className={`relative space-y-1.5 ${className}`}>
        <label htmlFor={id} className="text-foreground block text-[12.5px] font-medium">
          {label}
        </label>
        <div className="relative">
          <input
            id={id}
            ref={ref}
            className="border-input bg-card text-foreground placeholder:text-muted-foreground focus:border-primary focus:ring-ring/20 block w-full rounded-xl border px-3.5 py-2.5 text-[16px] shadow-2xs transition-colors outline-none focus:ring-2 disabled:cursor-not-allowed disabled:opacity-60 sm:text-[14px]"
            {...props}
          />
          {icon && (
            <button
              type="button"
              onClick={onIconClick}
              aria-label="Hiện hoặc ẩn mật khẩu"
              className="text-muted-foreground hover:text-foreground focus-visible:ring-ring absolute top-1/2 right-3 -translate-y-1/2 rounded-lg p-1 transition-colors focus-visible:ring-2 focus-visible:outline-none"
            >
              {icon}
            </button>
          )}
        </div>
      </div>
    );
  }
);
Input.displayName = 'Input';
