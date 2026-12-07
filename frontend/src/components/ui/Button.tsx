/** Nút dùng chung với các kiểu primary / outline / icon / ghost. */
import { ButtonHTMLAttributes, ReactNode } from 'react';

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'primary' | 'outline' | 'icon' | 'ghost';
  children: ReactNode;
}

/** Nút theo kiểu chọn. */
export const Button = ({
  variant = 'primary',
  className = '',
  children,
  disabled,
  ...props
}: ButtonProps) => {
  const baseStyle =
    'transition-colors focus-visible:ring-ring focus-visible:ring-2 focus-visible:outline-none flex items-center justify-center';

  const variants = {
    primary:
      'w-full rounded-xl bg-primary px-4 py-2.5 text-[14px] font-semibold text-primary-foreground shadow-xs hover:bg-accent disabled:opacity-60 disabled:cursor-not-allowed',
    outline:
      'w-full gap-2.5 rounded-xl border border-border bg-card px-4 py-2.5 text-[13.5px] font-medium text-foreground shadow-2xs hover:bg-muted disabled:opacity-60 disabled:cursor-not-allowed',
    icon: 'rounded-lg p-1.5 text-sidebar-foreground/60 hover:bg-sidebar-accent hover:text-sidebar-foreground',
    ghost: 'rounded-lg text-sidebar-foreground/60 hover:text-sidebar-foreground',
  };

  return (
    <button
      className={`${baseStyle} ${variants[variant]} ${className}`}
      disabled={disabled}
      {...props}
    >
      {children}
    </button>
  );
};
