"use client";

import { useState } from "react";
import { apiPost } from "@/lib/api";
import { PendingActionsPanel } from "./PendingActionsPanel";

type ChatTurn = { role: "user" | "assistant"; content: string };

type TraceEntry = { tool: string; args: Record<string, unknown>; result: string };

type ChatResponse = {
  ok: boolean;
  message?: string;
  error?: string;
  trace?: TraceEntry[];
};

function TraceList({ trace }: { trace: TraceEntry[] }) {
  const [open, setOpen] = useState<Record<number, boolean>>({});
  if (trace.length === 0) return null;
  return (
    <div className="mt-3">
      <div className="panel-label mb-1.5 text-[10.5px] uppercase">Tools used</div>
      <div className="grid gap-1">
        {trace.map((t, i) => (
          <div
            key={i}
            className="border-t pt-1 text-[11px]"
            style={{ borderColor: "var(--gridline)" }}
          >
            <button
              onClick={() => setOpen((o) => ({ ...o, [i]: !o[i] }))}
              className="flex w-full items-center justify-between text-left"
            >
              <span>
                <span className="font-mono" style={{ color: "var(--series-1)" }}>
                  {t.tool}
                </span>
                <span className="ml-2 tabular" style={{ color: "var(--text-muted)" }}>
                  {JSON.stringify(t.args)}
                </span>
              </span>
              <span style={{ color: "var(--text-muted)" }}>
                {open[i] ? "▾" : "▸"}
              </span>
            </button>
            {open[i] && (
              <pre
                className="mt-1 overflow-x-auto whitespace-pre-wrap break-all text-[10.5px]"
                style={{ color: "var(--text-secondary)" }}
              >
                {t.result}
              </pre>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

export function AgentPanel() {
  const [history, setHistory] = useState<ChatTurn[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [trace, setTrace] = useState<TraceEntry[]>([]);

  const send = async () => {
    const text = input.trim();
    if (!text || busy) return;
    const nextHistory: ChatTurn[] = [...history, { role: "user", content: text }];
    setHistory(nextHistory);
    setInput("");
    setBusy(true);
    setError(null);
    setTrace([]);
    try {
      const res = await apiPost<ChatResponse>("/agent/chat", {
        messages: nextHistory.map((t) => ({ role: t.role, content: t.content })),
      });
      if (res.ok && res.message !== undefined) {
        setHistory([...nextHistory, { role: "assistant", content: res.message }]);
        setTrace(res.trace ?? []);
      } else {
        setError(res.error ?? "Assistant error.");
        if (res.trace && res.trace.length > 0) setTrace(res.trace);
      }
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="mb-4 flex items-baseline justify-between">
        <h1 className="text-sm font-semibold tracking-tight">Assistant</h1>
        <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
          Runs the same tools as the MCP server, server-side. Live rebalances are only ever
          staged for your approval — it cannot place orders.
        </p>
      </div>

      <div className="panel p-4">
        <div className="mb-3 flex h-72 flex-col gap-2 overflow-y-auto">
          {history.length === 0 && !busy && (
            <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>
              Ask me to check data coverage, summarize a saved strategy, or run a backtest —
              e.g. “run the saved portfolio backtest for Q1 and summarize the metrics”.
            </p>
          )}
          {history.map((turn, i) => (
            <div
              key={i}
              className="max-w-[85%] whitespace-pre-wrap break-words rounded px-3 py-2 text-[12px]"
              style={{
                alignSelf: turn.role === "user" ? "flex-end" : "flex-start",
                background:
                  turn.role === "user" ? "var(--panel-raised)" : "var(--plane)",
                border: "1px solid var(--border)",
                color: "var(--text-primary)",
              }}
            >
              {turn.content}
            </div>
          ))}
          {busy && (
            <div className="text-[11px]" style={{ color: "var(--text-muted)" }}>
              Running tools…
            </div>
          )}
        </div>

        {error && (
          <p className="mb-2 text-[12px]" style={{ color: "var(--status-critical)" }}>
            {error}
          </p>
        )}

        <TraceList trace={trace} />

        <div className="mt-3 flex items-center gap-2 border-t pt-3" style={{ borderColor: "var(--border)" }}>
          <input
            className="input flex-1"
            placeholder="Ask about data, strategies, backtests…"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) void send();
            }}
            disabled={busy}
          />
          <button onClick={() => void send()} disabled={busy || !input.trim()} className="btn-primary">
            {busy ? "Working…" : "Send"}
          </button>
        </div>
      </div>

      <PendingActionsPanel />
    </div>
  );
}
