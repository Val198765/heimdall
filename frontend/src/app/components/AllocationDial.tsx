"use client";

/** A plain, easy-to-drag range slider for per-sleeve capital allocation. Replaced a hand-rolled
 * radial drag control that mapped vertical mouse movement to value — fiddly to grab and move
 * precisely. A native `<input type="range">` gets click-to-position, drag, and keyboard-arrow
 * support for free. */
export function AllocationDial({
  label,
  value,
  min = 0,
  max = 1,
  step = 0.05,
  color,
  onChange,
}: {
  label: string;
  value: number;
  min?: number;
  max?: number;
  step?: number;
  color: string;
  onChange: (value: number) => void;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center justify-between gap-2">
        <span className="panel-label truncate">{label}</span>
        <span className="tabular text-[13px] font-semibold whitespace-nowrap" style={{ color }}>
          {(value * 100).toFixed(0)}%
        </span>
      </div>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(e) => onChange(Math.round(parseFloat(e.target.value) * 1000) / 1000)}
        className="w-full cursor-pointer"
        style={{ accentColor: color }}
      />
    </div>
  );
}
