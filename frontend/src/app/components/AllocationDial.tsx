"use client";

/** Per-sleeve capital allocation: a directly-editable number input (type the exact weight,
 * e.g. 37%, instead of only dragging to an approximate stop) alongside a range slider for
 * quick coarse adjustment. Neither is exclusive — typing updates the slider position and vice
 * versa, both driving the same `value`. */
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
        <div className="flex items-center gap-1">
          <input
            type="number"
            className="input w-16 px-1 py-0.5 text-right tabular text-[13px] font-semibold"
            style={{ color }}
            value={Math.round(value * 1000) / 10}
            min={min * 100}
            max={max * 100}
            step={step * 100}
            onChange={(e) => onChange((parseFloat(e.target.value) || 0) / 100)}
          />
          <span className="text-[11px]" style={{ color }}>%</span>
        </div>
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
