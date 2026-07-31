"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

const SECTIONS = [
  {
    heading: "Research",
    items: [
      { href: "/", label: "Overview" },
      { href: "/strategies", label: "Strategy Console" },
      { href: "/portfolio", label: "Portfolio Builder" },
      { href: "/risk", label: "Risk & Optimization" },
    ],
  },
  {
    heading: "Execution",
    items: [{ href: "/live", label: "Live Trading" }],
  },
  {
    heading: "System",
    items: [{ href: "/settings", label: "Settings" }],
  },
];

export function NavShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [now, setNow] = useState<Date | null>(null);

  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(t);
  }, []);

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
            <span className="flex items-center gap-1.5">
              <span
                className="h-1.5 w-1.5 rounded-full"
                style={{ background: "var(--status-good)" }}
              />
              LIVE FEED: NORGATE
            </span>
            <span>MODE: BACKTEST</span>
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
