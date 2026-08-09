"use client";

import { useCallback, useEffect, useState } from "react";
import { apiGet, apiPost } from "@/lib/api";

/** A staged live rebalance created by an agent (MCP `preview_rebalance`) that only a human
 * can execute. See backend/app/core/pending_actions_store.py + backend/app/api/agent.py. */
type PendingAction = {
  id: string;
  created_at: string;
  expires_at: string;
  status: string;
  portfolio_id: string;
  portfolio_name: string;
  origin: string;
  min_cash_pct: number;
  max_gross_leverage: number;
  net_liquidation: number;
  target_weights: Record<string, number>;
  trades: Array<{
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
  }>;
  stats: {
    turnover_dollars: number;
    gross_exposure_before: number;
    net_exposure_before: number;
    gross_exposure_after: number;
    net_exposure_after: number;
  } | null;
  rebalance_frequency: string;
  estimated_cost: number;
  estimated_cost_bps: number;
  expired: boolean;
};

type PendingResponse = { ok: boolean; pending_actions: PendingAction[]; error: string | null };

type ConfirmResponse = {
  ok: boolean;
  submitted: boolean;
  pending_action_id: string;
  pending_status: string;
  estimated_cost: number;
  error: string | null;
};

const REFRESH_MS = 15_000;

function money(v: number): string {
  return v.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
}

function moneyPrecise(v: number): string {
  return v.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 2 });
}

function pct(v: number): string {
  return `${(v * 100).toFixed(1)}%`;
}

function when(v: string): string {
  return new Date(v).toLocaleString();
}

export function PendingActionsPanel() {
  const [actions, setActions] = useState<PendingAction[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Record<string, string>>({});

  const refresh = useCallback(() => {
    apiGet<PendingResponse>("/agent/pending")
      .then((res) => {
        if (res.ok) setActions(res.pending_actions);
      })
      .catch(() => setActions([]))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, REFRESH_MS);
    return () => clearInterval(timer);
  }, [refresh]);

  const confirm = async (action: PendingAction) => {
    setBusyId(action.id);
    setMessages((m) => ({ ...m, [action.id]: "" }));
    try {
      const res = await apiPost<ConfirmResponse>("/agent/confirm", {
        pending_action_id: action.id,
      });
      if (res.ok && res.submitted) {
        setMessages((m) => ({
          ...m,
          [action.id]: `Submitted ${action.trades.length} MOC order${action.trades.length === 1 ? "" : "s"} to IB Gateway (paper), est. cost ${moneyPrecise(res.estimated_cost ?? action.estimated_cost)}.`,
        }));
      } else {
        setMessages((m) => ({ ...m, [action.id]: res.error ?? "Confirm failed." }));
      }
    } catch (e) {
      setMessages((m) => ({ ...m, [action.id]: String(e) }));
    } finally {
      setBusyId(null);
      refresh();
    }
  };

  const dismiss = async (action: PendingAction) => {
    setBusyId(action.id);
    setMessages((m) => ({ ...m, [action.id]: "" }));
    try {
      const res = await apiPost<{ ok: boolean; cancelled: boolean; error: string | null }>(
        `/agent/pending/${action.id}/cancel`,
        {}
      );
      setMessages((m) => ({
        ...m,
        [action.id]: res.ok ? "Dismissed — nothing was placed." : res.error ?? "Dismiss failed.",
      }));
    } catch (e) {
      setMessages((m) => ({ ...m, [action.id]: String(e) }));
    } finally {
      setBusyId(null);
      refresh();
    }
  };

  return (
    <div className="panel mt-4 p-4">
      <div className="mb-2 flex items-center justify-between">
        <div className="panel-label">Pending Confirmations (from agent)</div>
        <button onClick={refresh} className="text-[11px]" style={{ color: "var(--series-1)" }}>
          Refresh
        </button>
      </div>
      <p className="mb-3 text-[11px]" style={{ color: "var(--text-muted)" }}>
        Actions staged by an agent (e.g. via the Assistant panel or the MCP{" "}
        <code className="text-[11px]">preview_rebalance</code> tool). Nothing is placed until
        you click Confirm here — the submission is recomputed fresh at that moment.
      </p>

      {loading && actions.length === 0 ? (
        <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>
          Loading…
        </p>
      ) : actions.length === 0 ? (
        <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>
          No actions awaiting confirmation.
        </p>
      ) : (
        <div className="grid gap-4">
          {actions.map((action) => (
            <div
              key={action.id}
              className="border-t pt-3"
              style={{ borderColor: "var(--gridline)", opacity: action.expired ? 0.6 : 1 }}
            >
              <div className="mb-1 flex flex-wrap items-baseline justify-between gap-2 text-[12px]">
                <span className="font-medium" style={{ color: "var(--text-primary)" }}>
                  {action.portfolio_name}
                  {action.expired && (
                    <span
                      className="ml-2 text-[10px] font-medium uppercase"
                      style={{ color: "var(--status-critical)" }}
                    >
                      Expired
                    </span>
                  )}
                </span>
                <span className="tabular text-[11px]" style={{ color: "var(--text-muted)" }}>
                  staged {when(action.created_at)} · expires {when(action.expires_at)}
                </span>
              </div>

              <div className="mb-2 flex flex-wrap gap-x-6 gap-y-1 text-[11.5px]" style={{ color: "var(--text-muted)" }}>
                <span className="tabular">
                  Est. cost{" "}
                  <span style={{ color: "var(--status-critical)" }}>
                    {moneyPrecise(action.estimated_cost)}
                  </span>{" "}
                  ({action.estimated_cost_bps.toFixed(1)}bps eff.)
                </span>
                {action.stats && (
                  <span className="tabular">
                    Gross exposure {pct(action.stats.gross_exposure_before)} →{" "}
                    {pct(action.stats.gross_exposure_after)}
                  </span>
                )}
                <span className="tabular">NAV {money(action.net_liquidation)}</span>
                <span className="tabular">
                  {action.trades.length} trade{action.trades.length === 1 ? "" : "s"}
                </span>
              </div>

              {action.trades.length > 0 && (
                <div className="mb-2 overflow-x-auto">
                  <table className="w-full text-[11.5px]">
                    <thead>
                      <tr className="tabular text-left" style={{ color: "var(--text-muted)" }}>
                        <th className="pb-1 font-normal">Symbol</th>
                        <th className="pb-1 font-normal">Side</th>
                        <th className="pb-1 font-normal text-right">Qty</th>
                        <th className="pb-1 font-normal text-right">Weight →</th>
                        <th className="pb-1 font-normal text-right">Price</th>
                        <th className="pb-1 font-normal text-right">Value</th>
                        <th className="pb-1 font-normal text-right">Est. Cost</th>
                      </tr>
                    </thead>
                    <tbody className="tabular">
                      {action.trades.map((t) => (
                        <tr
                          key={t.symbol}
                          className="border-t"
                          style={{ borderColor: "var(--gridline)" }}
                        >
                          <td className="py-0.5">{t.symbol}</td>
                          <td
                            className="py-0.5"
                            style={{
                              color:
                                t.side === "BUY"
                                  ? "var(--status-good)"
                                  : "var(--status-critical)",
                            }}
                          >
                            {t.side}
                          </td>
                          <td className="py-0.5 text-right">{t.quantity}</td>
                          <td className="py-0.5 text-right">
                            {pct(t.current_weight)} → {pct(t.target_weight)}
                          </td>
                          <td className="py-0.5 text-right">{moneyPrecise(t.price)}</td>
                          <td className="py-0.5 text-right">{money(t.market_value)}</td>
                          <td className="py-0.5 text-right">{moneyPrecise(t.estimated_cost)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              <div className="flex items-center gap-2">
                <button
                  onClick={() => confirm(action)}
                  disabled={busyId === action.id || action.expired}
                  className="btn-primary"
                >
                  {busyId === action.id ? "Submitting…" : "Confirm & Submit (Paper)"}
                </button>
                <button
                  onClick={() => dismiss(action)}
                  disabled={busyId === action.id || action.expired}
                  className="text-[11px] font-medium"
                  style={{
                    color: "var(--text-muted)",
                    opacity: action.expired ? 0.5 : 1,
                  }}
                >
                  {busyId === action.id ? "…" : "Dismiss"}
                </button>
                {action.expired && (
                  <span className="text-[11px]" style={{ color: "var(--status-warning)" }}>
                    Expired previews can&apos;t be executed — re-run the preview.
                  </span>
                )}
              </div>

              {messages[action.id] && (
                <p
                  className="mt-2 text-[12px]"
                  style={{
                    color: messages[action.id].startsWith("Submitted")
                      ? "var(--status-good)"
                      : "var(--status-critical)",
                  }}
                >
                  {messages[action.id]}
                </p>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
