"use client";

import { useEffect, useState } from "react";
import { apiGet, apiPut } from "@/lib/api";
import { UniversePicker } from "../components/UniversePicker";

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
  short_borrow_bps: number;
  margin_mode: "institutional" | "reg_t";
  reg_t_initial_margin_long: number;
  reg_t_initial_margin_short: number;
  reg_t_maintenance_margin_long: number;
  reg_t_maintenance_margin_short: number;
  allow_revolver: boolean;
};

type DataCoverage = {
  prices: { symbol_count: number; earliest_first_date: string | null; latest_last_date: string | null; symbols_with_errors: string[] };
  membership: { index: string; symbol_count: number; first_date: string | null; last_date: string | null; synced_at: string | null }[];
  classifications: { synced: boolean; symbol_count: number; synced_at: string | null };
};

type RiskFreeRateStatus = {
  synced: boolean;
  start_date: string | null;
  end_date: string | null;
  latest_rate_pct: number | null;
};

export default function SettingsPage() {
  const [settings, setSettings] = useState<EngineSettings | null>(null);
  const [status, setStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [coverage, setCoverage] = useState<DataCoverage | null>(null);
  const [rfStatus, setRfStatus] = useState<RiskFreeRateStatus | null>(null);

  useEffect(() => {
    apiGet<EngineSettings>("/settings").then(setSettings).catch(() => setStatus("error"));
    apiGet<DataCoverage>("/data-coverage").then(setCoverage).catch(() => {});
    apiGet<RiskFreeRateStatus>("/settings/risk-free-rate-status").then(setRfStatus).catch(() => {});
  }, []);

  if (!settings) {
    return <p style={{ color: "var(--text-muted)" }}>Loading settings…</p>;
  }

  const update = <K extends keyof EngineSettings>(key: K, value: EngineSettings[K]) => {
    setSettings({ ...settings, [key]: value });
  };

  // Reg T margin percentages are meaningful only within a sane range -- guards against a typo
  // (e.g. "10" instead of "50") silently saving as a materially wrong regulatory floor.
  const clampPct = (raw: string): number => {
    const pct = parseFloat(raw);
    if (Number.isNaN(pct)) return 0;
    return Math.min(Math.max(pct, 0), 200) / 100;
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
            <UniversePicker
              value={settings.universe_watchlist}
              onChange={(index) => update("universe_watchlist", index)}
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
          <RiskFreeRateStatusNote rfStatus={rfStatus} />

          <Field label="Margin mode">
            <select
              className="input"
              value={settings.margin_mode}
              onChange={(e) => update("margin_mode", e.target.value as "institutional" | "reg_t")}
            >
              <option value="institutional">Institutional (stock-loan/repo collateral)</option>
              <option value="reg_t">Reg T / FINRA Rule 4210</option>
            </select>
          </Field>

          {settings.margin_mode === "institutional" && (
            <Field label="Collateral haircut (% — 102% is standard securities-lending/repo margin)">
              <input
                type="number"
                step="0.5"
                className="input"
                value={settings.collateral_haircut * 100}
                onChange={(e) => update("collateral_haircut", (parseFloat(e.target.value) || 0) / 100)}
              />
            </Field>
          )}

          {settings.margin_mode === "reg_t" && (
            <>
              <div className="grid grid-cols-2 gap-3">
                <Field label="Initial margin — long (%)">
                  <input
                    type="number"
                    step="1"
                    className="input"
                    value={settings.reg_t_initial_margin_long * 100}
                    onChange={(e) => update("reg_t_initial_margin_long", clampPct(e.target.value))}
                  />
                </Field>
                <Field label="Initial margin — short (%)">
                  <input
                    type="number"
                    step="1"
                    className="input"
                    value={settings.reg_t_initial_margin_short * 100}
                    onChange={(e) => update("reg_t_initial_margin_short", clampPct(e.target.value))}
                  />
                </Field>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <Field label="Maintenance margin — long (%)">
                  <input
                    type="number"
                    step="1"
                    className="input"
                    value={settings.reg_t_maintenance_margin_long * 100}
                    onChange={(e) => update("reg_t_maintenance_margin_long", clampPct(e.target.value))}
                  />
                </Field>
                <Field label="Maintenance margin — short (%)">
                  <input
                    type="number"
                    step="1"
                    className="input"
                    value={settings.reg_t_maintenance_margin_short * 100}
                    onChange={(e) => update("reg_t_maintenance_margin_short", clampPct(e.target.value))}
                  />
                </Field>
              </div>
              <p className="-mt-3 text-[11px]" style={{ color: "var(--text-muted)" }}>
                Defaults are the actual Reg T / FINRA 4210 regulatory floors (values are clamped
                to a 0–200% sanity range). This prices financing using these static percentages
                and, day by day, checks the FINRA 4210 maintenance requirement against actual
                ledger equity — see <code className="tabular">app/engine/margin_ledger.py</code>.
                Not real portfolio margining (TIMS/scenario-based).
              </p>

              <Field label="Allow revolver (external credit line for extra leverage)">
                <div className="flex items-center gap-2 text-sm">
                  <input
                    id="allow-revolver-toggle"
                    type="checkbox"
                    checked={settings.allow_revolver}
                    onChange={(e) => update("allow_revolver", e.target.checked)}
                  />
                  <label htmlFor="allow-revolver-toggle">
                    {settings.allow_revolver ? "Enabled" : "Disabled (default)"}
                  </label>
                </div>
              </Field>
              <p className="-mt-3 text-[11px]" style={{ color: "var(--text-muted)" }}>
                Off by default: a FINRA 4210 maintenance breach with no revolver triggers a real
                forced-liquidation event in the backtest, scaling exposure back down to the
                compliant level. Turning this on lets the fund draw a persistent revolver balance
                instead (interest accrues daily; paid down automatically as free cash allows) —
                this is a fund-level override: turning it off here disables the revolver for
                every sleeve regardless of each sleeve&apos;s own setting in Portfolio Builder.
              </p>
            </>
          )}

          <Field label="Short borrow fee (bps/yr — stock-loan fee on short exposure)">
            <input
              type="number"
              step="1"
              className="input"
              value={settings.short_borrow_bps}
              onChange={(e) => update("short_borrow_bps", parseFloat(e.target.value) || 0)}
            />
          </Field>
          <p className="-mt-3 text-[11px]" style={{ color: "var(--text-muted)" }}>
            Short collateral is funded first from this fund&apos;s own unencumbered long
            exposure (ratio-adjusted per the selected margin mode), then the revolver for any
            shortfall — see <code className="tabular">app/analytics/costs.py</code>.
          </p>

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
          <RiskFreeRateStatusNote rfStatus={rfStatus} />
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

      <div className="panel mt-4 p-5">
        <div className="panel-label mb-3">Data Cache Coverage</div>
        {!coverage && <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>Loading…</p>}
        {coverage && (
          <div className="grid gap-4">
            <div className="grid grid-cols-3 gap-4 sm:grid-cols-4">
              <CoverageTile label="Symbols cached" value={coverage.prices.symbol_count.toLocaleString()} />
              <CoverageTile label="Earliest bar" value={coverage.prices.earliest_first_date ?? "—"} />
              <CoverageTile label="Latest bar" value={coverage.prices.latest_last_date ?? "—"} />
              <CoverageTile
                label="Symbols with errors"
                value={String(coverage.prices.symbols_with_errors.length)}
                tone={coverage.prices.symbols_with_errors.length > 0 ? "bad" : "neutral"}
              />
            </div>

            <div>
              <CoverageTile
                label="GICS classifications synced"
                value={
                  coverage.classifications.synced
                    ? `${coverage.classifications.symbol_count.toLocaleString()} symbols`
                    : "Not synced"
                }
                tone={coverage.classifications.synced ? "good" : "neutral"}
              />
              {!coverage.classifications.synced && (
                <p className="mt-1 text-[11px]" style={{ color: "var(--text-muted)" }}>
                  Sector attribution (Strategy Console) needs this — run{" "}
                  <code className="tabular">scripts/sync_norgate_cache.py --sync-classifications</code>.
                </p>
              )}
            </div>

            {coverage.membership.length > 0 && (
              <div className="max-h-64 overflow-auto text-[12px]">
                <table className="w-full text-left">
                  <thead>
                    <tr className="panel-label">
                      <th className="pb-1.5 pr-4">Index</th>
                      <th className="pb-1.5 pr-4">Constituents (historical)</th>
                      <th className="pb-1.5 pr-4">Coverage</th>
                      <th className="pb-1.5">Last synced</th>
                    </tr>
                  </thead>
                  <tbody>
                    {coverage.membership.map((m) => (
                      <tr key={m.index} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                        <td className="py-1 pr-4" style={{ color: "var(--text-primary)" }}>{m.index}</td>
                        <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>{m.symbol_count}</td>
                        <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>
                          {m.first_date} → {m.last_date}
                        </td>
                        <td className="tabular py-1" style={{ color: "var(--text-muted)" }}>
                          {m.synced_at ? new Date(m.synced_at).toLocaleString() : "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
              Refreshed by <code className="tabular">scripts/sync_norgate_cache.py</code>, which is incremental
              by default — only pulls what&apos;s missing or stale, never deletes cached history Norgate no
              longer serves.
            </p>
          </div>
        )}
      </div>
    </div>
  );
}

function CoverageTile({ label, value, tone = "neutral" }: { label: string; value: string; tone?: "good" | "bad" | "neutral" }) {
  const color =
    tone === "good" ? "var(--status-good)" : tone === "bad" ? "var(--status-critical)" : "var(--text-primary)";
  return (
    <div>
      <div className="panel-label mb-1">{label}</div>
      <div className="tabular text-[15px] font-semibold" style={{ color }}>{value}</div>
    </div>
  );
}

function RiskFreeRateStatusNote({ rfStatus }: { rfStatus: RiskFreeRateStatus | null }) {
  if (!rfStatus) return null;
  if (rfStatus.synced) {
    return (
      <p className="-mt-3 text-[11px]" style={{ color: "var(--status-good)" }}>
        Historical FRED series active ({rfStatus.start_date} → {rfStatus.end_date}, latest{" "}
        {rfStatus.latest_rate_pct}%) — used in place of the flat rate above for Sharpe/Sortino
        and financing costs.
      </p>
    );
  }
  return (
    <p className="-mt-3 text-[11px]" style={{ color: "var(--text-muted)" }}>
      Not synced — the flat rate above is used everywhere. Run{" "}
      <code className="tabular">scripts/sync_risk_free_rates.py</code> to pull the historical
      FRED series instead.
    </p>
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
