"use client";

import { useEffect, useState } from "react";
import { apiGet, apiPost, apiPut } from "@/lib/api";

type EngineSettings = {
  rebalance_frequency: string;
  base_currency: string;
  min_cash_pct: number;
  max_gross_leverage: number;
  aum: number;
  risk_free_rate: number;
  slippage_bps: number;
  commission_bps: number;
  mer_annual: number;
  financing_spread: number;
  max_participation_rate: number;
  adv_window: number;
  auction_spread_bps: number;
  impact_bps: number;
  commission_per_share: number;
  min_commission: number;
  futures_commission_per_contract: number;
  min_price: number;
  min_adv_dollars: number;
  carry_residual: boolean;
  max_residual_calendar_days: number;
  cash_parking_spread: number;
  fx_spread_bps: number;
  allow_margin: boolean;
  allow_revolver: boolean;
  auto_repay_margin: boolean;
  default_policy_rate: number;
  policy_rate_symbols: Record<string, string>;
  fx_symbols: Record<string, string>;
  delisting_grace_sessions: number;
  delisting_haircut_bps: number;
  short_collateral_ratio: number;
  short_borrow_bps: number;
  cash_sweep_enabled: boolean;
  futures_contract_offset: number;
  futures_roll_days_before_expiry: number;
  norgate_max_workers: number;
  [key: string]: unknown;
};

type NduStatus = {
  ndu_connected: boolean;
  launch_mode: string;
  auto_start_enabled: boolean;
  supervisor_configured: boolean;
};

function booleanish(value: unknown): boolean {
  return value === true || value === "true" || value === 1;
}

function parseSymbolMap(text: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const part of text.split(/[,\n]/)) {
    const trimmed = part.trim();
    if (!trimmed) continue;
    const idx = trimmed.indexOf(":");
    if (idx <= 0) continue;
    out[trimmed.slice(0, idx).trim().toUpperCase()] = trimmed.slice(idx + 1).trim();
  }
  return out;
}

function formatSymbolMap(map: Record<string, string>): string {
  return Object.entries(map)
    .map(([k, v]) => `${k}:${v}`)
    .join(", ");
}

function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: React.ReactNode;
}) {
  return (
    <label className="block">
      <span className="panel-label mb-1 block">{label}</span>
      {children}
      {hint && (
        <span className="mt-1 block text-[10.5px]" style={{ color: "var(--text-muted)" }}>
          {hint}
        </span>
      )}
    </label>
  );
}

export default function SettingsPage() {
  const [settings, setSettings] = useState<EngineSettings | null>(null);
  const [status, setStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [ndu, setNdu] = useState<NduStatus | null>(null);
  const [nduStarting, setNduStarting] = useState(false);
  const [policyRateText, setPolicyRateText] = useState("");
  const [fxSymbolsText, setFxSymbolsText] = useState("");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [nduMessage, setNduMessage] = useState<string | null>(null);

  const refreshNdu = () => {
    apiGet<NduStatus>("/data-status/ndu").then(setNdu).catch(() => setNdu(null));
  };

  useEffect(() => {
    apiGet<EngineSettings>("/settings")
      .then((s) => {
        setSettings(s);
        setPolicyRateText(formatSymbolMap(s.policy_rate_symbols ?? {}));
        setFxSymbolsText(formatSymbolMap(s.fx_symbols ?? {}));
        setLoadError(null);
      })
      .catch((e) => {
        setLoadError(String(e));
        setStatus("error");
      });
    apiGet<NduStatus>("/data-status/ndu").then(setNdu).catch(() => setNdu(null));
  }, [reloadKey]);

  if (!settings) {
    if (loadError) {
      return (
        <div className="panel p-4 text-[12px]" style={{ color: "var(--status-critical)" }}>
          <div>Could not load settings from the backend: {loadError}</div>
          <button className="btn-primary mt-3" onClick={() => setReloadKey((k) => k + 1)}>
            Retry
          </button>
        </div>
      );
    }
    return <p style={{ color: "var(--text-muted)" }}>Loading settings…</p>;
  }

  const update = <K extends keyof EngineSettings>(key: K, value: EngineSettings[K]) => {
    setSettings({ ...settings, [key]: value });
    setStatus("idle");
  };
  const num = (key: keyof EngineSettings, value: string) =>
    update(key, (Number.isFinite(Number(value)) ? Number(value) : 0) as never);

  const save = async () => {
    setStatus("saving");
    try {
      const payload: EngineSettings = {
        ...settings,
        policy_rate_symbols: parseSymbolMap(policyRateText),
        fx_symbols: parseSymbolMap(fxSymbolsText),
      };
      const saved = await apiPut<EngineSettings>("/settings", payload);
      setSettings(saved);
      setStatus("saved");
    } catch {
      setStatus("error");
    }
  };

  const startNdu = async () => {
    setNduStarting(true);
    setNduMessage(null);
    try {
      const res = await apiPost<{ ok: boolean; message: string }>("/data-status/ndu/start", {});
      setNduMessage(res.ok ? null : res.message);
      refreshNdu();
    } catch (e) {
      setNduMessage(`Backend error: ${String(e)}`);
    } finally {
      setNduStarting(false);
    }
  };

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-sm font-semibold tracking-tight">Settings</h1>
          <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
            One place for all engine defaults. Backtests always use whole shares, dividends and
            splits; individual pages only ask for strategy code, universe and dates.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-[11px]" style={{ color: "var(--text-muted)" }}>
            {status === "saved" ? "Saved" : status === "error" ? "Save failed" : ""}
          </span>
          <button className="btn-primary" onClick={() => void save()} disabled={status === "saving"}>
            {status === "saving" ? "Saving…" : "Save settings"}
          </button>
        </div>
      </div>

      {/* Norgate / data */}
      <section className="panel p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="panel-label">Data Source — Norgate Data Updater (live, no local market-data store)</div>
            <div className="mt-1 flex items-center gap-2 text-[12px]">
              <span
                className="h-2 w-2 rounded-full"
                style={{ background: ndu?.ndu_connected ? "var(--status-good)" : "var(--status-critical)" }}
              />
              {ndu?.ndu_connected ? "Connected to NDU" : "NDU not reachable"}
              {ndu && (
                <span style={{ color: "var(--text-muted)" }}>
                  · launch mode: {ndu.launch_mode}
                  {ndu.supervisor_configured ? " (host supervisor configured)" : ""}
                </span>
              )}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {nduMessage && (
              <span className="text-[11px]" style={{ color: "var(--status-critical)" }}>{nduMessage}</span>
            )}
            <button className="rounded px-2 py-1 text-[11px]" style={{ background: "var(--panel-raised)" }} onClick={refreshNdu}>
              Refresh
            </button>
            {ndu && !ndu.ndu_connected && (
              <button className="btn-primary" onClick={() => void startNdu()} disabled={nduStarting}>
                {nduStarting ? "Starting NDU…" : "Start NDU"}
              </button>
            )}
          </div>
        </div>
        <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-3">
          <Field label="Norgate parallel fetch workers" hint="Higher = faster large index loads (local NDU HTTP API)">
            <input
              className="input"
              type="number"
              min="1"
              max="32"
              value={settings.norgate_max_workers ?? 8}
              onChange={(e) => num("norgate_max_workers", e.target.value)}
            />
          </Field>
        </div>
        <p className="mt-2 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
          Market data is requested from Norgate per run into memory and discarded. Only strategy
          code, settings, notebooks and our own accounting ledger are stored locally.
        </p>
      </section>

      {/* Portfolio defaults */}
      <section className="panel p-3">
        <div className="panel-label mb-2">Portfolio Defaults</div>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-5">
          <Field label="Base currency" hint="3-letter code (e.g. CAD, USD)">
            <input
              className="input"
              maxLength={3}
              value={settings.base_currency}
              onChange={(e) => update("base_currency", e.target.value.toUpperCase())}
            />
          </Field>
          <Field label="Initial capital (AUM)">
            <input className="input" type="number" value={settings.aum} onChange={(e) => num("aum", e.target.value)} />
          </Field>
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
          <Field label="Min cash on hand (%)">
            <input
              className="input"
              type="number"
              step="0.5"
              value={settings.min_cash_pct * 100}
              onChange={(e) => num("min_cash_pct", String(Number(e.target.value) / 100))}
            />
          </Field>
          <Field label="Max gross leverage (x)">
            <input
              className="input"
              type="number"
              step="0.1"
              value={settings.max_gross_leverage}
              onChange={(e) => num("max_gross_leverage", e.target.value)}
            />
          </Field>
        </div>
        {settings.max_gross_leverage > 1 && (!settings.allow_margin || !booleanish(settings.allow_revolver)) && (
          <p className="mt-3 text-[11px]" style={{ color: "var(--status-warning)" }}>
            Warning: max gross leverage is above 1.0x but{" "}
            {!settings.allow_margin && !booleanish(settings.allow_revolver)
              ? "both margin borrowing and the revolver facility are disabled"
              : !settings.allow_margin
                ? "margin borrowing is disabled"
                : "the revolver facility is disabled"}
            . The accounting engine requires both permissions to fund and draw the excess
            exposure; without them levered books cannot fund exposure and may fail with
            insufficient cash (or, in Reg T legacy research mode, force liquidations). Enable
            margin borrowing + revolver, or reduce leverage to 1.0x or less.
          </p>
        )}
      </section>

      {/* Execution */}
      <section className="panel p-3">
        <div className="panel-label mb-2">End-of-Day Auction Execution &amp; Filters</div>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-5">
          <Field label="Max % of ADV per day" hint="Participation cap; excess carries as residual">
            <input
              className="input"
              type="number"
              step="0.5"
              value={settings.max_participation_rate * 100}
              onChange={(e) => num("max_participation_rate", String(Number(e.target.value) / 100))}
            />
          </Field>
          <Field label="ADV window (trading days)">
            <input className="input" type="number" value={settings.adv_window} onChange={(e) => num("adv_window", e.target.value)} />
          </Field>
          <Field label="Auction spread (bps)">
            <input className="input" type="number" step="0.5" value={settings.auction_spread_bps} onChange={(e) => num("auction_spread_bps", e.target.value)} />
          </Field>
          <Field label="Slippage (bps)">
            <input className="input" type="number" step="0.5" value={settings.slippage_bps} onChange={(e) => num("slippage_bps", e.target.value)} />
          </Field>
          <Field label="Impact at full cap (bps)">
            <input className="input" type="number" step="0.5" value={settings.impact_bps} onChange={(e) => num("impact_bps", e.target.value)} />
          </Field>
          <Field label="Commission per share">
            <input className="input" type="number" step="0.001" value={settings.commission_per_share} onChange={(e) => num("commission_per_share", e.target.value)} />
          </Field>
          <Field label="Min commission (per order)">
            <input className="input" type="number" step="0.5" value={settings.min_commission} onChange={(e) => num("min_commission", e.target.value)} />
          </Field>
          <Field label="Futures commission / contract">
            <input className="input" type="number" step="0.1" value={settings.futures_commission_per_contract} onChange={(e) => num("futures_commission_per_contract", e.target.value)} />
          </Field>
          <Field label="Min stock price" hint="Filters penny/nanocap names">
            <input className="input" type="number" step="0.5" value={settings.min_price} onChange={(e) => num("min_price", e.target.value)} />
          </Field>
          <Field label="Min ADV ($)" hint="Filters untradeable / nanocap names">
            <input className="input" type="number" step="100000" value={settings.min_adv_dollars} onChange={(e) => num("min_adv_dollars", e.target.value)} />
          </Field>
          <Field label="Residual order expiry (calendar days)">
            <input className="input" type="number" value={settings.max_residual_calendar_days} onChange={(e) => num("max_residual_calendar_days", e.target.value)} />
          </Field>
          <label className="flex items-end gap-2 pb-1 text-[12px]">
            <input
              type="checkbox"
              checked={settings.carry_residual}
              onChange={(e) => update("carry_residual", e.target.checked)}
            />
            Carry unfilled orders forward
          </label>
        </div>
      </section>

      {/* Cash, FX, financing */}
      <section className="panel p-3">
        <div className="panel-label mb-2">Cash Management, FX &amp; Financing</div>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-5">
          <Field label="Cash parking spread (%)" hint="Earned rate = policy rate − spread">
            <input
              className="input"
              type="number"
              step="0.05"
              value={settings.cash_parking_spread * 100}
              onChange={(e) => num("cash_parking_spread", String(Number(e.target.value) / 100))}
            />
          </Field>
          <Field label="Margin spread (%)" hint="Charged rate = policy rate + spread">
            <input
              className="input"
              type="number"
              step="0.05"
              value={settings.financing_spread * 100}
              onChange={(e) => num("financing_spread", String(Number(e.target.value) / 100))}
            />
          </Field>
          <Field label="FX conversion spread (bps)">
            <input className="input" type="number" step="1" value={settings.fx_spread_bps} onChange={(e) => num("fx_spread_bps", e.target.value)} />
          </Field>
          <Field label="Flat policy rate fallback (ann. %)">
            <input
              className="input"
              type="number"
              step="0.05"
              value={settings.default_policy_rate * 100}
              onChange={(e) => num("default_policy_rate", String(Number(e.target.value) / 100))}
            />
          </Field>
          <Field label="MER (ann. %)">
            <input
              className="input"
              type="number"
              step="0.05"
              value={settings.mer_annual * 100}
              onChange={(e) => num("mer_annual", String(Number(e.target.value) / 100))}
            />
          </Field>
          <label className="flex items-end gap-2 pb-1 text-[12px]">
            <input type="checkbox" checked={settings.allow_margin} onChange={(e) => update("allow_margin", e.target.checked)} />
            Allow margin borrowing
          </label>
          <label className="flex items-end gap-2 pb-1 text-[12px]">
            <input type="checkbox" checked={booleanish(settings.allow_revolver)} onChange={(e) => update("allow_revolver", e.target.checked)} />
            Revolver facility (draw/paydown margin debt)
          </label>
          <label className="flex items-end gap-2 pb-1 text-[12px]">
            <input type="checkbox" checked={settings.auto_repay_margin} onChange={(e) => update("auto_repay_margin", e.target.checked)} />
            Auto-repay margin from base cash
          </label>
          <label className="flex items-end gap-2 pb-1 text-[12px]">
            <input type="checkbox" checked={settings.cash_sweep_enabled} onChange={(e) => update("cash_sweep_enabled", e.target.checked)} />
            Sweep free cash into parked cash
          </label>
          <Field label="Short collateral ratio (x)" hint="1.02 = 102% rule (proceeds + 2% own cash restricted)">
            <input
              className="input"
              type="number"
              step="0.01"
              min="1"
              value={settings.short_collateral_ratio}
              onChange={(e) => num("short_collateral_ratio", e.target.value)}
            />
          </Field>
          <Field label="Short borrow fee (bps / year)">
            <input
              className="input"
              type="number"
              step="1"
              min="0"
              value={settings.short_borrow_bps}
              onChange={(e) => num("short_borrow_bps", e.target.value)}
            />
          </Field>
          <label className="col-span-2 block">
            <span className="panel-label mb-1 block">Policy rate symbols (currency:NORGATE_SYMBOL)</span>
            <input
              className="input"
              placeholder="CAD:%CACRT, USD:%FFYE"
              value={policyRateText}
              onChange={(e) => setPolicyRateText(e.target.value)}
            />
          </label>
          <label className="col-span-2 block">
            <span className="panel-label mb-1 block">FX pair overrides (currency:SYMBOL)</span>
            <input
              className="input"
              placeholder="CAD:CADUSD, USD:USDCAD"
              value={fxSymbolsText}
              onChange={(e) => setFxSymbolsText(e.target.value)}
            />
          </label>
        </div>
      </section>

      {/* Futures & roll config */}
      <section className="panel p-3">
        <div className="panel-label mb-2">Futures Contract Selection &amp; Roll Configuration</div>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Field label="Contract offset (0 = front, 1 = next deferred…)" hint="Preferred maturity: higher values hold longer-dated contracts">
            <input
              className="input"
              type="number"
              min="0"
              max="8"
              value={settings.futures_contract_offset}
              onChange={(e) => num("futures_contract_offset", e.target.value)}
            />
          </Field>
          <Field label="Roll N days before expiry / first notice" hint="Calendar days; used when continuous &ES-style targets roll">
            <input
              className="input"
              type="number"
              min="0"
              max="60"
              value={settings.futures_roll_days_before_expiry}
              onChange={(e) => num("futures_roll_days_before_expiry", e.target.value)}
            />
          </Field>
        </div>
      </section>

      {/* Delisting */}
      <section className="panel p-3">
        <div className="panel-label mb-2">Delisting Handling</div>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Field label="Grace sessions" hint="Consecutive missing sessions before liquidation">
            <input className="input" type="number" value={settings.delisting_grace_sessions} onChange={(e) => num("delisting_grace_sessions", e.target.value)} />
          </Field>
          <Field label="Liquidation haircut (bps)">
            <input className="input" type="number" value={settings.delisting_haircut_bps} onChange={(e) => num("delisting_haircut_bps", e.target.value)} />
          </Field>
        </div>
      </section>
    </div>
  );
}
