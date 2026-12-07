'use client';
/** Toaster thông báo (sonner) theo theme sáng / tối. */

import { useEffect, useState } from 'react';
import { Toaster } from 'sonner';
import { AlertCircle, AlertTriangle, CheckCircle2, Info, Loader2 } from 'lucide-react';

/** Toaster đổi theme theo class của thẻ html. */
export default function AppToaster() {
  const [theme, setTheme] = useState<'light' | 'dark'>('light');

  useEffect(() => {
    const root = document.documentElement;
    const syncTheme = () => {
      setTheme(root.classList.contains('dark') ? 'dark' : 'light');
    };
    syncTheme();

    const observer = new MutationObserver(syncTheme);
    observer.observe(root, { attributes: true, attributeFilter: ['class'] });
    return () => observer.disconnect();
  }, []);

  return (
    <Toaster
      theme={theme}
      position="top-center"
      offset={16}
      visibleToasts={3}
      expand={false}
      closeButton
      toastOptions={{
        unstyled: true,
        classNames: {
          toast:
            'group bg-card text-foreground border border-border/80 shadow-lg rounded-xl px-4 py-3 flex items-center gap-3 w-full max-w-[400px] pointer-events-auto transition-all',
          title: 'text-foreground text-sm font-medium leading-snug',
          description: 'text-muted-foreground text-xs leading-relaxed mt-0.5',
          content: 'flex-1 min-w-0',
          icon: 'shrink-0 !m-0 !w-auto !h-auto',
          actionButton:
            'bg-primary/10 hover:bg-primary/15 text-primary text-xs font-medium rounded-lg px-2.5 py-1.5 shrink-0 transition-colors cursor-pointer',
          cancelButton:
            'bg-muted hover:bg-muted/80 text-muted-foreground text-xs font-medium rounded-lg px-2.5 py-1.5 shrink-0 transition-colors cursor-pointer',
          closeButton:
            'bg-card text-muted-foreground hover:text-foreground hover:bg-muted border border-border/70 rounded-full size-5 flex items-center justify-center transition-colors shadow-2xs',
          error: 'border-destructive/30 border-l-2 border-l-destructive',
        },
      }}
      icons={{
        success: (
          <span className="bg-teal-soft text-teal flex size-7 shrink-0 items-center justify-center rounded-full">
            <CheckCircle2 size={15} strokeWidth={2.3} />
          </span>
        ),
        error: (
          <span className="bg-destructive/10 text-destructive flex size-7 shrink-0 items-center justify-center rounded-full">
            <AlertCircle size={15} strokeWidth={2.3} />
          </span>
        ),
        warning: (
          <span className="bg-accent/10 text-accent flex size-7 shrink-0 items-center justify-center rounded-full">
            <AlertTriangle size={15} strokeWidth={2.3} />
          </span>
        ),
        info: (
          <span className="bg-teal-soft text-teal flex size-7 shrink-0 items-center justify-center rounded-full">
            <Info size={15} strokeWidth={2.3} />
          </span>
        ),
        loading: (
          <span className="bg-teal-soft text-teal flex size-7 shrink-0 items-center justify-center rounded-full">
            <Loader2 size={15} strokeWidth={2.3} className="animate-spin" />
          </span>
        ),
      }}
    />
  );
}
