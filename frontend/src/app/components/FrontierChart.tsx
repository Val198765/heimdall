"use client";

export type FrontierPoint = {
  risk_aversion: number;
  expected_return_annualized: number;
  volatility_annualized: number;
};

const WIDTH = 420;
const HEIGHT = 240;
const PAD = { top: 16, right: 16, bottom: 32, left: 48 };

export function FrontierChart({
  points,
  selected,
}: {
  points: FrontierPoint[];
  selected: FrontierPoint | null;
}) {
  if (points.length === 0) {
    return <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>No frontier yet.</p>;
  }

  const xs = points.map((p) => p.volatility_annualized);
  const ys = points.map((p) => p.expected_return_annualized);
  const xMin = Math.min(...xs, 0);
  const xMax = Math.max(...xs) * 1.1;
  const yMin = Math.min(...ys, 0);
  const yMax = Math.max(...ys) * 1.1;

  const plotW = WIDTH - PAD.left - PAD.right;
  const plotH = HEIGHT - PAD.top - PAD.bottom;

  const sx = (x: number) => PAD.left + ((x - xMin) / (xMax - xMin || 1)) * plotW;
  const sy = (y: number) => PAD.top + plotH - ((y - yMin) / (yMax - yMin || 1)) * plotH;

  const sorted = [...points].sort((a, b) => a.volatility_annualized - b.volatility_annualized);
  const pathD = sorted.map((p, i) => `${i === 0 ? "M" : "L"} ${sx(p.volatility_annualized)} ${sy(p.expected_return_annualized)}`).join(" ");

  const yTicks = 4;
  const xTicks = 4;

  return (
    <svg width={WIDTH} height={HEIGHT} className="w-full" viewBox={`0 0 ${WIDTH} ${HEIGHT}`}>
      {Array.from({ length: yTicks + 1 }).map((_, i) => {
        const y = yMin + ((yMax - yMin) * i) / yTicks;
        return (
          <g key={`y-${i}`}>
            <line x1={PAD.left} x2={WIDTH - PAD.right} y1={sy(y)} y2={sy(y)} stroke="var(--gridline)" strokeWidth={1} />
            <text x={PAD.left - 6} y={sy(y)} textAnchor="end" dominantBaseline="middle" fontSize={9} fill="var(--text-muted)" className="tabular">
              {(y * 100).toFixed(0)}%
            </text>
          </g>
        );
      })}
      {Array.from({ length: xTicks + 1 }).map((_, i) => {
        const x = xMin + ((xMax - xMin) * i) / xTicks;
        return (
          <text key={`x-${i}`} x={sx(x)} y={HEIGHT - PAD.bottom + 14} textAnchor="middle" fontSize={9} fill="var(--text-muted)" className="tabular">
            {(x * 100).toFixed(0)}%
          </text>
        );
      })}
      <text x={PAD.left} y={HEIGHT - 4} fontSize={9} fill="var(--text-muted)">Volatility (annualized) →</text>

      <path d={pathD} fill="none" stroke="var(--series-1)" strokeWidth={2} strokeLinecap="round" />
      {sorted.map((p) => (
        <circle
          key={p.risk_aversion}
          cx={sx(p.volatility_annualized)}
          cy={sy(p.expected_return_annualized)}
          r={4}
          fill="var(--series-1)"
          stroke="var(--panel)"
          strokeWidth={2}
        />
      ))}
      {selected && (
        <circle
          cx={sx(selected.volatility_annualized)}
          cy={sy(selected.expected_return_annualized)}
          r={6}
          fill="var(--series-2)"
          stroke="var(--panel)"
          strokeWidth={2}
        />
      )}
    </svg>
  );
}
