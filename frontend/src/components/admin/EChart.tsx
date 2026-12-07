'use client';
/** Component biểu đồ ECharts dùng trên trang admin, màu theo theme hiện tại. */

import { useEffect, useRef } from 'react';
import type { EChartsOption } from 'echarts';

const CHART_VAR_NAMES = ['--chart-1', '--chart-2', '--chart-3', '--chart-4', '--chart-5'] as const;

/** Đọc màu biểu đồ và màu chữ / lưới từ biến CSS của theme. */
function readThemePalette(el: HTMLElement) {
  const styles = window.getComputedStyle(el);
  const read = (name: string, fallback: string) => styles.getPropertyValue(name).trim() || fallback;
  const charts = CHART_VAR_NAMES.map((name, idx) =>
    read(name, ['#800020', '#9a1b32', '#be123c', '#d44a63', '#ea869a'][idx])
  );
  return {
    charts,
    background: read('--background', '#fdf8f9'),
    card: read('--card', '#ffffff'),
    foreground: read('--foreground', '#3d0a0d'),
    muted: read('--muted', '#f4e7ea'),
    mutedForeground: read('--muted-foreground', '#7c5c5f'),
    border: read('--border', '#e5d1d4'),
  };
}

/** Gắn màu theme vào cấu hình biểu đồ. */
function buildThemedOption(option: EChartsOption, el: HTMLElement): EChartsOption {
  const theme = readThemePalette(el);

  const patchAxis = (axis: EChartsOption['xAxis'] | EChartsOption['yAxis']) => {
    const applyOne = (a: Record<string, unknown>) => ({
      ...a,
      axisLabel: {
        ...((a.axisLabel as Record<string, unknown> | undefined) || {}),
        color: theme.mutedForeground,
      },
      axisLine: a.axisLine
        ? {
            ...(a.axisLine as Record<string, unknown>),
            lineStyle: {
              ...(((a.axisLine as Record<string, unknown>).lineStyle as Record<string, unknown> | undefined) || {}),
              color: theme.border,
            },
          }
        : a.axisLine,
      splitLine: a.splitLine
        ? {
            ...(a.splitLine as Record<string, unknown>),
            lineStyle: {
              ...(((a.splitLine as Record<string, unknown>).lineStyle as Record<string, unknown> | undefined) || {}),
              color: theme.border,
            },
          }
        : a.splitLine,
    });
    if (!axis) return axis;
    return Array.isArray(axis)
      ? axis.map((item) => applyOne(item as Record<string, unknown>))
      : applyOne(axis as Record<string, unknown>);
  };

  const patchVisualMap = (vm: EChartsOption['visualMap']) => {
    const applyOne = (v: Record<string, unknown>) => {
      const inRange = (v.inRange as Record<string, unknown> | undefined) || {};
      return {
        ...v,
        inRange: {
          ...inRange,
          color: [theme.muted, theme.charts[4], theme.charts[0]],
        },
        textStyle: {
          ...((v.textStyle as Record<string, unknown> | undefined) || {}),
          color: theme.mutedForeground,
        },
      };
    };
    if (!vm) return vm;
    return Array.isArray(vm)
      ? vm.map((item) => applyOne(item as Record<string, unknown>))
      : applyOne(vm as Record<string, unknown>);
  };

  const patchSeries = (series: EChartsOption['series']) => {
    const applyOne = (s: Record<string, unknown>) => {
      if (s.type === 'heatmap') {
        return {
          ...s,
          itemStyle: {
            ...((s.itemStyle as Record<string, unknown> | undefined) || {}),
            borderColor: theme.card,
          },
        };
      }
      return s;
    };
    if (!series) return series;
    return Array.isArray(series)
      ? series.map((item) => applyOne(item as Record<string, unknown>))
      : applyOne(series as Record<string, unknown>);
  };

  return {
    ...option,
    color: option.color || theme.charts,
    textStyle: {
      color: theme.foreground,
      ...((option.textStyle as Record<string, unknown> | undefined) || {}),
    },
    tooltip: {
      backgroundColor: theme.card,
      borderColor: theme.border,
      textStyle: { color: theme.foreground },
      ...((option.tooltip as Record<string, unknown> | undefined) || {}),
    },
    xAxis: patchAxis(option.xAxis) as EChartsOption['xAxis'],
    yAxis: patchAxis(option.yAxis) as EChartsOption['yAxis'],
    visualMap: patchVisualMap(option.visualMap) as EChartsOption['visualMap'],
    series: patchSeries(option.series) as EChartsOption['series'],
  };
}

/**
 * Bọc ECharts (dùng cho heatmap và các biểu đồ quản trị).
 * Tự đọc các biến --chart-1 đến --chart-5 qua getComputedStyle để khớp tông màu Light/Dark.
 * onClick nhận `params.data` của điểm được bấm.
 */
export default function EChart({ option, onClick }: { option: EChartsOption; onClick?: (data: unknown) => void }) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let disposed = false;
    let chart: import('echarts').ECharts | undefined;
    let observer: ResizeObserver | undefined;
    let themeObserver: MutationObserver | undefined;

    import('echarts').then((echarts) => {
      if (disposed || !ref.current) return;
      const el = ref.current;
      chart = echarts.init(el, undefined, { renderer: 'svg' });
      const apply = () => {
        if (!disposed && chart && el) {
          chart.setOption(buildThemedOption(option, el), true);
        }
      };
      apply();
      if (onClick) chart.on('click', (p) => onClick(p.data));
      observer = new ResizeObserver(() => chart?.resize());
      observer.observe(el);

      themeObserver = new MutationObserver(() => apply());
      themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['class', 'style'] });
    });

    return () => {
      disposed = true;
      themeObserver?.disconnect();
      observer?.disconnect();
      chart?.dispose();
    };
  }, [option, onClick]);

  return <div ref={ref} className="h-full w-full" />;
}
