"use client";

import { useEffect, useState } from "react";
import { apiGet } from "@/lib/api";

export type UniverseOption = { index: string; cached: boolean };

export function UniversePicker({
  value,
  onChange,
}: {
  value: string;
  onChange: (index: string) => void;
}) {
  const [options, setOptions] = useState<UniverseOption[] | null>(null);

  useEffect(() => {
    apiGet<{ universes: UniverseOption[] }>("/universes")
      .then((r) => setOptions(r.universes))
      .catch(() => setOptions([]));
  }, []);

  return (
    <div>
      <select
        className="input"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        disabled={!options}
      >
        {!value && <option value="">Select a universe…</option>}
        {options?.map((o) => (
          <option key={o.index} value={o.index}>
            {o.index}
            {o.cached ? "" : " (not synced — live fallback)"}
          </option>
        ))}
        {value && options && !options.some((o) => o.index === value) && (
          <option value={value}>{value}</option>
        )}
      </select>
      {options && options.find((o) => o.index === value)?.cached === false && (
        <p className="mt-1 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
          Not in the local cache yet — this backtest will fall back to live Norgate per-symbol
          lookups, which is slower. Run <code className="tabular">scripts/sync_norgate_cache.py</code>{" "}
          for this index to speed it up.
        </p>
      )}
    </div>
  );
}
