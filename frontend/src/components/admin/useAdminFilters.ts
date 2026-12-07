'use client';
/** Hook bộ lọc thời gian / hãng của trang admin, lưu trên URL. */

import { useCallback, useMemo } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';

/** Bộ lọc dùng chung trên mọi tab admin, lưu trên URL (?from=&to=&airline=) để chia sẻ link được. */
export function useAdminFilters() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();

  const period = useMemo(
    () => ({
      from: params.get('from') || undefined,
      to: params.get('to') || undefined,
      airline: params.get('airline') || undefined,
    }),
    [params],
  );

  const set = useCallback(
    (patch: Record<string, string | undefined>) => {
      const next = new URLSearchParams(params.toString());
      Object.entries(patch).forEach(([k, v]) => (v ? next.set(k, v) : next.delete(k)));
      router.replace(`${pathname}?${next.toString()}`, { scroll: false });
    },
    [params, pathname, router],
  );

  return { period, params, set };
}

/** Ngày theo giờ máy dạng YYYY-MM-DD. */
const iso = (d: Date) => {
  const z = new Date(d.getTime() - d.getTimezoneOffset() * 60000);
  return z.toISOString().slice(0, 10);
};

/** Khoảng N ngày gần nhất tính cả hôm nay. */
export const presetRange = (days: number) => {
  const to = new Date();
  const from = new Date();
  from.setDate(to.getDate() - (days - 1));
  return { from: iso(from), to: iso(to) };
};
