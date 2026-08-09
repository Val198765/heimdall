"use client";

import { useEffect, useState } from "react";
import { apiGet, apiPost, apiPut } from "@/lib/api";

type EngineSettings = {
  rebalance_frequency: string;
  max_gross_leverage: number;
  risk_free_rate: number;
  aum: number;
  commission_bps: number;
  slippage_bps: number;
  mer_annual: number;
  financing_spread: number;
  collateral_haircut: number;
  short_borrow_bps: number;
  margin_mode: "institutional" | "reg_t";
  reg_t_initial_margin_long: number;
  reg_t_initial_margin_short: number;
  reg_t_maintenance_margin_long: number;
  reg_t_maintenance_margin_short: number;
  allow_revolver: boolean;
  tax_enabled: boolean;
  tax_short_term_rate: number;
  tax_long_term_rate: number;
  tax_dividend_rate: number;
  tax_wash_sale_enabled: boolean;
  tax_additional_rate: number;
  agent_api_key: string;
  agent_base_url: string;
  agent_model: string;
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

type AutoSyncStatus = {
  last_checked_at: string | null;
  last_sync_started_at: string | null;
  last_sync_finished_at: string | null;
  last_sync_ok: boolean | null;
  last_attempt_date: string | null;
  last_error: string | null;
  latest_cached_trading_day: string | null;
  is_running: boolean;
  sync_progress: {
    status?: string;
    phase?: string;
    done?: number | null;
    total?: number | null;
    current?: string | null;
    updated_at?: string | null;
  } | null;
};

export default function SettingsPage() {
  const [settings, setSettings] = useState<EngineSettings | null>(null);
  const [status, setStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [coverage, setCoverage] = useState<DataCoverage | null>(null);
  const [rfStatus, setRfStatus] = useState<RiskFreeRateStatus | null>(null);
  const [autoSync, setAutoSync] = useState<AutoSyncStatus | null>(null);
  const [syncTrigger, setSyncTrigger] = useState<"idle" | "starting" | "error">("idle");

  useEffect(() => {
    apiGet<EngineSettings>("/settings").then(setSettings).catch(() => setStatus("error"));
    apiGet<DataCoverage>("/data-coverage").then(setCoverage).catch(() => {});
    apiGet<RiskFreeRateStatus>("/settings/risk-free-rate-status").then(setRfStatus).catch(() => {});
  }, []);

  // Poll the auto-sync status -- fast (5s) while a sync is running so the progress bar moves,
  // slow (30s) otherwise. Re-creates the interval only when the running flag flips.
  useEffect(() => {
    const loadAutoSync = () =>
      apiGet<AutoSyncStatus>("/data-status/auto-sync").then(setAutoSync).catch(() => {});
    loadAutoSync();
    const ms = autoSync?.is_running ? 5_000 : 30_000;
    const t = setInterval(loadAutoSync, ms);
    return () => clearInterval(t);
  }, [autoSync?.is_running]);

  const triggerSync = async () => {
    setSyncTrigger("starting");
    try {
      await apiPost<{ ok: boolean }>("/data-status/auto-sync/trigger", {});
      setSyncTrigger("idle");
    } catch {
      // 409 = already running (or a network error) -- re-read so the UI matches reality.
      setSyncTrigger("error");
    }
    apiGet<AutoSyncStatus>("/data-status/auto-sync").then(setAutoSync).catch(() => {});
  };

  const syncBusy = autoSync?.is_running || syncTrigger === "starting";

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
        Requirements every backtest and live run reads from — rebalance timing, leverage
        limits, and the cost/financing model. Universe and benchmark are chosen per run
        (Strategy Console / Portfolio Builder / Risk &amp; Optimization), not here. Any of this
        can be overridden per run without changing these defaults.
      </p>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <div className="panel grid gap-5 p-5">
          <div className="panel-label">Rebalance</div>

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
          <p className="-mt-3 text-[11px]" style={{ color: "var(--text-muted)" }}>
            Default cadence for live rebalancing and any run that doesn&apos;t declare its own
            <code className="tabular"> REBALANCE_FREQUENCY</code> in strategy code. Execution is
            always next close / MOC auction (signal N → execute N+1).
          </p>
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
            <Field label="Risk-free / financing base rate (annual %)">
              <input
                type="number"
                step="0.1"
                className="input"
                value={settings.risk_free_rate * 100}
                onChange={(e) => update("risk_free_rate", (parseFloat(e.target.value) || 0) / 100)}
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
          <p className="-mt-3 text-[11px]" style={{ color: "var(--text-muted)" }}>
            One fallback rate for both Sharpe/Sortino and financing cost — used flat only until
            the historical daily series is synced, below.
          </p>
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
        </div>
      </div>

      <div className="panel mt-4 grid gap-5 p-5">
        <div className="panel-label">Tax Modeling</div>
        <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
          US federal tax-lot estimation (FIFO cost basis, short/long-term rates, wash-sale
          disallowance) — only takes effect on a run with <code className="tabular">whole_shares</code>{" "}
          enabled (the &quot;Whole shares&quot; toggle in Strategy Console / Portfolio Builder /
          Risk &amp; Optimization); a continuous-weight run has no real share lots to track. This
          default applies whenever a run doesn&apos;t specify its own tax settings — see{" "}
          <code className="tabular">app/analytics/taxes.py</code>.
        </p>

        <Field label="Enable tax modeling by default">
          <div className="flex items-center gap-2 text-sm">
            <input
              id="tax-enabled-toggle"
              type="checkbox"
              checked={settings.tax_enabled}
              onChange={(e) => update("tax_enabled", e.target.checked)}
            />
            <label htmlFor="tax-enabled-toggle">
              {settings.tax_enabled ? "Enabled" : "Disabled (default)"}
            </label>
          </div>
        </Field>

        {settings.tax_enabled && (
          <>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Short-term capital gains rate (%)">
                <input
                  type="number"
                  step="1"
                  className="input"
                  value={settings.tax_short_term_rate * 100}
                  onChange={(e) => update("tax_short_term_rate", (parseFloat(e.target.value) || 0) / 100)}
                />
              </Field>
              <Field label="Long-term capital gains rate (%)">
                <input
                  type="number"
                  step="1"
                  className="input"
                  value={settings.tax_long_term_rate * 100}
                  onChange={(e) => update("tax_long_term_rate", (parseFloat(e.target.value) || 0) / 100)}
                />
              </Field>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Dividend income rate (%)">
                <input
                  type="number"
                  step="1"
                  className="input"
                  value={settings.tax_dividend_rate * 100}
                  onChange={(e) => update("tax_dividend_rate", (parseFloat(e.target.value) || 0) / 100)}
                />
              </Field>
              <Field label="Additional rate — state/local/NIIT (%)">
                <input
                  type="number"
                  step="1"
                  className="input"
                  value={settings.tax_additional_rate * 100}
                  onChange={(e) => update("tax_additional_rate", (parseFloat(e.target.value) || 0) / 100)}
                />
              </Field>
            </div>
            <Field label="Wash-sale disallowance (26 U.S.C. §1091)">
              <div className="flex items-center gap-2 text-sm">
                <input
                  id="wash-sale-toggle"
                  type="checkbox"
                  checked={settings.tax_wash_sale_enabled}
                  onChange={(e) => update("tax_wash_sale_enabled", e.target.checked)}
                />
                <label htmlFor="wash-sale-toggle">
                  {settings.tax_wash_sale_enabled ? "Enabled (default)" : "Disabled"}
                </label>
              </div>
            </Field>
          </>
        )}
      </div>

      <div className="panel mt-4 grid gap-5 p-5">
        <div className="panel-label">Assistant (in-app agent)</div>
        <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
          Drives the /assistant chat loop (docs/AUDIT_PLAN.md §6.4). Any OpenAI-compatible
          chat-completions endpoint works — OpenAI, or a local server like
          <code className="tabular"> http://localhost:11434/v1</code> (ollama). The API key is
          stored in the local gitignored settings file. Empty fields fall back to the
          HEIMDALL_AGENT_* environment defaults.
        </p>
        <Field label="API key">
          <input
            type="password"
            className="input"
            placeholder="sk-…"
            value={settings.agent_api_key}
            onChange={(e) => update("agent_api_key", e.target.value)}
          />
        </Field>
        <Field label="Provider base URL">
          <input
            className="input"
            placeholder="https://api.openai.com/v1"
            value={settings.agent_base_url}
            onChange={(e) => update("agent_base_url", e.target.value)}
          />
        </Field>
        <Field label="Model">
          <input
            className="input"
            placeholder="gpt-4o-mini"
            value={settings.agent_model}
            onChange={(e) => update("agent_model", e.target.value)}
          />
        </Field>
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
        <div className="mb-3 flex items-center justify-between gap-3">
          <span className="panel-label">Data Cache Coverage</span>
          <button
            onClick={triggerSync}
            disabled={syncBusy}
            className="rounded border px-2.5 py-1 text-[11px] transition-colors"
            style={{
              borderColor: "var(--border)",
              color: syncBusy ? "var(--text-muted)" : "var(--series-1)",
              cursor: syncBusy ? "default" : "pointer",
            }}
          >
            {syncBusy ? "Syncing…" : "Sync now"}
          </button>
        </div>
        <AutoSyncNote autoSync={autoSync} triggerError={syncTrigger === "error"} />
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

const SYNC_PHASE_LABELS: Record<string, string> = {
  prices: "Prices",
  membership: "Index membership",
  classifications: "GICS classifications",
};

function AutoSyncNote({ autoSync, triggerError }: { autoSync: AutoSyncStatus | null; triggerError?: boolean }) {
  if (!autoSync) return null;

  const fmt = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : "—");

  // Weekday-only, at most once/day -- see app/core/auto_sync.py. `last_attempt_date` being
  // today's date is what tells us "already handled today," independent of whether that attempt
  // found anything new to pull.
  const todayIso = new Date().toISOString().slice(0, 10);
  const attemptedToday = autoSync.last_attempt_date === todayIso;

  // Live progress bar while a sync is executing (is_running from the backend, driven by the
  // in-memory start/finish timestamps -- never by a stale progress file).
  if (autoSync.is_running) {
    const p = autoSync.sync_progress;
    const total = p?.total ?? 0;
    const done = p?.done ?? 0;
    const pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : null;
    const phase = p?.phase ? (SYNC_PHASE_LABELS[p.phase] ?? p.phase) : null;
    return (
      <div className="mb-3" style={{ color: "var(--text-secondary)" }}>
        <p className="text-[11px]">
          Sync running since {fmt(autoSync.last_sync_started_at)}
          {phase ? <> — {phase}</> : null}
          {p?.current ? <> · {p.current}</> : null}
        </p>
        {pct !== null && (
          <div className="mt-1.5 flex items-center gap-2">
            <div
              className="h-1.5 flex-1 overflow-hidden rounded-full"
              style={{ background: "var(--panel-raised)" }}
            >
              <div
                className="h-full rounded-full transition-all"
                style={{ width: `${pct}%`, background: "var(--series-1)" }}
              />
            </div>
            <span className="tabular shrink-0 text-[11px]" style={{ color: "var(--text-muted)" }}>
              {pct}% · {done.toLocaleString()} / {total.toLocaleString()}
            </span>
          </div>
        )}
        <p className="mt-1 text-[11px]" style={{ color: "var(--text-muted)" }}>
          Progress refreshes every few seconds. The first catch-up run is the slow one
          (incremental ~16k symbols through NDU); later daily runs are fast.
        </p>
      </div>
    );
  }

  let line: React.ReactNode;
  if (attemptedToday && autoSync.last_sync_ok === false) {
    line = (
      <>
        Auto-sync ran today but failed — check the backend log.{" "}
        {autoSync.last_error && <code className="tabular">{autoSync.last_error.slice(0, 200)}</code>}
      </>
    );
  } else if (attemptedToday) {
    line = <>Auto-sync ran today ({fmt(autoSync.last_sync_finished_at)}) — cache is current through {autoSync.latest_cached_trading_day ?? "—"}.</>;
  } else {
    line = (
      <>
        Auto-sync checks every minute (weekdays only, at most one sync/day) — cache is current
        through {autoSync.latest_cached_trading_day ?? "—"}, last checked {fmt(autoSync.last_checked_at)}.
      </>
    );
  }

  const tone =
    attemptedToday && autoSync.last_sync_ok === false
      ? "var(--status-critical)"
      : triggerError
        ? "var(--status-critical)"
        : "var(--text-muted)";
  return (
    <p className="mb-3 text-[11px]" style={{ color: tone }}>
      {line}
      {triggerError && !(attemptedToday && autoSync.last_sync_ok === false) && (
        <> A sync was already running, so no new one was started.</>
      )}
    </p>
  );
}

function RiskFreeRateStatusNote({ rfStatus }: { rfStatus: RiskFreeRateStatus | null }) {
  if (!rfStatus) return null;
  if (rfStatus.synced) {
    return (
      <p className="-mt-3 text-[11px]" style={{ color: "var(--status-good)" }}>
        Historical Norgate %3MTCM series active ({rfStatus.start_date} → {rfStatus.end_date},
        latest {rfStatus.latest_rate_pct}%) — used in place of the flat rate above for
        Sharpe/Sortino and financing costs.
      </p>
    );
  }
  return (
    <p className="-mt-3 text-[11px]" style={{ color: "var(--text-muted)" }}>
      Not synced — the flat rate above is used everywhere. Run{" "}
      <code className="tabular">scripts/sync_risk_free_rates.py</code> to pull the historical
      Norgate %3MTCM series instead.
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
