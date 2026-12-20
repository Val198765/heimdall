"use client";

import { useEffect, useState } from "react";
import { apiGet } from "@/lib/api";

export type UniverseOption = { index: string; available: boolean };

export function UniversePicker({
  value,
  onChange,
  disabled = false,
}: {
  value: string;
  onChange: (index: string) => void;
  disabled?: boolean;
}) {
  const [options, setOptions] = useState<UniverseOption[] | null>(null);

  useEffect(() => {
    apiGet<{ universes: UniverseOption[] }>("/universes")
      .then((r) => setOptions(r.universes))
      .catch(() => setOptions([]));
  }, []);

  return (
    <select
      className="input"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      disabled={disabled || !options}
    >
      {!value && <option value="">Select an index…</option>}
      {options?.map((o) => (
        <option key={o.index} value={o.index}>{o.index}</option>
      ))}
      {value && options && !options.some((o) => o.index === value) && (
        <option value={value}>{value}</option>
      )}
    </select>
  );
}
