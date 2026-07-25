"use client";

import { useEffect, useState } from "react";
import { apiGet, apiPut } from "@/lib/api";

type EngineSettings = {
  data_source: string;
  benchmark_symbol: string;
  universe_watchlist: string;
  rebalance_frequency: string;
  execution_timing: string;
  max_gross_leverage: number;
  risk_free_rate: number;
  mode: string;
};

const FIELD_LABELS: Record<keyof EngineSettings, string> = {
  data_source: "Data source",
  benchmark_symbol: "Benchmark symbol (beta layer)",
  universe_watchlist: "Universe watchlist",
  rebalance_frequency: "Rebalance frequency",
  execution_timing: "Execution timing",
  max_gross_leverage: "Max gross leverage",
  risk_free_rate: "Risk-free rate",
  mode: "Mode",
};

export default function SettingsPage() {
  const [settings, setSettings] = useState<EngineSettings | null>(null);
  const [status, setStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");

  useEffect(() => {
    apiGet<EngineSettings>("/settings").then(setSettings).catch(() => setStatus("error"));
  }, []);

  if (!settings) {
    return <p className="text-zinc-500">Loading settings…</p>;
  }

  const update = <K extends keyof EngineSettings>(key: K, value: EngineSettings[K]) => {
    setSettings({ ...settings, [key]: value });
  };

  const save = async () => {
    setStatus("saving");
    try {
      await apiPut<EngineSettings>("/settings", settings);
      setStatus("saved");
    } catch {
      setStatus("error");
    }
  };

  return (
    <div>
      <h1 className="text-2xl font-semibold tracking-tight">Engine Settings</h1>
      <p className="mt-2 text-sm text-zinc-400">
        Requirements every backtest and live run reads from — universe, benchmark,
        rebalance timing, and leverage limits.
      </p>

      <div className="mt-8 grid max-w-2xl gap-6 rounded-lg border border-zinc-800 bg-zinc-900/50 p-6">
        <Field label={FIELD_LABELS.benchmark_symbol}>
          <input
            className="input"
            value={settings.benchmark_symbol}
            onChange={(e) => update("benchmark_symbol", e.target.value)}
          />
        </Field>

        <Field label={FIELD_LABELS.universe_watchlist}>
          <input
            className="input"
            value={settings.universe_watchlist}
            onChange={(e) => update("universe_watchlist", e.target.value)}
          />
        </Field>

        <Field label={FIELD_LABELS.rebalance_frequency}>
          <select
            className="input"
            value={settings.rebalance_frequency}
            onChange={(e) => update("rebalance_frequency", e.target.value)}
          >
            <option value="daily">Daily</option>
            <option value="weekly">Weekly</option>
            <option value="monthly">Monthly</option>
          </select>
        </Field>

        <Field label={FIELD_LABELS.execution_timing}>
          <select
            className="input"
            value={settings.execution_timing}
            onChange={(e) => update("execution_timing", e.target.value)}
          >
            <option value="next_close">
              Next close / MOC auction (signal N → execute N+1)
            </option>
          </select>
        </Field>

        <Field label={FIELD_LABELS.max_gross_leverage}>
          <input
            type="number"
            step="0.1"
            className="input"
            value={settings.max_gross_leverage}
            onChange={(e) => update("max_gross_leverage", parseFloat(e.target.value))}
          />
        </Field>

        <Field label={FIELD_LABELS.risk_free_rate}>
          <input
            type="number"
            step="0.001"
            className="input"
            value={settings.risk_free_rate}
            onChange={(e) => update("risk_free_rate", parseFloat(e.target.value))}
          />
        </Field>

        <Field label={FIELD_LABELS.mode}>
          <select
            className="input"
            value={settings.mode}
            onChange={(e) => update("mode", e.target.value)}
          >
            <option value="backtest">Backtest</option>
            <option value="paper">Paper</option>
            <option value="live">Live</option>
          </select>
        </Field>

        <div className="flex items-center gap-3">
          <button
            onClick={save}
            className="rounded-md bg-zinc-100 px-4 py-2 text-sm font-medium text-zinc-900 hover:bg-white"
          >
            Save settings
          </button>
          {status === "saving" && <span className="text-sm text-zinc-500">Saving…</span>}
          {status === "saved" && <span className="text-sm text-emerald-400">Saved</span>}
          {status === "error" && <span className="text-sm text-red-400">Failed to save</span>}
        </div>
      </div>
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1.5 block text-xs uppercase tracking-widest text-zinc-500">
        {label}
      </span>
      {children}
    </label>
  );
}
