"use client";

import { useEffect, useRef, useState } from "react";
import { apiGet } from "@/lib/api";

/** Comma-separated symbol input with live Norgate catalog typeahead. */
export function SymbolTypeahead({
  value,
  onChange,
  placeholder = "Symbols, comma separated (e.g. RY.ca, BMO.ca)",
  disabled = false,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  disabled?: boolean;
}) {
  const [suggestions, setSuggestions] = useState<string[]>([]);
  const [open, setOpen] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const lastToken = value.split(",").pop()?.trim() ?? "";

  useEffect(() => {
    if (disabled) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      if (!lastToken) {
        if (!cancelled) setSuggestions([]);
        return;
      }
      apiGet<{ symbols: string[] }>(`/symbols?q=${encodeURIComponent(lastToken)}&limit=8`)
        .then((r) => { if (!cancelled) setSuggestions(r.symbols); })
        .catch(() => { if (!cancelled) setSuggestions([]); });
    }, 150);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [lastToken, disabled]);

  const pickSuggestion = (symbol: string) => {
    if (disabled) return;
    const parts = value.split(",");
    parts[parts.length - 1] = ` ${symbol}`;
    onChange(parts.map((p) => p.trim()).filter(Boolean).join(", ") + ", ");
    setOpen(false);
    inputRef.current?.focus();
  };

  return (
    <div className="relative">
      <input
        ref={inputRef}
        className="input"
        value={value}
        placeholder={placeholder}
        disabled={disabled}
        title={disabled ? "Locked: project is frozen — strategy fields cannot be edited" : undefined}
        onChange={(e) => { if (disabled) return; onChange(e.target.value); setOpen(true); }}
        onFocus={() => { if (!disabled) setOpen(true); }}
        onBlur={() => setTimeout(() => setOpen(false), 150)}
      />
      {!disabled && open && suggestions.length > 0 && (
        <div className="absolute z-10 mt-1 max-h-48 w-full overflow-auto rounded border" style={{ background: "var(--panel-raised)", borderColor: "var(--border)" }}>
          {suggestions.map((s) => (
            <button
              key={s}
              type="button"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => pickSuggestion(s)}
              className="block w-full px-2 py-1 text-left text-[12px] hover:opacity-80"
            >
              {s}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
