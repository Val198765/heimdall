"use client";

import { useEffect, useRef, useState } from "react";
import {
  createChart,
  LineSeries,
  type IChartApi,
  type ISeriesApi,
  type UTCTimestamp,
} from "lightweight-charts";
import {
  chartOptionsForTheme,
  resolveChartTheme,
  resolveCssColor,
  useChartTheme,
} from "./chartTheme";

export type NamedSeries = {
  name: string;
  color: string;
  points: { date: string; value: number }[];
};

function toUtc(dateStr: string): UTCTimestamp {
  return (new Date(dateStr + "T00:00:00Z").getTime() / 1000) as UTCTimestamp;
}

function formatHoverValue(value: number, valueFormat: "percent" | "dollar" | "number"): string {
  if (valueFormat === "percent") return `${value.toFixed(2)}%`;
  if (valueFormat === "dollar") return `$${(value / 1_000_000).toFixed(2)}M`;
  return value.toFixed(2);
}

export function MultiSeriesChart({
  series,
  height = 288,
  valueFormat = "percent",
}: {
  series: NamedSeries[];
  height?: number;
  valueFormat?: "percent" | "dollar" | "number";
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRefs = useRef<ISeriesApi<"Line">[]>([]);
  const [hoverValues, setHoverValues] = useState<(number | null)[] | null>(null);
  const theme = useChartTheme(containerRef);

  useEffect(() => {
    if (!containerRef.current) return;

    const chart = createChart(containerRef.current, {
      ...chartOptionsForTheme(resolveChartTheme(containerRef.current)),
      handleScroll: false,
      handleScale: false,
    });
    chartRef.current = chart;

    chart.subscribeCrosshairMove((param) => {
      if (!param.time || !param.point) {
        setHoverValues(null);
        return;
      }
      setHoverValues(
        seriesRefs.current.map((ls) => {
          const point = param.seriesData.get(ls);
          if (!point || !("value" in point)) return null;
          return point.value;
        })
      );
    });

    const resizeObserver = new ResizeObserver((entries) => {
      const { width, height: h } = entries[0].contentRect;
      chart.resize(width, h);
    });
    resizeObserver.observe(containerRef.current);

    return () => {
      resizeObserver.disconnect();
      chart.remove();
      chartRef.current = null;
      seriesRefs.current = [];
    };
  }, []);

  // Keep canvas-painted colours in sync when the theme switches (e.g. print/light).
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    const container = containerRef.current;
    chart.applyOptions(chartOptionsForTheme(theme));
    seriesRefs.current.forEach((lineSeries, i) => {
      const s = series[i];
      if (s) lineSeries.applyOptions({ color: resolveCssColor(s.color, container) });
    });
  }, [theme, series]);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    for (const existing of seriesRefs.current) {
      chart.removeSeries(existing);
    }
    seriesRefs.current = [];
    for (const s of series) {
      const lineSeries = chart.addSeries(LineSeries, {
        // Lightweight-charts paints to canvas and cannot parse CSS `var(...)`; resolve it first.
        color: resolveCssColor(s.color, containerRef.current),
        lineWidth: 2,
        priceFormat:
          valueFormat === "percent"
            ? { type: "percent", precision: 1 }
            : valueFormat === "dollar"
              ? { type: "custom", formatter: (v: number) => `$${(v / 1_000_000).toFixed(2)}M`, minMove: 1000 }
              : { type: "custom", formatter: (v: number) => v.toFixed(2), minMove: 0.01 },
        lastValueVisible: false,
        priceLineVisible: false,
      });
      lineSeries.setData(
        s.points.map((p) => ({ time: toUtc(p.date), value: valueFormat === "percent" ? p.value * 100 : p.value }))
      );
      seriesRefs.current.push(lineSeries);
    }
    chart.timeScale().fitContent();
    setHoverValues(null);
  }, [series, valueFormat]);

  return (
    <div>
      <div className="mb-2 flex flex-wrap items-center gap-4 text-[11px]" style={{ color: "var(--text-secondary)" }}>
        {series.map((s, i) => {
          const hovered = hoverValues?.[i];
          return (
            <span key={s.name} className="flex items-center gap-1.5">
              <span className="inline-block h-0.5 w-3" style={{ background: s.color }} />
              {s.name}
              {hovered !== null && hovered !== undefined && (
                <span className="tabular" style={{ color: "var(--text-primary)" }}>
                  {formatHoverValue(hovered, valueFormat)}
                </span>
              )}
            </span>
          );
        })}
      </div>
      <div ref={containerRef} style={{ height }} className="w-full" />
    </div>
  );
}
