"use client";

import { useEffect, useState } from "react";
import { apiDelete, apiGet } from "@/lib/api";

export type SavedWeightingScript = {
  id: string;
  name: string;
  code: string;
};

/** Library of saved `compute_weights` scripts for Risk & Optimization's Custom Script mode --
 * mirrors StrategyPicker's shape/behavior one level up (portfolio-weighting scripts instead of
 * per-sleeve signal code), so a PM can build up a real "portfolio management script" over many
 * sessions instead of re-pasting it every time. */
export function WeightingScriptPicker({
  onLoad,
  refreshKey,
}: {
  onLoad: (script: SavedWeightingScript) => void;
  refreshKey: number;
}) {
  const [scripts, setScripts] = useState<SavedWeightingScript[] | null>(null);

  const reload = () => {
    apiGet<SavedWeightingScript[]>("/weighting-library").then(setScripts).catch(() => setScripts([]));
  };

  useEffect(() => {
    reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshKey]);

  const remove = async (id: string) => {
    await apiDelete(`/weighting-library/${id}`);
    reload();
  };

  if (scripts === null) {
    return <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>Loading saved scripts…</p>;
  }

  if (scripts.length === 0) {
    return (
      <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>
        No saved weighting scripts yet — save the one above to start building a library.
      </p>
    );
  }

  return (
    <div className="grid gap-1.5">
      {scripts.map((s) => (
        <div
          key={s.id}
          className="flex items-center justify-between gap-2 rounded px-2 py-1.5 text-[12px]"
          style={{ background: "var(--panel-raised)" }}
        >
          <span style={{ color: "var(--text-primary)" }}>{s.name}</span>
          <span className="flex gap-2">
            <button onClick={() => onLoad(s)} className="text-[11px] font-medium" style={{ color: "var(--series-1)" }}>
              Load
            </button>
            <button onClick={() => remove(s.id)} className="text-[11px]" style={{ color: "var(--status-critical)" }}>
              Delete
            </button>
          </span>
        </div>
      ))}
    </div>
  );
}
