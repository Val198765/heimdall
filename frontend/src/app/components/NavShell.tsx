"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { apiGet, apiPost } from "@/lib/api";

const NAV_STATUS_REFRESH_MS = 20_000;
const AUTO_REFRESH_STORAGE_KEY = "heimdall.autoRefreshConnections";

type DataStatusResponse = { ndu_connected: boolean };
type DataCoverageResponse = { prices: { symbol_count: number; symbols_with_errors: string[] } };
type AccountResponse = { connected: boolean; account_id: string | null };

type ConnectionState = {
  ndu: boolean | null;
  localDb: boolean | null;
  ibkr: boolean | null;
  ibkrAccountId: string | null;
};

const EMPTY_STATE: ConnectionState = { ndu: null, localDb: null, ibkr: null, ibkrAccountId: null };

function StatusDot({ label, ok, detail }: { label: string; ok: boolean | null; detail?: string | null }) {
  const color = ok === null ? "var(--text-muted)" : ok ? "var(--status-good)" : "var(--status-critical)";
  return (
    <span className="flex items-center gap-1.5">
      <span className="h-1.5 w-1.5 rounded-full" style={{ background: color }} />
      {label}
      {detail && <span style={{ color: "var(--text-muted)" }}>({detail})</span>}
    </span>
  );
}

const SECTIONS = [
  {
    heading: "Research",
    items: [
      { href: "/", label: "Overview" },
      { href: "/research", label: "Research Lab" },
      { href: "/strategies", label: "Strategy Console" },
      { href: "/accounting", label: "Accounting Engine" },
      { href: "/portfolio", label: "Portfolio Builder" },
      { href: "/risk", label: "Risk & Optimization" },
    ],
  },
  {
    heading: "Execution",
    items: [
      { href: "/live", label: "Live Trading" },
      ...(process.env.NEXT_PUBLIC_AGENT_ENABLED === "true"
        ? [{ href: "/assistant", label: "Assistant" }]
        : []),
    ],
  },
  {
    heading: "System",
    items: [{ href: "/settings", label: "Settings" }],
  },
];

export function NavShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [now, setNow] = useState<Date | null>(null);
  const [conn, setConn] = useState<ConnectionState>(EMPTY_STATE);
  // Lazy initializer instead of a localStorage-read effect -- the read happens once at mount
  // during render, so the synchronous setState-in-effect lint (react-hooks v6) is avoided.
  // Guarded for static prerendering: client components are also rendered on the server
  // (`next build` prerenders /_not-found and the shell), where `window` does not exist.
  const [nduStarting, setNduStarting] = useState(false);
  const [autoRefresh, setAutoRefresh] = useState<boolean>(() => {
    // Default OFF: the auto-refresh polls three endpoints (/data-status, /data-coverage,
    // /live/account) every 20s, which is chatty for the IBKR client and the cache reads --
    // opt in deliberately. A previously-stored explicit choice is honored.
    // Guarded for static prerendering: `window` does not exist during `next build`.
    if (typeof window === "undefined") return false;
    const stored = window.localStorage.getItem(AUTO_REFRESH_STORAGE_KEY);
    return stored === null ? false : stored === "true";
  });

  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(t);
  }, []);

  const refreshConnections = useCallback(async () => {
    const [ndu, coverage, account] = await Promise.allSettled([
      apiGet<DataStatusResponse>("/data-status"),
      apiGet<DataCoverageResponse>("/data-coverage"),
      apiGet<AccountResponse>("/live/account"),
    ]);
    setConn({
      ndu: ndu.status === "fulfilled" ? ndu.value.ndu_connected : false,
      localDb:
        coverage.status === "fulfilled"
          ? coverage.value.prices.symbol_count > 0 && coverage.value.prices.symbols_with_errors.length === 0
          : false,
      ibkr: account.status === "fulfilled" ? account.value.connected : false,
      ibkrAccountId: account.status === "fulfilled" ? account.value.account_id : null,
    });
  }, []);

  const startNdu = useCallback(async () => {
    setNduStarting(true);
    try {
      await apiPost<{ ok: boolean }>("/data-status/ndu/start", {});
      await refreshConnections();
    } catch {
      // Ignore -- the status dot will stay red and the button can be retried.
    } finally {
      setNduStarting(false);
    }
  }, [refreshConnections]);

  useEffect(() => {
    // Defer the first fetch off the effect body (set-state-in-effect lint) -- always fetch
    // once on mount/dependency change, then poll only when autoRefresh is on, and only while
    // the tab is visible (a hidden tab shouldn't keep hammering the API / IBKR every 20s).
    const first = setTimeout(() => {
      void refreshConnections();
    }, 0);
    if (!autoRefresh) return () => clearTimeout(first);
    const onVisible = () => {
      if (document.visibilityState === "visible") void refreshConnections();
    };
    document.addEventListener("visibilitychange", onVisible);
    const t = setInterval(() => {
      if (document.visibilityState === "visible") void refreshConnections();
    }, NAV_STATUS_REFRESH_MS);
    return () => {
      clearTimeout(first);
      clearInterval(t);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [autoRefresh, refreshConnections]);

  const toggleAutoRefresh = () => {
    setAutoRefresh((prev) => {
      const next = !prev;
      window.localStorage.setItem(AUTO_REFRESH_STORAGE_KEY, String(next));
      return next;
    });
  };

  return (
    <div className="app-shell flex h-screen w-full overflow-hidden" style={{ background: "var(--plane)" }}>
      <aside
        className="flex w-48 shrink-0 flex-col border-r"
        style={{ borderColor: "var(--border)" }}
      >
        <div
          className="flex h-9 items-center border-b px-3"
          style={{ borderColor: "var(--border)" }}
        >
          <span className="text-sm font-bold tracking-tight">HEIMDALL</span>
        </div>
        <nav className="flex-1 overflow-y-auto py-2">
          {SECTIONS.map((section) => (
            <div key={section.heading} className="mb-4">
              <div className="panel-label px-3 pb-1.5">{section.heading}</div>
              {section.items.map((item) => {
                const active = pathname === item.href;
                return (
                    <Link
                      key={item.href}
                      href={item.href}
                      className="block px-3 py-1.5 text-[12.5px] transition-colors"
                      style={{
                        color: active ? "var(--text-primary)" : "var(--text-secondary)",
                        background: active ? "var(--panel-raised)" : "transparent",
                        borderLeft: active
                          ? "2px solid var(--series-1)"
                          : "2px solid transparent",
                      }}
                    >
                      {item.label}
                    </Link>
                  );
                })}
            </div>
          ))}
        </nav>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <header
          className="flex h-9 shrink-0 items-center justify-between border-b px-4"
          style={{ borderColor: "var(--border)" }}
        >
          <div className="flex items-center gap-3 text-[11px]" style={{ color: "var(--text-muted)" }}>
            <StatusDot label="NDU" ok={conn.ndu} />
            {conn.ndu === false && (
              <button
                onClick={startNdu}
                disabled={nduStarting}
                className="rounded px-1.5 py-0.5 transition-colors disabled:opacity-50"
                style={{ background: "var(--panel-raised)", color: "var(--series-1)" }}
                title="Ask Heimdall to launch the Norgate Data Updater"
              >
                {nduStarting ? "Starting NDU…" : "Start NDU"}
              </button>
            )}
            <StatusDot label="IB GATEWAY" ok={conn.ibkr} detail={conn.ibkr ? conn.ibkrAccountId : null} />
            <StatusDot label="LOCAL DB" ok={conn.localDb} />
            <button
              onClick={refreshConnections}
              className="transition-colors hover:underline"
              style={{ color: "var(--series-1)" }}
            >
              Refresh
            </button>
            <label className="flex items-center gap-1 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={autoRefresh}
                onChange={toggleAutoRefresh}
                className="h-3 w-3"
              />
              Auto-refresh
            </label>
          </div>
          <div className="tabular text-[11px]" style={{ color: "var(--text-muted)" }}>
            {now
              ? now.toLocaleString("en-US", {
                  weekday: "short",
                  year: "numeric",
                  month: "short",
                  day: "2-digit",
                  hour: "2-digit",
                  minute: "2-digit",
                  second: "2-digit",
                })
              : "—"}
          </div>
        </header>
        <main className="flex-1 overflow-y-auto p-6">{children}</main>
      </div>
    </div>
  );
}
