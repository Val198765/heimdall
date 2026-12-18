"use client";

import { useEffect, useState, type RefObject } from "react";
import type { ChartOptions, DeepPartial } from "lightweight-charts";

/** Concrete colour tokens for canvas-based charts (lightweight-charts).
 *
 * The rest of the UI styles with CSS custom properties (`var(--series-1)`, `var(--panel)`,
 * ...), which the browser resolves for DOM/SVG. lightweight-charts paints to a <canvas>, and
 * Canvas 2D contexts do NOT understand `var(...)` -- passing one through yields an invalid
 * colour (rendered black/transparent). Every colour handed to lightweight-charts must therefore
 * be resolved to a concrete value first, and re-resolved whenever the active theme changes
 * (print/light, prefers-color-scheme, or a `data-theme`/class swap on <html>). */
export type ChartTheme = {
  background: string;
  textPrimary: string;
  textSecondary: string;
  textMuted: string;
  gridline: string;
  baseline: string;
  border: string;
  fontFamily: string;
  series: string[];
  statusGood: string;
  statusWarning: string;
  statusSerious: string;
  statusCritical: string;
};

/** Mirrors the `:root` defaults in globals.css so SSR / pre-hydration reads stay sane. */
const FALLBACK_THEME: ChartTheme = {
  background: "#1a1a19",
  textPrimary: "#ffffff",
  textSecondary: "#c3c2b7",
  textMuted: "#898781",
  gridline: "#2c2c2a",
  baseline: "#383835",
  border: "rgba(255, 255, 255, 0.1)",
  fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
  series: ["#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#9085e9"],
  statusGood: "#0ca30c",
  statusWarning: "#fab219",
  statusSerious: "#ec835a",
  statusCritical: "#e66767",
};

/** Resolves CSS custom properties (`var(--x)` / `var(--x, fallback)`, including nested
 * references) against the computed style of `element`. Values without `var(` pass through. */
export function resolveCssColor(
  value: string,
  element?: Element | null,
): string {
  const input = value.trim();
  if (!input.includes("var(")) return input;
  if (typeof window === "undefined" || typeof document === "undefined") return input;

  const target = element ?? document.documentElement;
  const style = window.getComputedStyle(target);

  const substitute = (text: string, depth: number): string => {
    if (depth > 12) return text;
    let out = "";
    let cursor = 0;
    while (cursor < text.length) {
      const start = text.indexOf("var(", cursor);
      if (start === -1) {
        out += text.slice(cursor);
        break;
      }
      out += text.slice(cursor, start);

      // Find the matching close paren for this var(). The scan starts just after the
      // opening "var(", so seed the depth at 1 for that already-open parenthesis.
      let parens = 1;
      let end = start + 4;
      for (; end < text.length; end++) {
        if (text[end] === "(") parens++;
        else if (text[end] === ")") {
          parens--;
          if (parens === 0) break;
        }
      }
      if (parens !== 0) {
        out += text.slice(start);
        break;
      }

      const inner = text.slice(start + 4, end);
      let comma = -1;
      let nested = 0;
      for (let i = 0; i < inner.length; i++) {
        if (inner[i] === "(") nested++;
        else if (inner[i] === ")") nested--;
        else if (inner[i] === "," && nested === 0) {
          comma = i;
          break;
        }
      }
      const name = (comma === -1 ? inner : inner.slice(0, comma)).trim();
      const fallback = comma === -1 ? "" : inner.slice(comma + 1).trim();
      const custom = style.getPropertyValue(name).trim();
      const replacement = custom || fallback;
      out += replacement ? substitute(replacement, depth + 1) : "";
      cursor = end + 1;
    }
    return out;
  };

  const resolved = substitute(input, 0).trim();
  return resolved || input;
}

/** Reads the current theme's CSS custom properties off the DOM as concrete colour strings. */
export function resolveChartTheme(element?: Element | null): ChartTheme {
  if (typeof window === "undefined" || typeof document === "undefined") {
    return FALLBACK_THEME;
  }
  const target = element ?? document.documentElement;
  const style = window.getComputedStyle(target);
  const read = (name: string, fallback: string): string =>
    style.getPropertyValue(name).trim() || fallback;

  const monoVar = style.getPropertyValue("--font-geist-mono").trim();
  const fontFamily = monoVar
    ? `${monoVar}, ui-monospace, monospace`
    : "ui-monospace, SFMono-Regular, Menlo, monospace";

  return {
    background: read("--panel", FALLBACK_THEME.background),
    textPrimary: read("--text-primary", FALLBACK_THEME.textPrimary),
    textSecondary: read("--text-secondary", FALLBACK_THEME.textSecondary),
    textMuted: read("--text-muted", FALLBACK_THEME.textMuted),
    gridline: read("--gridline", FALLBACK_THEME.gridline),
    baseline: read("--baseline", FALLBACK_THEME.baseline),
    border: read("--border", FALLBACK_THEME.border),
    fontFamily,
    series: FALLBACK_THEME.series.map((fallback, i) =>
      read(`--series-${i + 1}`, fallback)
    ),
    statusGood: read("--status-good", FALLBACK_THEME.statusGood),
    statusWarning: read("--status-warning", FALLBACK_THEME.statusWarning),
    statusSerious: read("--status-serious", FALLBACK_THEME.statusSerious),
    statusCritical: read("--status-critical", FALLBACK_THEME.statusCritical),
  };
}

/** Shared lightweight-charts layout/grid/axis/crosshair options for a resolved theme. */
export function chartOptionsForTheme(theme: ChartTheme): DeepPartial<ChartOptions> {
  return {
    layout: {
      background: { color: theme.background },
      textColor: theme.textMuted,
      fontSize: 11,
      fontFamily: theme.fontFamily,
    },
    grid: {
      vertLines: { visible: false },
      horzLines: { color: theme.gridline, style: 0 },
    },
    rightPriceScale: { borderColor: theme.gridline },
    timeScale: { borderColor: theme.gridline, timeVisible: false },
    crosshair: {
      vertLine: {
        color: theme.textMuted,
        width: 1,
        style: 3,
        labelBackgroundColor: theme.background,
      },
      horzLine: {
        color: theme.textMuted,
        width: 1,
        style: 3,
        labelBackgroundColor: theme.background,
      },
    },
  };
}

function sameTheme(a: ChartTheme, b: ChartTheme): boolean {
  return (
    a.background === b.background &&
    a.textPrimary === b.textPrimary &&
    a.textSecondary === b.textSecondary &&
    a.textMuted === b.textMuted &&
    a.gridline === b.gridline &&
    a.baseline === b.baseline &&
    a.border === b.border &&
    a.fontFamily === b.fontFamily &&
    a.statusGood === b.statusGood &&
    a.statusWarning === b.statusWarning &&
    a.statusSerious === b.statusSerious &&
    a.statusCritical === b.statusCritical &&
    a.series.length === b.series.length &&
    a.series.every((c, i) => c === b.series[i])
  );
}

/** Resolves the chart theme after mount and keeps it current across theme/print changes. */
export function useChartTheme(
  ref?: RefObject<HTMLElement | null>,
): ChartTheme {
  const [theme, setTheme] = useState<ChartTheme>(FALLBACK_THEME);

  useEffect(() => {
    const read = () => {
      const next = resolveChartTheme(ref?.current ?? document.documentElement);
      setTheme((prev) => (sameTheme(prev, next) ? prev : next));
    };
    read();

    // Attribute swaps on html/body are how a theme toggle or color-scheme override is applied.
    const observer = new MutationObserver(read);
    const options: MutationObserverInit = {
      attributes: true,
      attributeFilter: ["class", "style", "data-theme", "data-color-scheme"],
    };
    observer.observe(document.documentElement, options);
    if (document.body) observer.observe(document.body, options);

    const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");
    const printQuery = window.matchMedia("print");
    darkQuery.addEventListener?.("change", read);
    printQuery.addEventListener?.("change", read);
    window.addEventListener("beforeprint", read);
    window.addEventListener("afterprint", read);

    return () => {
      observer.disconnect();
      darkQuery.removeEventListener?.("change", read);
      printQuery.removeEventListener?.("change", read);
      window.removeEventListener("beforeprint", read);
      window.removeEventListener("afterprint", read);
    };
  }, [ref]);

  return theme;
}
