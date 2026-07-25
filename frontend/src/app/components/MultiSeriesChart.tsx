"use client";

import { useEffect, useRef } from "react";
import {
  createChart,
  LineSeries,
  type IChartApi,
  type ISeriesApi,
  type UTCTimestamp,
} from "lightweight-charts";

export type NamedSeries = {
  name: string;
  color: string;
  points: { date: string; value: number }[];
};

const GRIDLINE = "#2c2c2a";
const TEXT_MUTED = "#898781";
const PANEL = "#1a1a19";

function toUtc(dateStr: string): UTCTimestamp {
  return (new Date(dateStr + "T00:00:00Z").getTime() / 1000) as UTCTimestamp;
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

  useEffect(() => {
    if (!containerRef.current) return;

    const chart = createChart(containerRef.current, {
      layout: {
        background: { color: PANEL },
        textColor: TEXT_MUTED,
        fontSize: 11,
        fontFamily: "var(--font-geist-mono), ui-monospace, monospace",
      },
      grid: {
        vertLines: { visible: false },
        horzLines: { color: GRIDLINE, style: 0 },
      },
      rightPriceScale: { borderColor: GRIDLINE },
      timeScale: { borderColor: GRIDLINE, timeVisible: false },
      crosshair: {
        vertLine: { color: TEXT_MUTED, width: 1, style: 3, labelBackgroundColor: PANEL },
        horzLine: { color: TEXT_MUTED, width: 1, style: 3, labelBackgroundColor: PANEL },
      },
      handleScroll: false,
      handleScale: false,
    });
    chartRef.current = chart;

    const resizeObserver = new ResizeObserver((entries) => {
      const { width, height: h } = entries[0].contentRect;
      chart.resize(width, h);
    });
    resizeObserver.observe(containerRef.current);

    return () => {
      resizeObserver.disconnect();
      chart.remove();
      seriesRefs.current = [];
    };
  }, []);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    for (const existing of seriesRefs.current) {
      chart.removeSeries(existing);
    }
    seriesRefs.current = [];
    for (const s of series) {
      const lineSeries = chart.addSeries(LineSeries, {
        color: s.color,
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
  }, [series, valueFormat]);

  return (
    <div>
      <div className="mb-2 flex flex-wrap items-center gap-4 text-[11px]" style={{ color: "var(--text-secondary)" }}>
        {series.map((s) => (
          <span key={s.name} className="flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-3" style={{ background: s.color }} />
            {s.name}
          </span>
        ))}
      </div>
      <div ref={containerRef} style={{ height }} className="w-full" />
    </div>
  );
}
