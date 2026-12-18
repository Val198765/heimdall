"use client";

import { useEffect, useRef } from "react";
import {
  createChart,
  createSeriesMarkers,
  LineSeries,
  type IChartApi,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import {
  chartOptionsForTheme,
  resolveChartTheme,
  resolveCssColor,
  useChartTheme,
} from "./chartTheme";

export type PerformancePoint = {
  date: string; // YYYY-MM-DD
  portfolio_cum_return: number;
  benchmark_cum_return: number;
};

// DOM/CSS legends can use these directly; canvas colours are resolved via resolveCssColor().
const SERIES_1 = "var(--series-1)"; // portfolio / alpha
const SERIES_2 = "var(--series-2)"; // benchmark / beta

function toUtc(dateStr: string): UTCTimestamp {
  return (new Date(dateStr + "T00:00:00Z").getTime() / 1000) as UTCTimestamp;
}

export function PerformanceChart({
  data,
  portfolioLabel = "Portfolio",
  benchmarkLabel = "Benchmark",
  markerDates = [],
}: {
  data: PerformancePoint[];
  portfolioLabel?: string;
  benchmarkLabel?: string;
  /** YYYY-MM-DD dates (e.g. blotter submission days) to flag on the portfolio line -- "a
   * rebalance happened here", so a move on the chart can be traced back to what caused it. */
  markerDates?: string[];
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const portfolioSeriesRef = useRef<ISeriesApi<"Line"> | null>(null);
  const benchmarkSeriesRef = useRef<ISeriesApi<"Line"> | null>(null);
  const markersRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const theme = useChartTheme(containerRef);

  useEffect(() => {
    if (!containerRef.current) return;
    const container = containerRef.current;

    const chart = createChart(container, {
      ...chartOptionsForTheme(resolveChartTheme(container)),
      handleScroll: false,
      handleScale: false,
    });

    const portfolioSeries = chart.addSeries(LineSeries, {
      color: resolveCssColor(SERIES_1, container),
      lineWidth: 2,
      priceFormat: { type: "percent", precision: 1 },
      lastValueVisible: false,
      priceLineVisible: false,
    });

    const benchmarkSeries = chart.addSeries(LineSeries, {
      color: resolveCssColor(SERIES_2, container),
      lineWidth: 2,
      priceFormat: { type: "percent", precision: 1 },
      lastValueVisible: false,
      priceLineVisible: false,
    });

    chartRef.current = chart;
    portfolioSeriesRef.current = portfolioSeries;
    benchmarkSeriesRef.current = benchmarkSeries;
    markersRef.current = createSeriesMarkers(portfolioSeries, []);

    const resizeObserver = new ResizeObserver((entries) => {
      const { width, height } = entries[0].contentRect;
      chart.resize(width, height);
    });
    resizeObserver.observe(containerRef.current);

    return () => {
      resizeObserver.disconnect();
      chart.remove();
    };
  }, []);

  // Keep canvas-painted colours in sync when the theme switches (e.g. print/light).
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    const container = containerRef.current;
    chart.applyOptions(chartOptionsForTheme(theme));
    portfolioSeriesRef.current?.applyOptions({ color: resolveCssColor(SERIES_1, container) });
    benchmarkSeriesRef.current?.applyOptions({ color: resolveCssColor(SERIES_2, container) });
  }, [theme]);

  useEffect(() => {
    if (!portfolioSeriesRef.current || !benchmarkSeriesRef.current) return;
    portfolioSeriesRef.current.setData(
      data.map((d) => ({ time: toUtc(d.date), value: d.portfolio_cum_return * 100 }))
    );
    benchmarkSeriesRef.current.setData(
      data.map((d) => ({ time: toUtc(d.date), value: d.benchmark_cum_return * 100 }))
    );
    chartRef.current?.timeScale().fitContent();
  }, [data]);

  useEffect(() => {
    if (!markersRef.current) return;
    const markerDateSet = new Set(markerDates);
    const markerColor = resolveCssColor(SERIES_2, containerRef.current);
    markersRef.current.setMarkers(
      data
        .filter((d) => markerDateSet.has(d.date))
        .map((d) => ({
          time: toUtc(d.date),
          position: "belowBar" as const,
          color: markerColor,
          shape: "arrowUp" as const,
          text: "Rebalance",
        }))
    );
  }, [data, markerDates, theme]);

  return (
    <div>
      <div className="mb-2 flex items-center gap-4 text-[11px]" style={{ color: "var(--text-secondary)" }}>
        <span className="flex items-center gap-1.5">
          <span className="inline-block h-0.5 w-3" style={{ background: SERIES_1 }} />
          {portfolioLabel}
        </span>
        <span className="flex items-center gap-1.5">
          <span className="inline-block h-0.5 w-3" style={{ background: SERIES_2 }} />
          {benchmarkLabel}
        </span>
      </div>
      <div ref={containerRef} className="h-72 w-full" />
    </div>
  );
}
