"use client";

export type WaterfallItem = {
  label: string;
  value: number; // annualized, as a decimal (0.01 = 1%)
  tone: "good" | "bad" | "neutral";
};

const TONE_COLOR: Record<WaterfallItem["tone"], string> = {
  good: "var(--status-good)",
  bad: "var(--status-critical)",
  neutral: "var(--series-1)",
};

export function WaterfallChart({ items }: { items: WaterfallItem[] }) {
  const maxAbs = Math.max(...items.map((i) => Math.abs(i.value)), 0.0001);

  return (
    <div className="grid gap-2.5">
      {items.map((item) => {
        const widthPct = (Math.abs(item.value) / maxAbs) * 100;
        return (
          <div key={item.label} className="grid grid-cols-[140px_1fr_70px] items-center gap-2">
            <span className="text-[11.5px]" style={{ color: "var(--text-secondary)" }}>
              {item.label}
            </span>
            <div className="h-3.5 rounded-sm" style={{ background: "var(--gridline)" }}>
              <div
                className="h-3.5 rounded-sm"
                style={{ width: `${widthPct}%`, background: TONE_COLOR[item.tone] }}
              />
            </div>
            <span
              className="tabular text-right text-[11.5px] font-medium"
              style={{ color: TONE_COLOR[item.tone] }}
            >
              {(item.value * 100).toFixed(2)}%
            </span>
          </div>
        );
      })}
    </div>
  );
}
