'use client';
/** Hook tải dữ liệu bất đồng bộ (đang tải, lỗi, tải lại) và hook polling cho trang admin. */

import { useCallback, useEffect, useRef, useState } from 'react';
import { errorText } from '@/services/adminAPI';

/**
 * Tải dữ liệu cho 1 bảng / khối: { data, error, loading, reload }.
 * `load` đổi (deps của useCallback ở nơi gọi đổi) → tải lại. Kết quả của lần gọi cũ về muộn bị bỏ.
 */
export function useAsync<T>(load: () => Promise<T>) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const callId = useRef(0);

  // chỉ gọi setState trong callback của promise (luật react-hooks/set-state-in-effect của React Compiler)
  const fetchInto = useCallback(
    (id: number) =>
      load()
        .then((result) => {
          if (id !== callId.current) return;
          setData(result);
          setError('');
        })
        .catch((e) => {
          if (id === callId.current) setError(errorText(e));
        })
        .finally(() => {
          if (id === callId.current) setLoading(false);
        }),
    [load],
  );

  /** Tải lại (gọi từ nút bấm / sau thao tác ghi / polling). */
  const reload = useCallback(() => {
    const id = ++callId.current;
    setLoading(true);
    return fetchInto(id);
  }, [fetchInto]);

  useEffect(() => {
    const id = ++callId.current;
    Promise.resolve().then(() => {
      if (id === callId.current) setLoading(true);
    });
    fetchInto(id);
  }, [fetchInto]);

  return { data, error, loading, reload, setData };
}

/** Gọi `tick` mỗi `intervalMs` khi `enabled`; tắt enabled / rời trang → dừng. */
export function usePolling(tick: () => void, intervalMs: number, enabled: boolean) {
  const latest = useRef(tick);
  useEffect(() => {
    latest.current = tick;
  }, [tick]);
  useEffect(() => {
    if (!enabled) return;
    const timer = window.setInterval(() => latest.current(), intervalMs);
    return () => window.clearInterval(timer);
  }, [intervalMs, enabled]);
}
