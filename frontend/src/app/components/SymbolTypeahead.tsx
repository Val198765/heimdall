"use client";

import { useEffect, useRef, useState } from "react";
import { apiGet } from "@/lib/api";

/** A comma-separated symbol text field (the same free-text convention used everywhere sleeves
 * take a fixed symbol list) with autocomplete against the local symbol cache (`GET /symbols`)
 * and an inline warning when the token being typed matches nothing cached — catches a typo at
 * input time instead of it silently producing an empty/degenerate backtest result. Reuses the
 * same debounced-query pattern `UniversePicker` uses for index names, but per-token since this
 * field holds a list, not a single value. */
export function SymbolTypeahead({
  value,
  onChange,
  placeholder = "Symbols, comma separated",
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
}) {
  const [suggestions, setSuggestions] = useState<string[]>([]);
  const [open, setOpen] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const lastToken = value.split(",").pop()?.trim() ?? "";

  useEffect(() => {
    let cancelled = false;
    const timer = setTimeout(() => {
      if (!lastToken) {
        if (!cancelled) setSuggestions([]);
        return;
      }
      apiGet<{ symbols: string[] }>(`/symbols?q=${encodeURIComponent(lastToken)}&limit=8`)
        .then((r) => {
          if (!cancelled) setSuggestions(r.symbols);
        })
        .catch(() => {
          if (!cancelled) setSuggestions([]);
        });
    }, 150);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [lastToken]);

  const pickSuggestion = (symbol: string) => {
    const parts = value.split(",");
    parts[parts.length - 1] = ` ${symbol}`;
    onChange(
      parts
        .map((p) => p.trim())
        .filter(Boolean)
        .join(", ") + ", "
    );
    setOpen(false);
    inputRef.current?.focus();
  };

  const noMatch = lastToken.length >= 2 && suggestions.length === 0;

  return (
    <div className="relative">
      <input
        ref={inputRef}
        className="input"
        value={value}
        placeholder={placeholder}
        onChange={(e) => {
          onChange(e.target.value);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setTimeout(() => setOpen(false), 150)}
      />
      {open && suggestions.length > 0 && (
        <div
          className="absolute z-10 mt-1 max-h-48 w-full overflow-auto rounded border"
          style={{ background: "var(--panel-raised)", borderColor: "var(--border)" }}
        >
          {suggestions.map((s) => (
            <button
              key={s}
              type="button"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => pickSuggestion(s)}
              className="block w-full px-2 py-1 text-left text-[12px] hover:opacity-80"
              style={{ color: "var(--text-primary)" }}
            >
              {s}
            </button>
          ))}
        </div>
      )}
      {open && noMatch && (
        <p className="mt-1 text-[10.5px]" style={{ color: "var(--status-critical)" }}>
          No cached symbol starts with &quot;{lastToken.toUpperCase()}&quot; — check for a typo, or
          it hasn&apos;t been synced yet (<code className="tabular">scripts/sync_norgate_cache.py</code>).
        </p>
      )}
    </div>
  );
}
