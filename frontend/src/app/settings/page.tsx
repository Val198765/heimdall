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
  aum: number;
  commission_bps: number;
  slippage_bps: number;
  mer_annual: number;
  financing_base_rate: number;
  financing_spread: number;
  collateral_haircut: number;
};

export default function SettingsPage() {
  const [settings, setSettings] = useState<EngineSettings | null>(null);
  const [status, setStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");

  useEffect(() => {
    apiGet<EngineSettings>("/settings").then(setSettings).catch(() => setStatus("error"));
  }, []);

  if (!settings) {
    return <p style={{ color: "var(--text-muted)" }}>Loading settings…</p>;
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
      <h1 className="text-sm font-semibold tracking-tight">Engine Settings</h1>
      <p className="mt-1 text-[12px]" style={{ color: "var(--text-muted)" }}>
        Requirements every backtest and live run reads from — universe, benchmark,
        rebalance timing, leverage limits, and the cost/financing model. Any of this can be
        overridden per run without changing these defaults.
      </p>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <div className="panel grid gap-5 p-5">
          <div className="panel-label">Universe &amp; Benchmark</div>

          <Field label="Benchmark symbol (beta layer)">
            <input
              className="input"
              value={settings.benchmark_symbol}
              onChange={(e) => update("benchmark_symbol", e.target.value)}
            />
          </Field>

          <Field label="Universe watchlist">
            <input
              className="input"
              value={settings.universe_watchlist}
              onChange={(e) => update("universe_watchlist", e.target.value)}
            />
          </Field>
          <p className="-mt-3 text-[11px]" style={{ color: "var(--text-muted)" }}>
            Large universes (e.g. S&amp;P 500) are slow against live Norgate — sync{" "}
            <code className="tabular">scripts/sync_norgate_cache.py</code> first.
          </p>

          <Field label="Rebalance frequency">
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

          <Field label="Execution timing">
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

          <Field label="Mode">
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
        </div>

        <div className="panel grid gap-5 p-5">
          <div className="panel-label">Cost &amp; Financing Model</div>

          <Field label="AUM ($)">
            <input
              type="number"
              step="100000"
              className="input"
              value={settings.aum}
              onChange={(e) => update("aum", parseFloat(e.target.value) || 0)}
            />
          </Field>

          <div className="grid grid-cols-2 gap-3">
            <Field label="Commission (bps of turnover)">
              <input
                type="number"
                step="0.5"
                className="input"
                value={settings.commission_bps}
                onChange={(e) => update("commission_bps", parseFloat(e.target.value) || 0)}
              />
            </Field>
            <Field label="Slippage (bps of turnover)">
              <input
                type="number"
                step="0.5"
                className="input"
                value={settings.slippage_bps}
                onChange={(e) => update("slippage_bps", parseFloat(e.target.value) || 0)}
              />
            </Field>
          </div>

          <Field label="MER — management fee (annual %)">
            <input
              type="number"
              step="0.1"
              className="input"
              value={settings.mer_annual * 100}
              onChange={(e) => update("mer_annual", (parseFloat(e.target.value) || 0) / 100)}
            />
          </Field>

          <div className="grid grid-cols-2 gap-3">
            <Field label="Financing base rate (%, SOFR proxy)">
              <input
                type="number"
                step="0.1"
                className="input"
                value={settings.financing_base_rate * 100}
                onChange={(e) => update("financing_base_rate", (parseFloat(e.target.value) || 0) / 100)}
              />
            </Field>
            <Field label="Financing spread (%)">
              <input
                type="number"
                step="0.1"
                className="input"
                value={settings.financing_spread * 100}
                onChange={(e) => update("financing_spread", (parseFloat(e.target.value) || 0) / 100)}
              />
            </Field>
          </div>

          <Field label="Collateral haircut (% — 102% is standard securities-lending/repo margin)">
            <input
              type="number"
              step="0.5"
              className="input"
              value={settings.collateral_haircut * 100}
              onChange={(e) => update("collateral_haircut", (parseFloat(e.target.value) || 0) / 100)}
            />
          </Field>

          <Field label="Max gross leverage">
            <input
              type="number"
              step="0.1"
              className="input"
              value={settings.max_gross_leverage}
              onChange={(e) => update("max_gross_leverage", parseFloat(e.target.value) || 0)}
            />
          </Field>

          <Field label="Risk-free rate (annual %)">
            <input
              type="number"
              step="0.1"
              className="input"
              value={settings.risk_free_rate * 100}
              onChange={(e) => update("risk_free_rate", (parseFloat(e.target.value) || 0) / 100)}
            />
          </Field>
        </div>
      </div>

      <div className="mt-4 flex items-center gap-3">
        <button onClick={save} className="btn-primary">
          Save settings
        </button>
        {status === "saving" && <span className="text-[12px]" style={{ color: "var(--text-muted)" }}>Saving…</span>}
        {status === "saved" && <span className="text-[12px]" style={{ color: "var(--status-good)" }}>Saved</span>}
        {status === "error" && <span className="text-[12px]" style={{ color: "var(--status-critical)" }}>Failed to save</span>}
      </div>
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="panel-label mb-1.5 block">{label}</span>
      {children}
    </label>
  );
}
