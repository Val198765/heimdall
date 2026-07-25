"use client";

import { useEffect, useRef, useState } from "react";

const START_ANGLE = -135;
const SWEEP = 270;

function valueToAngle(value: number, min: number, max: number): number {
  const t = Math.min(1, Math.max(0, (value - min) / (max - min)));
  return START_ANGLE + t * SWEEP;
}

function polarToXY(cx: number, cy: number, r: number, angleDeg: number): [number, number] {
  const rad = (angleDeg * Math.PI) / 180;
  return [cx + r * Math.cos(rad), cy + r * Math.sin(rad)];
}

function arcPath(cx: number, cy: number, r: number, startDeg: number, endDeg: number): string {
  const [sx, sy] = polarToXY(cx, cy, r, startDeg);
  const [ex, ey] = polarToXY(cx, cy, r, endDeg);
  const largeArc = endDeg - startDeg > 180 ? 1 : 0;
  return `M ${sx} ${sy} A ${r} ${r} 0 ${largeArc} 1 ${ex} ${ey}`;
}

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
  const [dragging, setDragging] = useState(false);
  const valueRef = useRef(value);
  useEffect(() => {
    valueRef.current = value;
  }, [value]);

  const handlePointerDown = (e: React.PointerEvent) => {
    setDragging(true);
    let lastY = e.clientY;

    const onMove = (ev: PointerEvent) => {
      const deltaY = lastY - ev.clientY;
      lastY = ev.clientY;
      const range = max - min;
      const delta = (deltaY / 150) * range;
      const next = Math.min(max, Math.max(min, valueRef.current + delta));
      const snapped = Math.round(next / step) * step;
      onChange(Math.round(snapped * 1000) / 1000);
    };

    const onUp = () => {
      setDragging(false);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };

    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  const angle = valueToAngle(value, min, max);
  const cx = 32;
  const cy = 32;
  const r = 24;

  return (
    <div className="flex flex-col items-center gap-1.5 select-none">
      <svg
        width={64}
        height={64}
        onPointerDown={handlePointerDown}
        style={{ cursor: dragging ? "grabbing" : "grab", touchAction: "none" }}
      >
        <path
          d={arcPath(cx, cy, r, START_ANGLE, START_ANGLE + SWEEP)}
          fill="none"
          stroke="var(--gridline)"
          strokeWidth={4}
          strokeLinecap="round"
        />
        <path
          d={arcPath(cx, cy, r, START_ANGLE, angle)}
          fill="none"
          stroke={color}
          strokeWidth={4}
          strokeLinecap="round"
        />
        <line
          x1={cx}
          y1={cy}
          x2={polarToXY(cx, cy, r - 6, angle)[0]}
          y2={polarToXY(cx, cy, r - 6, angle)[1]}
          stroke="var(--text-primary)"
          strokeWidth={2}
          strokeLinecap="round"
        />
        <circle cx={cx} cy={cy} r={3} fill="var(--text-primary)" />
      </svg>
      <div className="tabular text-[13px] font-semibold" style={{ color }}>
        {(value * 100).toFixed(0)}%
      </div>
      <div className="panel-label text-center leading-tight">{label}</div>
    </div>
  );
}
