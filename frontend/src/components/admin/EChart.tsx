'use client';

import { useEffect, useRef } from 'react';
import type { EChartsOption } from 'echarts';

/**
 * Bọc ECharts (dùng cho heatmap). Nạp thư viện khi chạy ở trình duyệt để không làm nặng các trang khác.
 * onClick nhận `params.data` của điểm được bấm.
 */
export default function EChart({ option, onClick }: { option: EChartsOption; onClick?: (data: unknown) => void }) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let disposed = false;
    let chart: import('echarts').ECharts | undefined;
    let observer: ResizeObserver | undefined;
    import('echarts').then((echarts) => {
      if (disposed || !ref.current) return;
      chart = echarts.init(ref.current, undefined, { renderer: 'svg' });
      chart.setOption(option);
      if (onClick) chart.on('click', (p) => onClick(p.data));
      observer = new ResizeObserver(() => chart?.resize());
      observer.observe(ref.current);
    });
    return () => {
      disposed = true;
      observer?.disconnect();
      chart?.dispose();
    };
  }, [option, onClick]);

  return <div ref={ref} className="h-full w-full" />;
}
