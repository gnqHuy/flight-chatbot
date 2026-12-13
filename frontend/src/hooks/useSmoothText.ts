'use client';
/**
 * Hiện dần câu trả lời đang stream thay vì hiện cả cục khi mỗi mảnh chữ tới. Dùng ở ChatWindow cho bong bóng nháp.
 *
 * Vì sao cần: backend gửi chữ THEO TỪNG ĐOẠN (graph/stream_format — phải hậu xử lý xong đoạn mới gửi được), mỗi lần
 * 200–400 ký tự → giao diện nhảy từng cục, trông "cứng". Hook giữ chữ đã nhận làm đích, mỗi khung hình hiện thêm một
 * ít; tốc độ tự tăng theo lượng chữ còn tồn (luôn đuổi kịp trong ~DRAIN_SECONDS), không bao giờ chậm hơn MIN_CHARS_PER_SECOND.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { visibleMarkdown } from '@/utils/streamingMarkdown';

// tốc độ hiện tối thiểu (~ tốc độ đọc lướt) — đoạn ngắn vẫn chạy đều, không bò từng chữ
const MIN_CHARS_PER_SECOND = 90;
// chữ còn tồn được hiện hết trong khoảng này → đoạn dài tới vẫn kịp, không tụt xa sau backend
const DRAIN_SECONDS = 0.9;
// stream xong (finish): chạy nốt nhanh hơn để khách không phải chờ hiệu ứng
const FINISH_DRAIN_SECONDS = 0.3;
// finish không bao giờ chờ quá mức này (tab ẩn → requestAnimationFrame dừng)
const FINISH_TIMEOUT_MS = 1500;
// cắt ở ranh giới từ nếu khoảng trắng gần đó: không hiện nửa chữ ("hành l")
const WORD_LOOKAHEAD = 12;

type SmoothText = {
  /** phần đang hiển thị (đã xử lý Markdown dở dang) */
  text: string;
  /** chạy nốt tới `finalText` (bản chuẩn của sự kiện done) rồi resolve */
  finish: (finalText: string) => Promise<void>;
  /** xoá chữ của lượt trước — gọi trước khi bắt đầu nháp mới */
  reset: () => void;
};

/** target = chữ đã nhận (null = không có nháp → xoá). */
export function useSmoothText(target: string | null): SmoothText {
  const [text, setText] = useState('');
  const targetRef = useRef('');
  const shownRef = useRef(0);             // số ký tự của target đã hiện
  const carryRef = useRef(0);             // phần lẻ ký tự dồn qua khung hình sau
  const frameRef = useRef<number | null>(null);
  const lastTimeRef = useRef<number | null>(null);
  const finishingRef = useRef(false);
  const waitersRef = useRef<Array<() => void>>([]);

  const resolveWaiters = useCallback(() => {
    const waiters = waitersRef.current;
    waitersRef.current = [];
    waiters.forEach((resolve) => resolve());
  }, []);

  const stop = useCallback(() => {
    if (frameRef.current !== null) cancelAnimationFrame(frameRef.current);
    frameRef.current = null;
    lastTimeRef.current = null;
  }, []);

  // hàm chạy mỗi khung hình nằm trong ref: requestAnimationFrame gọi lại chính nó qua ref (useCallback tự tham chiếu
  // chính nó bị lint react-hooks chặn)
  const stepRef = useRef<(time: number) => void>(() => {});
  useEffect(() => {
    stepRef.current = (time: number) => {
      const full = targetRef.current;
      const elapsed = lastTimeRef.current === null ? 0 : (time - lastTimeRef.current) / 1000;
      lastTimeRef.current = time;
      const remaining = full.length - shownRef.current;
      if (remaining <= 0) {
        stop();
        resolveWaiters();
        return;
      }
      const drainSeconds = finishingRef.current ? FINISH_DRAIN_SECONDS : DRAIN_SECONDS;
      const speed = Math.max(MIN_CHARS_PER_SECOND, remaining / drainSeconds);
      carryRef.current += speed * elapsed;
      const add = Math.floor(carryRef.current);
      if (add > 0) {
        carryRef.current -= add;
        shownRef.current = toWordBoundary(full, Math.min(full.length, shownRef.current + add));
        setText(visibleMarkdown(full, shownRef.current));
      }
      frameRef.current = requestAnimationFrame((nextTime) => stepRef.current(nextTime));
    };
  }, [resolveWaiters, stop]);

  const start = useCallback(() => {
    if (prefersReducedMotion()) {
      shownRef.current = targetRef.current.length;
      setText(targetRef.current);
      resolveWaiters();
      return;
    }
    if (frameRef.current === null) frameRef.current = requestAnimationFrame((time) => stepRef.current(time));
  }, [resolveWaiters]);

  useEffect(() => {
    if (target === null) {
      stop();
      resolveWaiters();
      return;
    }
    // finish đã nối bản chuẩn (dài hơn) vào đích → lần render sau với chữ nháp cũ không được cắt ngắn lại
    if (targetRef.current.startsWith(target)) {
      start();
      return;
    }
    // bản mới không nối tiếp phần đang hiện (không nên xảy ra) → hiện lại từ đầu
    if (!target.startsWith(targetRef.current.slice(0, shownRef.current))) shownRef.current = 0;
    targetRef.current = target;
    start();
  }, [target, start, stop, resolveWaiters]);

  useEffect(() => stop, [stop]);

  const finish = useCallback(
    (finalText: string) =>
      new Promise<void>((resolve) => {
        const current = targetRef.current.slice(0, shownRef.current);
        if (finalText.startsWith(current)) targetRef.current = finalText;
        finishingRef.current = true;
        if (shownRef.current >= targetRef.current.length) {
          resolve();
          return;
        }
        const timer = setTimeout(resolve, FINISH_TIMEOUT_MS);
        waitersRef.current.push(() => {
          clearTimeout(timer);
          resolve();
        });
        start();
      }),
    [start]
  );

  /** Gọi khi bắt đầu nháp mới (trong event handler, trước khi đặt nháp): xoá chữ và trạng thái của lượt trước. */
  const reset = useCallback(() => {
    stop();
    targetRef.current = '';
    shownRef.current = 0;
    carryRef.current = 0;
    finishingRef.current = false;
    setText('');
    resolveWaiters();
  }, [resolveWaiters, stop]);

  return { text: target === null ? '' : text, finish, reset };
}

/** Đẩy vị trí cắt tới khoảng trắng gần nhất phía sau (≤ WORD_LOOKAHEAD ký tự) để không hiện nửa từ. */
function toWordBoundary(full: string, position: number): number {
  if (position >= full.length) return full.length;
  const window = full.slice(position, position + WORD_LOOKAHEAD);
  const space = window.search(/\s/);
  return space < 0 ? position : position + space;
}

function prefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
}
