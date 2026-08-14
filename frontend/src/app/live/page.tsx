"use client";

import { useCallback, useEffect, useState } from "react";
import { API_BASE, apiGet, apiPost } from "@/lib/api";
import { StatTile } from "../components/StatTile";
import { WaterfallChart, type WaterfallItem } from "../components/WaterfallChart";
import { PendingActionsPanel } from "../components/PendingActionsPanel";
import { PerformanceChart } from "../components/PerformanceChart";

type Position = {
  symbol: string;
  quantity: number;
  market_price: number;
  market_value: number;
  average_cost: number;
  unrealized_pnl: number;
  realized_pnl: number;
};

type AccountResponse = {
  ok: boolean;
  connected: boolean;
  account_id: string;
  net_liquidation: number;
  total_cash_value: number;
  buying_power: number;
  maint_margin_req: number;
  init_margin_req: number;
  available_funds: number;
  excess_liquidity: number;
  cushion: number;
  daily_pnl: number;
  unrealized_pnl: number;
  realized_pnl: number;
  accrued_cash: number;
  positions: Position[];
  error: string | null;
};

type OrderOut = {
  order_id: number;
  symbol: string;
  action: string;
  order_type: string;
  quantity: number;
  filled: number;
  remaining: number;
  status: string;
  avg_fill_price: number;
  price: number;
  market_value: number;
  estimated_cost: number;
};

type OrdersResponse = { ok: boolean; orders: OrderOut[]; error: string | null };

type TradeInstruction = {
  symbol: string;
  side: string;
  quantity: number;
  current_qty: number;
  target_qty: number;
  current_weight: number;
  target_weight: number;
  order_type: string;
  price: number;
  market_value: number;
  estimated_commission: number;
  estimated_slippage: number;
  estimated_cost: number;
  commission_source: string;
};

type RebalanceStats = {
  turnover_dollars: number;
  gross_exposure_before: number;
  net_exposure_before: number;
  gross_exposure_after: number;
  net_exposure_after: number;
};

type RebalanceResponse = {
  ok: boolean;
  submitted: boolean;
  net_liquidation: number;
  target_weights: Record<string, number>;
  trades: TradeInstruction[];
  stats: RebalanceStats | null;
  estimated_cost: number;
  estimated_cost_bps: number;
  rebalance_frequency: string;
  min_cash_pct: number;
  max_gross_leverage: number;
  error: string | null;
};

type SavedPortfolioSleeve = { name: string; weight: number; symbols: string[] | null; universe_index: string | null };
type SavedPortfolio = {
  id: string;
  name: string;
  benchmark_symbol: string;
  sleeves: SavedPortfolioSleeve[];
};

type ExAnteRiskMetrics = {
  window: string;
  lookback_days: number;
  observations: number;
  forecast_volatility_annualized: number;
  benchmark_volatility_annualized: number;
  forecast_tracking_error_annualized: number;
  forecast_beta: number | null;
  forecast_var_95: number;
  forecast_cvar_95: number;
};

type RiskResponse = {
  ok: boolean;
  target_weights: Record<string, number>;
  metrics: ExAnteRiskMetrics[];
  error: string | null;
};

type PerformanceMetrics = {
  sharpe: number | null;
  sortino: number | null;
  max_drawdown: number | null;
  information_ratio: number | null;
  tracking_error: number | null;
  beta: number | null;
  jensens_alpha: number | null;
  correlation: number | null;
};

type ExPostSeriesPoint = { date: string; portfolio_cum_return: number; benchmark_cum_return: number };

type ExPostPerformanceResponse = {
  ok: boolean;
  tracking_since: string | null;
  n_days: number;
  series: ExPostSeriesPoint[];
  metrics: PerformanceMetrics | null;
  error: string | null;
};

type PnlDriver = { symbol: string; pnl: number };
type PnlDriversResponse = {
  ok: boolean;
  today: PnlDriver[];
  yesterday: PnlDriver[];
  yesterday_date: string | null;
  day_before_date: string | null;
  positions_changed_since: string[];
  error: string | null;
};

type BlotterTrade = {
  symbol: string;
  side: string;
  quantity: number;
  price: number;
  market_value: number;
  estimated_commission: number;
  estimated_slippage: number;
  estimated_cost: number;
  commission_source: string;
};
type BlotterEntry = {
  id: string;
  timestamp: string;
  portfolio_id: string;
  portfolio_name: string;
  target_weights: Record<string, number>;
  trades: BlotterTrade[];
  net_liquidation: number;
};
type BlotterResponse = {
  ok: boolean;
  entries: BlotterEntry[];
  total_estimated_cost: number;
  error: string | null;
};

const WINDOW_ORDER = ["1M", "3M", "6M", "1Y"];

const REFRESH_MS = 15_000;
const CONFIRM_PHRASE = "confirm trades";
const CANCEL_PHRASE = "cancel orders";
// NYSE's MOC order cancel/reduce cutoff -- IBKR itself will reject a cancel after the exchange
// cutoff, so this is a client-side courtesy gate, not the actual enforcement point.
const CANCEL_CUTOFF_ET = { hour: 15, minute: 45 };

const EMPTY_REBALANCE: RebalanceResponse = {
  ok: false, submitted: false, net_liquidation: 0, target_weights: {}, trades: [],
  stats: null, estimated_cost: 0, estimated_cost_bps: 0, rebalance_frequency: "",
  min_cash_pct: 0, max_gross_leverage: 1, error: null,
};

function pct(v: number): string {
  return `${(v * 100).toFixed(1)}%`;
}

function money(v: number): string {
  return v.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
}

function moneyPrecise(v: number): string {
  return v.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 2 });
}

/** Current hour/minute in America/New_York, independent of the viewer's own timezone -- the
 * cancel-cutoff gate has to reflect the exchange's clock, not wherever this browser happens to
 * be. */
function nowEasternHourMinute(): { hour: number; minute: number } {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York", hour: "2-digit", minute: "2-digit", hour12: false,
  }).formatToParts(new Date());
  const hour = Number(parts.find((p) => p.type === "hour")?.value ?? "0");
  const minute = Number(parts.find((p) => p.type === "minute")?.value ?? "0");
  return { hour, minute };
}

function isPastCancelCutoff(): boolean {
  const { hour, minute } = nowEasternHourMinute();
  return hour > CANCEL_CUTOFF_ET.hour || (hour === CANCEL_CUTOFF_ET.hour && minute >= CANCEL_CUTOFF_ET.minute);
}

export default function LiveTradingPage() {
  const [account, setAccount] = useState<AccountResponse | null>(null);
  const [accountLoading, setAccountLoading] = useState(true);
  const [orders, setOrders] = useState<OrderOut[]>([]);
  const [pastCutoff, setPastCutoff] = useState(() => isPastCancelCutoff());
  const [cancelling, setCancelling] = useState(false);
  const [cancelMessage, setCancelMessage] = useState<string | null>(null);
  const [cancelArmed, setCancelArmed] = useState(false);
  const [cancelConfirmText, setCancelConfirmText] = useState("");

  const [portfolios, setPortfolios] = useState<SavedPortfolio[]>([]);
  const [selectedPortfolioId, setSelectedPortfolioId] = useState("");
  const [minCashPct, setMinCashPct] = useState("0");
  const [maxGrossLeverage, setMaxGrossLeverage] = useState("1.0");

  const [preview, setPreview] = useState<RebalanceResponse | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [confirmText, setConfirmText] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [submitResult, setSubmitResult] = useState<RebalanceResponse | null>(null);

  const [risk, setRisk] = useState<RiskResponse | null>(null);
  const [riskLoading, setRiskLoading] = useState(false);

  const loadRisk = useCallback((portfolioId: string) => {
    if (!portfolioId) {
      setRisk(null);
      return;
    }
    setRiskLoading(true);
    apiGet<RiskResponse>(`/live/portfolios/${portfolioId}/risk`)
      .then(setRisk)
      .catch((e) => setRisk({ ok: false, target_weights: {}, metrics: [], error: String(e) }))
      .finally(() => setRiskLoading(false));
  }, []);

  const refreshAccount = useCallback(() => {
    apiGet<AccountResponse>("/live/account")
      .then((res) => {
        setAccount(res);
        setAccountLoading(false);
      })
      .catch((e) =>
        setAccount({
          ok: false, connected: false, account_id: "", net_liquidation: 0, total_cash_value: 0,
          buying_power: 0, maint_margin_req: 0, init_margin_req: 0, available_funds: 0,
          excess_liquidity: 0, cushion: 0, daily_pnl: 0, unrealized_pnl: 0, realized_pnl: 0,
          accrued_cash: 0, positions: [], error: String(e),
        })
      )
      .finally(() => setAccountLoading(false));
  }, []);

  const refreshOrders = useCallback(() => {
    apiGet<OrdersResponse>("/live/orders")
      .then((res) => setOrders(res.ok ? res.orders : []))
      .catch(() => setOrders([]));
  }, []);

  const [pnlDrivers, setPnlDrivers] = useState<PnlDriversResponse | null>(null);
  const [pnlDriversLoading, setPnlDriversLoading] = useState(true);

  const refreshPnlDrivers = useCallback(() => {
    apiGet<PnlDriversResponse>("/live/pnl-drivers")
      .then(setPnlDrivers)
      .catch((e) =>
        setPnlDrivers({
          ok: false, today: [], yesterday: [], yesterday_date: null, day_before_date: null,
          positions_changed_since: [], error: String(e),
        })
      )
      .finally(() => setPnlDriversLoading(false));
  }, []);

  const [blotter, setBlotter] = useState<BlotterEntry[]>([]);

  const refreshBlotter = useCallback(() => {
    apiGet<BlotterResponse>("/live/blotter")
      .then((res) => setBlotter(res.ok ? res.entries : []))
      .catch(() => setBlotter([]));
  }, []);

  const [performance, setPerformance] = useState<ExPostPerformanceResponse | null>(null);
  const [performanceLoading, setPerformanceLoading] = useState(true);
  const [performanceBenchmark, setPerformanceBenchmark] = useState("SPY");
  const [performanceStartDate, setPerformanceStartDate] = useState("");

  const refreshPerformance = useCallback((benchmarkSymbol: string, startDate: string) => {
    const qs = new URLSearchParams({ benchmark_symbol: benchmarkSymbol });
    if (startDate) qs.set("start_date", startDate);
    apiGet<ExPostPerformanceResponse>(`/live/ex-post-performance?${qs.toString()}`)
      .then(setPerformance)
      .catch((e) =>
        setPerformance({ ok: false, tracking_since: null, n_days: 0, series: [], metrics: null, error: String(e) })
      )
      .finally(() => setPerformanceLoading(false));
  }, []);

  useEffect(() => {
    refreshAccount();
    refreshOrders();
    refreshPerformance("SPY", "");
    refreshBlotter();
    refreshPnlDrivers();
    apiGet<SavedPortfolio[]>("/portfolio-library")
      .then(setPortfolios)
      .catch(() => setPortfolios([]));

    const dataTimer = setInterval(() => {
      refreshAccount();
      refreshOrders();
    }, REFRESH_MS);
    const clockTimer = setInterval(() => setPastCutoff(isPastCancelCutoff()), 30_000);
    return () => {
      clearInterval(dataTimer);
      clearInterval(clockTimer);
    };
  }, [refreshAccount, refreshOrders, refreshPerformance, refreshBlotter, refreshPnlDrivers]);

  const selectedPortfolio = portfolios.find((p) => p.id === selectedPortfolioId) ?? null;

  const runPreview = async () => {
    if (!selectedPortfolioId) return;
    setPreviewing(true);
    setPreview(null);
    setSubmitResult(null);
    setConfirmText("");
    try {
      const qs = `min_cash_pct=${encodeURIComponent(minCashPct || "0")}&max_gross_leverage=${encodeURIComponent(maxGrossLeverage || "1.0")}`;
      const res = await apiGet<RebalanceResponse>(
        `/live/portfolios/${selectedPortfolioId}/preview?${qs}`
      );
      setPreview(res);
    } catch (e) {
      setPreview({ ...EMPTY_REBALANCE, error: String(e) });
    } finally {
      setPreviewing(false);
    }
  };

  const canSubmit = confirmText.trim().toLowerCase() === CONFIRM_PHRASE;

  const runSubmit = async () => {
    if (!selectedPortfolioId || !canSubmit) return;
    setSubmitting(true);
    try {
      const qs = `min_cash_pct=${encodeURIComponent(minCashPct || "0")}&max_gross_leverage=${encodeURIComponent(maxGrossLeverage || "1.0")}`;
      const res = await apiPost<RebalanceResponse>(
        `/live/portfolios/${selectedPortfolioId}/rebalance?${qs}`,
        {}
      );
      setSubmitResult(res);
      setConfirmText("");
      refreshAccount();
      refreshOrders();
      refreshBlotter();
    } catch (e) {
      setSubmitResult({ ...EMPTY_REBALANCE, error: String(e) });
    } finally {
      setSubmitting(false);
    }
  };

  const runCancelAll = async () => {
    setCancelling(true);
    setCancelMessage(null);
    try {
      const res = await apiPost<{ ok: boolean; error: string | null }>("/live/orders/cancel-all", {});
      setCancelMessage(res.ok ? "All open orders cancelled." : res.error);
      setCancelArmed(false);
      setCancelConfirmText("");
      refreshOrders();
    } catch (e) {
      setCancelMessage(String(e));
    } finally {
      setCancelling(false);
    }
  };

  const weightChangeItems: WaterfallItem[] =
    preview?.ok
      ? preview.trades
          .map((t) => ({
            label: t.symbol,
            value: t.target_weight - t.current_weight,
            tone: (t.target_weight - t.current_weight >= 0 ? "good" : "bad") as "good" | "bad",
          }))
          .sort((a, b) => Math.abs(b.value) - Math.abs(a.value))
      : [];

  const connected = account?.connected ?? false;

  return (
    <div>
      <div className="mb-4 flex items-baseline justify-between">
        <h1 className="text-sm font-semibold tracking-tight">Live Trading (Paper)</h1>
        <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
          Reconciles against your real IBKR paper account. Market-on-close orders only.
        </p>
      </div>

      <div className="panel mb-4 p-4">
        <div className="mb-3 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <span
              className="h-2 w-2 rounded-full"
              style={{ background: connected ? "var(--status-good)" : "var(--status-critical)" }}
            />
            <span className="text-[12px] font-medium">
              {accountLoading ? "Connecting…" : connected ? "Connected to IB Gateway (Paper)" : "Disconnected"}
            </span>
            {account?.account_id && (
              <span className="tabular text-[11px]" style={{ color: "var(--text-muted)" }}>
                {account.account_id}
              </span>
            )}
            {orders.length > 0 && (
              <span className="tabular text-[11px]" style={{ color: "var(--status-warning)" }}>
                · {orders.length} open order{orders.length === 1 ? "" : "s"}
              </span>
            )}
          </div>
          <button onClick={refreshAccount} className="text-[11px]" style={{ color: "var(--series-1)" }}>
            Refresh
          </button>
        </div>

        {account && !account.ok && (
          <p className="mb-3 text-[12px]" style={{ color: "var(--status-critical)" }}>
            {account.error}
          </p>
        )}

        {account?.ok && (
          <>
            <div className="grid grid-cols-3 gap-4 border-t pt-3" style={{ borderColor: "var(--border)" }}>
              <StatTile label="Net Liquidation" value={money(account.net_liquidation)} />
              <StatTile label="Cash" value={money(account.total_cash_value)} />
              <StatTile label="Buying Power" value={money(account.buying_power)} />
            </div>

            <div className="mt-4 grid grid-cols-3 gap-4 border-t pt-3" style={{ borderColor: "var(--border)" }}>
              <StatTile
                label="Today's P&L"
                value={money(account.daily_pnl)}
                tone={account.daily_pnl > 0 ? "good" : account.daily_pnl < 0 ? "bad" : "neutral"}
              />
              <StatTile
                label="Unrealized P&L"
                value={money(account.unrealized_pnl)}
                tone={account.unrealized_pnl > 0 ? "good" : account.unrealized_pnl < 0 ? "bad" : "neutral"}
              />
              <StatTile
                label="Realized P&L (today)"
                value={money(account.realized_pnl)}
                tone={account.realized_pnl > 0 ? "good" : account.realized_pnl < 0 ? "bad" : "neutral"}
              />
            </div>

            <div className="mt-4 grid grid-cols-3 gap-4 border-t pt-3" style={{ borderColor: "var(--border)" }}>
              <StatTile
                label="Excess Liquidity"
                value={money(account.excess_liquidity)}
                tone={account.cushion < 0.1 ? "bad" : account.cushion < 0.25 ? "neutral" : "good"}
              />
              <StatTile label="Available Funds" value={money(account.available_funds)} />
              <StatTile
                label="Cushion"
                value={`${(account.cushion * 100).toFixed(1)}%`}
                tone={account.cushion < 0.1 ? "bad" : account.cushion < 0.25 ? "neutral" : "good"}
              />
            </div>
            <p className="mt-2 text-[11px]" style={{ color: "var(--text-muted)" }}>
              IBKR&apos;s own real-time margin figures for this account — Excess Liquidity is
              the equity cushion above the maintenance requirement; IBKR force-liquidates
              positions automatically if it hits $0. This is the broker&apos;s actual
              enforcement, distinct from the Reg T diagnostics shown in backtest results (which
              only price/flag a simulated book, never enforce anything).
            </p>

            <div className="mt-4 border-t pt-3" style={{ borderColor: "var(--border)" }}>
              <div className="panel-label mb-2">Current Positions</div>
              {account.positions.length === 0 ? (
                <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>Flat — no positions.</p>
              ) : (
                <table className="w-full text-[12px]">
                  <thead>
                    <tr className="tabular text-left" style={{ color: "var(--text-muted)" }}>
                      <th className="pb-1 font-normal">Symbol</th>
                      <th className="pb-1 font-normal text-right">Quantity</th>
                      <th className="pb-1 font-normal text-right">Avg Cost</th>
                      <th className="pb-1 font-normal text-right">Market Price</th>
                      <th className="pb-1 font-normal text-right">Market Value</th>
                      <th className="pb-1 font-normal text-right">Unrealized P&L</th>
                    </tr>
                  </thead>
                  <tbody className="tabular">
                    {account.positions.map((p) => (
                      <tr key={p.symbol} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                        <td className="py-1">{p.symbol}</td>
                        <td className="py-1 text-right">{p.quantity}</td>
                        <td className="py-1 text-right">{moneyPrecise(p.average_cost)}</td>
                        <td className="py-1 text-right">{moneyPrecise(p.market_price)}</td>
                        <td className="py-1 text-right">{money(p.market_value)}</td>
                        <td
                          className="py-1 text-right"
                          style={{
                            color:
                              p.unrealized_pnl > 0
                                ? "var(--status-good)"
                                : p.unrealized_pnl < 0
                                  ? "var(--status-critical)"
                                  : "var(--text-primary)",
                          }}
                        >
                          {money(p.unrealized_pnl)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </>
        )}
      </div>

      <div className="panel mb-4 p-4">
        <div className="mb-2 flex items-center justify-between">
          <div className="panel-label">P&L Drivers — What Moved The Book</div>
          <button
            onClick={() => {
              setPnlDriversLoading(true);
              refreshPnlDrivers();
            }}
            disabled={pnlDriversLoading}
            className="text-[11px]"
            style={{ color: "var(--series-1)" }}
          >
            {pnlDriversLoading ? "Loading…" : "Refresh"}
          </button>
        </div>

        {pnlDrivers && !pnlDrivers.ok && (
          <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>{pnlDrivers.error}</p>
        )}

        {pnlDrivers?.ok && (
          <div className="grid grid-cols-2 gap-6">
            <div>
              <div className="mb-1 text-[11px]" style={{ color: "var(--text-muted)" }}>
                Today (IBKR&apos;s own real-time per-position P&L)
              </div>
              {pnlDrivers.today.length === 0 ? (
                <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>No positions.</p>
              ) : (
                <table className="w-full text-[12px]">
                  <tbody className="tabular">
                    {pnlDrivers.today.map((d) => (
                      <tr key={d.symbol} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                        <td className="py-1">{d.symbol}</td>
                        <td
                          className="py-1 text-right"
                          style={{ color: d.pnl > 0 ? "var(--status-good)" : d.pnl < 0 ? "var(--status-critical)" : "var(--text-primary)" }}
                        >
                          {money(d.pnl)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>

            <div>
              <div className="mb-1 text-[11px]" style={{ color: "var(--text-muted)" }}>
                {pnlDrivers.yesterday_date
                  ? `Yesterday (${pnlDrivers.yesterday_date}, estimated)`
                  : "Yesterday (estimated)"}
              </div>
              {pnlDrivers.yesterday.length === 0 ? (
                <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>No positions.</p>
              ) : (
                <table className="w-full text-[12px]">
                  <tbody className="tabular">
                    {pnlDrivers.yesterday.map((d) => (
                      <tr key={d.symbol} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                        <td className="py-1">
                          {d.symbol}
                          {pnlDrivers.positions_changed_since.includes(d.symbol) && (
                            <span title="Position size changed since the day before yesterday — this estimate may not reflect the size actually held." style={{ color: "var(--status-warning)" }}> *</span>
                          )}
                        </td>
                        <td
                          className="py-1 text-right"
                          style={{ color: d.pnl > 0 ? "var(--status-good)" : d.pnl < 0 ? "var(--status-critical)" : "var(--text-primary)" }}
                        >
                          {money(d.pnl)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        )}
        <p className="mt-3 text-[11px]" style={{ color: "var(--text-muted)" }}>
          Today is IBKR&apos;s own live per-position P&L. Yesterday is an estimate — today&apos;s
          position sizes times {pnlDrivers?.day_before_date ?? "the prior session"}&apos;s to{" "}
          {pnlDrivers?.yesterday_date ?? "yesterday"}&apos;s price move, not a broker figure; a *
          marks symbols the blotter shows a trade for in that window, where the estimate may not
          match the size actually held that day.
        </p>
      </div>

      <div className="panel mb-4 p-4">
        <div className="mb-2 flex items-center justify-between">
          <div className="panel-label">
            Outstanding Orders{orders.length > 0 ? ` (${orders.length})` : ""}
          </div>
          <div className="flex items-center gap-3">
            {cancelMessage && (
              <span className="text-[11px]" style={{ color: "var(--text-muted)" }}>{cancelMessage}</span>
            )}
            {cancelArmed ? (
              <>
                <input
                  className="input"
                  style={{ width: 240 }}
                  placeholder={`type "${CANCEL_PHRASE}" to confirm`}
                  value={cancelConfirmText}
                  onChange={(e) => setCancelConfirmText(e.target.value)}
                />
                <button
                  onClick={runCancelAll}
                  disabled={cancelConfirmText.trim().toLowerCase() !== CANCEL_PHRASE || cancelling}
                  className="text-[11px] font-medium"
                  style={{ color: "var(--status-critical)" }}
                >
                  {cancelling ? "Cancelling…" : "Confirm Cancel"}
                </button>
                <button
                  onClick={() => {
                    setCancelArmed(false);
                    setCancelConfirmText("");
                  }}
                  className="text-[11px]"
                  style={{ color: "var(--text-muted)" }}
                >
                  Back
                </button>
              </>
            ) : (
              <button
                onClick={() => setCancelArmed(true)}
                disabled={orders.length === 0 || pastCutoff || cancelling}
                className="text-[11px] font-medium"
                style={{ color: pastCutoff ? "var(--text-muted)" : "var(--status-critical)" }}
                title={pastCutoff ? "Past NYSE's ~15:45 ET MOC cancel cutoff" : "Cancel every open order on the account"}
              >
                {pastCutoff ? "Cancel All (past cutoff)" : "Cancel All Orders"}
              </button>
            )}
            <button onClick={refreshOrders} className="text-[11px]" style={{ color: "var(--series-1)" }}>
              Refresh
            </button>
          </div>
        </div>
        {orders.length === 0 ? (
          <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>No open orders.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-[12px]">
              <thead>
                <tr className="tabular text-left" style={{ color: "var(--text-muted)" }}>
                  <th className="pb-1 font-normal">Order ID</th>
                  <th className="pb-1 font-normal">Symbol</th>
                  <th className="pb-1 font-normal">Action</th>
                  <th className="pb-1 font-normal">Type</th>
                  <th className="pb-1 font-normal text-right">Qty</th>
                  <th className="pb-1 font-normal text-right">Filled</th>
                  <th className="pb-1 font-normal text-right">Remaining</th>
                  <th className="pb-1 font-normal">Status</th>
                  <th className="pb-1 font-normal text-right">Avg Fill</th>
                  <th className="pb-1 font-normal text-right">Market Value</th>
                  <th className="pb-1 font-normal text-right">Est. Cost</th>
                </tr>
              </thead>
              <tbody className="tabular">
                {orders.map((o) => (
                  <tr key={o.order_id} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                    <td className="py-1">{o.order_id}</td>
                    <td className="py-1">{o.symbol}</td>
                    <td className="py-1" style={{ color: o.action === "BUY" ? "var(--status-good)" : "var(--status-critical)" }}>
                      {o.action}
                    </td>
                    <td className="py-1">{o.order_type}</td>
                    <td className="py-1 text-right">{o.quantity}</td>
                    <td className="py-1 text-right">{o.filled}</td>
                    <td className="py-1 text-right">{o.remaining}</td>
                    <td className="py-1">{o.status}</td>
                    <td className="py-1 text-right">{o.avg_fill_price ? o.avg_fill_price.toFixed(2) : "—"}</td>
                    <td className="py-1 text-right">{money(o.market_value)}</td>
                    <td className="py-1 text-right" style={{ color: "var(--status-critical)" }}>
                      {moneyPrecise(o.estimated_cost)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="panel mb-4 p-4">
        <div className="mb-2 flex items-center justify-between">
          <div className="panel-label">
            Ex-Post Performance vs {performanceBenchmark} (realized — what actually happened)
          </div>
          <div className="flex items-center gap-2">
            <label className="flex items-center gap-1 text-[11px]" style={{ color: "var(--text-muted)" }}>
              Since
              <input
                className="input"
                type="date"
                style={{ width: 130 }}
                value={performanceStartDate}
                onChange={(e) => setPerformanceStartDate(e.target.value)}
              />
            </label>
            <input
              className="input"
              style={{ width: 90 }}
              value={performanceBenchmark}
              onChange={(e) => setPerformanceBenchmark(e.target.value.toUpperCase())}
            />
            <button
              onClick={() => {
                setPerformanceLoading(true);
                refreshPerformance(performanceBenchmark, performanceStartDate);
              }}
              disabled={performanceLoading}
              className="text-[11px]"
              style={{ color: "var(--series-1)" }}
            >
              {performanceLoading ? "Computing…" : "Refresh"}
            </button>
          </div>
        </div>

        {performance && !performance.ok && (
          <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>
            {performance.error}
          </p>
        )}

        {performance?.ok && performance.metrics && (
          <>
            <p className="mb-3 text-[11px]" style={{ color: "var(--text-muted)" }}>
              Tracking since {performance.tracking_since} ({performance.n_days} day{performance.n_days === 1 ? "" : "s"} of
              NAV history recorded — this account has no history from before tracking began, so longer-window figures will
              only become meaningful over time). Use &quot;Since&quot; above to narrow the window without losing the
              underlying history.
            </p>
            {performance.series.length > 0 && (
              <div className="mb-4">
                <PerformanceChart
                  data={performance.series}
                  portfolioLabel="Account"
                  benchmarkLabel={performanceBenchmark}
                  markerDates={Array.from(new Set(blotter.map((e) => e.timestamp.slice(0, 10))))}
                />
              </div>
            )}
            <div className="grid grid-cols-4 gap-4">
              <StatTile label="Sharpe" value={performance.metrics.sharpe?.toFixed(2) ?? "—"} />
              <StatTile label="Sortino" value={performance.metrics.sortino?.toFixed(2) ?? "—"} />
              <StatTile
                label="Max Drawdown"
                value={performance.metrics.max_drawdown !== null ? pct(performance.metrics.max_drawdown) : "—"}
                tone="bad"
              />
              <StatTile label="Information Ratio" value={performance.metrics.information_ratio?.toFixed(2) ?? "—"} />
              <StatTile
                label="Tracking Error (ann.)"
                value={performance.metrics.tracking_error !== null ? pct(performance.metrics.tracking_error) : "—"}
              />
              <StatTile label="Beta" value={performance.metrics.beta?.toFixed(2) ?? "—"} />
              <StatTile
                label="Jensen's Alpha (ann.)"
                value={performance.metrics.jensens_alpha !== null ? pct(performance.metrics.jensens_alpha) : "—"}
              />
              <StatTile label="Correlation" value={performance.metrics.correlation?.toFixed(2) ?? "—"} />
            </div>
          </>
        )}
      </div>

      <div className="panel mb-4 p-4">
        <div className="panel-label mb-2">Rebalance a Saved Portfolio</div>
        <div className="grid grid-cols-[1fr_140px_140px_auto] items-end gap-2">
          <label className="block">
            <span className="panel-label mb-1 block">Portfolio</span>
            <select
              className="input"
              value={selectedPortfolioId}
              onChange={(e) => {
                setSelectedPortfolioId(e.target.value);
                setPreview(null);
                setSubmitResult(null);
                setConfirmText("");
                loadRisk(e.target.value);
              }}
            >
              <option value="">Select a saved portfolio…</option>
              {portfolios.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
          </label>
          <label className="block">
            <span className="panel-label mb-1 block">Min Cash %</span>
            <input
              className="input"
              type="number"
              step="0.05"
              min="0"
              max="1"
              value={minCashPct}
              onChange={(e) => setMinCashPct(e.target.value)}
            />
          </label>
          <label className="block">
            <span className="panel-label mb-1 block">Max Gross Leverage</span>
            <input
              className="input"
              type="number"
              step="0.1"
              min="0"
              value={maxGrossLeverage}
              onChange={(e) => setMaxGrossLeverage(e.target.value)}
            />
          </label>
          <button
            onClick={runPreview}
            disabled={!selectedPortfolioId || previewing}
            className="btn-primary"
          >
            {previewing ? "Computing…" : "Preview"}
          </button>
        </div>
        {Number(maxGrossLeverage) > 3.0 && (
          <p className="mt-1.5 text-[11px]" style={{ color: "var(--status-critical)" }}>
            Above 3x gross, IBKR&apos;s margin requirements will typically reject or auto-liquidate — this is not a
            realistic setting for a paper or live account.
          </p>
        )}

        {selectedPortfolio && (
          <div className="mt-3 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <div className="mb-2 flex items-baseline justify-between">
              <div className="panel-label">Strategy Parameters</div>
              <span className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                To change sleeve weights or strategy code, use Portfolio Builder or Risk &amp; Optimization —
                this page only executes whatever that saved portfolio currently resolves to.
              </span>
            </div>
            <div className="mb-2 grid grid-cols-3 gap-4">
              <StatTile label="Benchmark" value={selectedPortfolio.benchmark_symbol} />
              <StatTile
                label="Rebalance Frequency"
                value={preview?.ok ? preview.rebalance_frequency : "— (preview to see)"}
              />
              <StatTile label="Sleeves" value={String(selectedPortfolio.sleeves.length)} />
            </div>
            <table className="w-full text-[11.5px]">
              <thead>
                <tr className="tabular text-left" style={{ color: "var(--text-muted)" }}>
                  <th className="pb-1 font-normal">Sleeve</th>
                  <th className="pb-1 font-normal text-right">Capital Weight</th>
                  <th className="pb-1 font-normal">Universe</th>
                </tr>
              </thead>
              <tbody className="tabular">
                {selectedPortfolio.sleeves.map((s) => (
                  <tr key={s.name} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                    <td className="py-1">{s.name}</td>
                    <td className="py-1 text-right">{pct(s.weight)}</td>
                    <td className="py-1" style={{ color: "var(--text-muted)" }}>
                      {s.universe_index ?? (s.symbols ?? []).join(", ")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {selectedPortfolio && (
          <div className="mt-3 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <div className="mb-2 flex items-center justify-between">
              <div className="panel-label">
                Ex-Ante Risk (forecast, Norgate history only — no broker connection)
              </div>
              <button
                onClick={() => loadRisk(selectedPortfolioId)}
                disabled={riskLoading}
                className="text-[11px]"
                style={{ color: "var(--series-1)" }}
              >
                {riskLoading ? "Computing…" : "Refresh"}
              </button>
            </div>
            {risk && !risk.ok && (
              <p className="text-[12px]" style={{ color: "var(--status-critical)" }}>{risk.error}</p>
            )}
            {risk?.ok && risk.metrics.length === 0 && (
              <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>
                Not enough clean price history for any window yet.
              </p>
            )}
            {risk?.ok && risk.metrics.length > 0 && (
              <table className="w-full text-[11.5px]">
                <thead>
                  <tr className="tabular text-left" style={{ color: "var(--text-muted)" }}>
                    <th className="pb-1 font-normal">Window</th>
                    <th className="pb-1 font-normal text-right">Obs.</th>
                    <th className="pb-1 font-normal text-right">Forecast Vol (ann.)</th>
                    <th className="pb-1 font-normal text-right">Benchmark Vol (ann.)</th>
                    <th className="pb-1 font-normal text-right">Tracking Error vs {selectedPortfolio.benchmark_symbol}</th>
                    <th className="pb-1 font-normal text-right">Beta</th>
                    <th className="pb-1 font-normal text-right">VaR 95% (daily)</th>
                    <th className="pb-1 font-normal text-right">CVaR 95% (daily)</th>
                  </tr>
                </thead>
                <tbody className="tabular">
                  {WINDOW_ORDER.filter((w) => risk.metrics.some((m) => m.window === w)).map((w) => {
                    const m = risk.metrics.find((x) => x.window === w)!;
                    return (
                      <tr key={w} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                        <td className="py-1">{m.window}</td>
                        <td className="py-1 text-right" style={{ color: "var(--text-muted)" }}>{m.observations}</td>
                        <td className="py-1 text-right">{pct(m.forecast_volatility_annualized)}</td>
                        <td className="py-1 text-right" style={{ color: "var(--text-muted)" }}>{pct(m.benchmark_volatility_annualized)}</td>
                        <td className="py-1 text-right">{pct(m.forecast_tracking_error_annualized)}</td>
                        <td className="py-1 text-right">{m.forecast_beta !== null ? m.forecast_beta.toFixed(2) : "—"}</td>
                        <td className="py-1 text-right" style={{ color: "var(--status-critical)" }}>{pct(m.forecast_var_95)}</td>
                        <td className="py-1 text-right" style={{ color: "var(--status-critical)" }}>{pct(m.forecast_cvar_95)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </div>
        )}

        {preview && !preview.ok && (
          <p className="mt-3 text-[12px]" style={{ color: "var(--status-critical)" }}>{preview.error}</p>
        )}

        {preview?.ok && (
          <div className="mt-4 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <div className="panel-label mb-2">
              Rebalance Impact {preview.trades.length === 0 && "(already at target)"}
            </div>

            {preview.stats && (
              <>
                <div className="mb-2 grid grid-cols-4 gap-4">
                  <StatTile label="Turnover" value={money(preview.stats.turnover_dollars)} />
                  <StatTile
                    label={`Est. Cost (${preview.estimated_cost_bps.toFixed(1)}bps eff.)`}
                    value={moneyPrecise(preview.estimated_cost)}
                    tone="bad"
                  />
                  <StatTile
                    label="Gross Exposure Before → After"
                    value={`${pct(preview.stats.gross_exposure_before)} → ${pct(preview.stats.gross_exposure_after)}`}
                  />
                  <StatTile
                    label="Net Exposure Before → After"
                    value={`${pct(preview.stats.net_exposure_before)} → ${pct(preview.stats.net_exposure_after)}`}
                  />
                </div>
                {preview.stats.gross_exposure_after > 1.0 && (
                  <p className="mb-2 text-[11px]" style={{ color: "var(--status-warning)" }}>
                    This rebalance leaves the book overleveraged ({pct(preview.stats.gross_exposure_after)} gross,
                    above 1.0x) — margin/financing costs apply to the excess.
                  </p>
                )}
                {preview.stats.gross_exposure_after < 0.95 && (
                  <p className="mb-2 text-[11px]" style={{ color: "var(--series-1)" }}>
                    This rebalance leaves {pct(1 - preview.stats.gross_exposure_after)} in uninvested cash — worth
                    checking that&apos;s intentional.
                  </p>
                )}
              </>
            )}

            {weightChangeItems.length > 0 && (
              <div className="mb-4">
                <div className="panel-label mb-2">Weight Change by Symbol</div>
                <WaterfallChart items={weightChangeItems} />
              </div>
            )}

            {preview.trades.length > 0 && (
              <div className="overflow-x-auto">
                <table className="w-full text-[12px]">
                  <thead>
                    <tr className="tabular text-left" style={{ color: "var(--text-muted)" }}>
                      <th className="pb-1 font-normal">Symbol</th>
                      <th className="pb-1 font-normal">Side</th>
                      <th className="pb-1 font-normal text-right">Qty</th>
                      <th className="pb-1 font-normal text-right">Qty Before → After</th>
                      <th className="pb-1 font-normal text-right">Weight Before → After</th>
                      <th className="pb-1 font-normal text-right">Price</th>
                      <th className="pb-1 font-normal text-right">Market Value</th>
                      <th className="pb-1 font-normal text-right">Est. Cost</th>
                      <th className="pb-1 font-normal">Order</th>
                    </tr>
                  </thead>
                  <tbody className="tabular">
                    {preview.trades.map((t) => (
                      <tr key={t.symbol} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                        <td className="py-1">{t.symbol}</td>
                        <td className="py-1" style={{ color: t.side === "BUY" ? "var(--status-good)" : "var(--status-critical)" }}>
                          {t.side}
                        </td>
                        <td className="py-1 text-right">{t.quantity}</td>
                        <td className="py-1 text-right">{t.current_qty} → {t.target_qty}</td>
                        <td className="py-1 text-right">{pct(t.current_weight)} → {pct(t.target_weight)}</td>
                        <td className="py-1 text-right">{moneyPrecise(t.price)}</td>
                        <td className="py-1 text-right">{money(t.market_value)}</td>
                        <td
                          className="py-1 text-right"
                          style={{ color: "var(--status-critical)" }}
                          title={`Commission ${moneyPrecise(t.estimated_commission)} (${t.commission_source === "ibkr_whatif" ? "IBKR quote" : "formula estimate"}) + slippage ${moneyPrecise(t.estimated_slippage)}`}
                        >
                          {moneyPrecise(t.estimated_cost)}
                          <span
                            className="ml-1 text-[9px]"
                            style={{ color: t.commission_source === "ibkr_whatif" ? "var(--status-good)" : "var(--text-muted)" }}
                          >
                            {t.commission_source === "ibkr_whatif" ? "IBKR" : "est."}
                          </span>
                        </td>
                        <td className="py-1" style={{ color: "var(--text-muted)" }}>{t.order_type}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {!submitResult && preview.trades.length > 0 && (
              <div className="mt-4 border-t pt-3" style={{ borderColor: "var(--border)" }}>
                <p className="mb-2 text-[11px]" style={{ color: "var(--status-warning)" }}>
                  This places {preview.trades.length} real MOC order{preview.trades.length === 1 ? "" : "s"} on your IBKR paper
                  account at today&apos;s closing auction. Type &quot;{CONFIRM_PHRASE}&quot; below to enable submission.
                </p>
                <div className="flex items-center gap-2">
                  <input
                    className="input flex-1"
                    placeholder={`Type "${CONFIRM_PHRASE}" to enable submit`}
                    value={confirmText}
                    onChange={(e) => setConfirmText(e.target.value)}
                  />
                  <button onClick={runSubmit} disabled={!canSubmit || submitting} className="btn-primary">
                    {submitting ? "Submitting…" : "Submit Rebalance (Paper)"}
                  </button>
                </div>
              </div>
            )}
          </div>
        )}

        {submitResult && (
          <div className="mt-3 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            {submitResult.ok ? (
              <p className="text-[12px]" style={{ color: "var(--status-good)" }}>
                Submitted {submitResult.trades.length} MOC order{submitResult.trades.length === 1 ? "" : "s"} to IB Gateway (paper), est. cost {moneyPrecise(submitResult.estimated_cost)}. See Outstanding Orders below.
              </p>
            ) : (
              <p className="text-[12px]" style={{ color: "var(--status-critical)" }}>{submitResult.error}</p>
            )}
          </div>
        )}
      </div>

      <div className="panel mt-4 p-4">
        <div className="mb-2 flex items-center justify-between">
          <div className="panel-label">Trade Blotter (audit trail)</div>
          <div className="flex items-center gap-3">
            <a
              href={`${API_BASE}/live/blotter/export`}
              className="text-[11px]"
              style={{ color: "var(--series-1)" }}
            >
              Download CSV
            </a>
            <button onClick={refreshBlotter} className="text-[11px]" style={{ color: "var(--series-1)" }}>
              Refresh
            </button>
          </div>
        </div>
        <p className="mb-2 text-[11px]" style={{ color: "var(--text-muted)" }}>
          Every live rebalance actually submitted, most recent first — read-only, durable
          regardless of what IBKR&apos;s own account history shows (IB Gateway only retains
          order/execution history for its current session — restart the Gateway and that side
          resets, but this log doesn&apos;t). Preview calls never appear here since nothing was
          placed.
        </p>
        {blotter.length === 0 ? (
          <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>No submissions recorded yet.</p>
        ) : (
          <div className="grid gap-3">
            {blotter.map((entry) => (
              <div key={entry.id} className="border-t pt-2" style={{ borderColor: "var(--gridline)" }}>
                <div className="mb-1 flex items-baseline justify-between text-[12px]">
                  <span style={{ color: "var(--text-primary)" }}>{entry.portfolio_name}</span>
                  <span className="tabular text-[11px]" style={{ color: "var(--text-muted)" }}>
                    {new Date(entry.timestamp).toLocaleString()} · NAV {money(entry.net_liquidation)}
                  </span>
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-[11.5px]">
                    <thead>
                      <tr className="tabular text-left" style={{ color: "var(--text-muted)" }}>
                        <th className="pb-1 font-normal">Symbol</th>
                        <th className="pb-1 font-normal">Side</th>
                        <th className="pb-1 font-normal text-right">Qty</th>
                        <th className="pb-1 font-normal text-right">Price</th>
                        <th className="pb-1 font-normal text-right">Market Value</th>
                      </tr>
                    </thead>
                    <tbody className="tabular">
                      {entry.trades.map((t, i) => (
                        <tr key={`${entry.id}-${t.symbol}-${i}`} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                          <td className="py-0.5">{t.symbol}</td>
                          <td className="py-0.5" style={{ color: t.side === "BUY" ? "var(--status-good)" : "var(--status-critical)" }}>
                            {t.side}
                          </td>
                          <td className="py-0.5 text-right">{t.quantity}</td>
                          <td className="py-0.5 text-right">{moneyPrecise(t.price)}</td>
                          <td className="py-0.5 text-right">{money(t.market_value)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <PendingActionsPanel />
    </div>
  );
}
