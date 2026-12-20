"use client";

export const BENCHMARK_OPTIONS: { value: string; label: string }[] = [
  { value: "SPY", label: "SPY — S&P 500 ETF" },
  { value: "QQQ", label: "QQQ — Nasdaq 100 ETF" },
  { value: "DIA", label: "DIA — Dow Jones Industrial Average ETF" },
  { value: "IWM", label: "IWM — Russell 2000 ETF" },
  { value: "$SPTSX60TR.ca", label: "$SPTSX60TR.ca — S&P/TSX 60 total return index" },
  { value: "$SPTSX60.ca", label: "$SPTSX60.ca — S&P/TSX 60 price index" },
];

/** Standard benchmark selector with a fallback option for any legacy/custom saved symbol. */
export function BenchmarkPicker({
  value,
  onChange,
  disabled = false,
}: {
  value: string;
  onChange: (symbol: string) => void;
  disabled?: boolean;
}) {
  const hasCurrent = BENCHMARK_OPTIONS.some((o) => o.value === value);
  return (
    <select
      className="input"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      disabled={disabled}
    >
      {!value && <option value="">Select a benchmark…</option>}
      {BENCHMARK_OPTIONS.map((o) => (
        <option key={o.value} value={o.value}>{o.label}</option>
      ))}
      {value && !hasCurrent && (
        <option value={value}>{value} (current / custom)</option>
      )}
    </select>
  );
}
