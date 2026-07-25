"use client";

import { useEffect, useState } from "react";
import { apiGet } from "@/lib/api";

export type SavedStrategy = {
  id: string;
  name: string;
  code: string;
  symbols: string[] | null;
  universe_index: string | null;
};

export function StrategyPicker({
  selectedIds,
  onToggle,
}: {
  selectedIds: string[];
  onToggle: (strategy: SavedStrategy) => void;
}) {
  const [strategies, setStrategies] = useState<SavedStrategy[] | null>(null);

  useEffect(() => {
    apiGet<SavedStrategy[]>("/strategy-library").then(setStrategies).catch(() => setStrategies([]));
  }, []);

  if (strategies === null) {
    return <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>Loading strategy library…</p>;
  }

  if (strategies.length === 0) {
    return (
      <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>
        No saved strategies yet — save one from the Strategy Console first.
      </p>
    );
  }

  return (
    <div className="grid gap-1.5">
      {strategies.map((s) => {
        const checked = selectedIds.includes(s.id);
        return (
          <label
            key={s.id}
            className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-[12px]"
            style={{ background: checked ? "var(--panel-raised)" : "transparent" }}
          >
            <input type="checkbox" checked={checked} onChange={() => onToggle(s)} />
            <span style={{ color: "var(--text-primary)" }}>{s.name}</span>
            <span className="tabular text-[11px]" style={{ color: "var(--text-muted)" }}>
              {s.universe_index ? `[${s.universe_index}]` : `[${(s.symbols ?? []).join(",")}]`}
            </span>
          </label>
        );
      })}
    </div>
  );
}
