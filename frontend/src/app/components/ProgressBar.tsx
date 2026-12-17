"use client";

import type { JobProgress } from "@/lib/accounting";

export function ProgressBar({ progress }: { progress: JobProgress | null }) {
  if (!progress) return null;
  const pct = progress.total > 0 ? Math.min(100, (progress.completed / progress.total) * 100) : 0;
  return (
    <div className="rounded border p-2.5" style={{ borderColor: "var(--border)" }}>
      <div className="mb-1.5 flex items-center justify-between text-[11px]">
        <span style={{ color: "var(--text-secondary)" }}>{progress.phase || "Working…"}</span>
        <span className="tabular" style={{ color: "var(--text-muted)" }}>
          {progress.completed}/{progress.total} ({pct.toFixed(0)}%)
        </span>
      </div>
      <div className="h-1.5 w-full overflow-hidden rounded" style={{ background: "var(--panel-raised)" }}>
        <div
          className="h-full transition-all"
          style={{ width: `${Math.max(pct, 2)}%`, background: "var(--series-1)" }}
        />
      </div>
    </div>
  );
}
