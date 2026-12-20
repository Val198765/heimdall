"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { apiGet, apiPost } from "@/lib/api";
import { PROJECT_STEPS, useProjects, type Project } from "./ProjectContext";

const NAV_STATUS_REFRESH_MS = 20_000;
const AUTO_REFRESH_STORAGE_KEY = "heimdall.autoRefreshConnections";

type DataStatusResponse = { ndu_connected: boolean };
type AccountResponse = { connected: boolean; account_id: string | null };

type ConnectionState = {
  ndu: boolean | null;
  ibkr: boolean | null;
  ibkrAccountId: string | null;
};

const EMPTY_STATE: ConnectionState = { ndu: null, ibkr: null, ibkrAccountId: null };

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

function stepArtifactCount(project: Project | null, stepId: string): number | null {
  if (!project) return null;
  if (stepId === "research") return project.notebook_ids.length;
  if (stepId === "strategy") return project.strategy_ids.length;
  if (stepId === "portfolio") return project.portfolio_ids.length;
  return null;
}

export function NavShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const {
    projects,
    activeProject,
    loading: projectsLoading,
    selectProject,
    updateProject,
    openNewProject,
  } = useProjects();
  const [now, setNow] = useState<Date | null>(null);
  const [conn, setConn] = useState<ConnectionState>(EMPTY_STATE);
  const [nduStarting, setNduStarting] = useState(false);
  const [nduMessage, setNduMessage] = useState<string | null>(null);
  const [autoRefresh, setAutoRefresh] = useState<boolean>(() => {
    if (typeof window === "undefined") return false;
    const stored = window.localStorage.getItem(AUTO_REFRESH_STORAGE_KEY);
    return stored === null ? false : stored === "true";
  });

  const orderedProjects = useMemo(
    () =>
      [...projects].sort((a, b) =>
        String(b.updated_at || "").localeCompare(String(a.updated_at || ""))
      ),
    [projects]
  );

  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(t);
  }, []);

  const refreshConnections = useCallback(async () => {
    const [ndu, account] = await Promise.allSettled([
      apiGet<DataStatusResponse>("/data-status"),
      apiGet<AccountResponse>("/live/account"),
    ]);
    setConn({
      ndu: ndu.status === "fulfilled" ? ndu.value.ndu_connected : false,
      ibkr: account.status === "fulfilled" ? account.value.connected : false,
      ibkrAccountId: account.status === "fulfilled" ? account.value.account_id : null,
    });
  }, []);

  const startNdu = useCallback(async () => {
    setNduStarting(true);
    setNduMessage(null);
    try {
      const res = await apiPost<{ ok: boolean; connected: boolean; message: string }>(
        "/data-status/ndu/start",
        {},
      );
      if (!res.ok) setNduMessage(res.message);
      await refreshConnections();
    } catch (e) {
      setNduMessage(`Backend error: ${String(e)} — is the API running on :8010?`);
    } finally {
      setNduStarting(false);
    }
  }, [refreshConnections]);

  useEffect(() => {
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

  const pathStep = useMemo(
    () => PROJECT_STEPS.find((step) => step.href === pathname)?.id ?? null,
    [pathname]
  );
  const activeProjectId = activeProject?.id ?? null;
  const activeProjectStep = activeProject?.current_step ?? null;
  const activeProjectStatus = activeProject?.status ?? null;

  // Keep the project's saved workflow stage aligned with the page being visited (editable
  // projects only; frozen/deployed projects are immutable).
  useEffect(() => {
    if (!pathStep || !activeProjectId || activeProjectStep === pathStep) return;
    if (activeProjectStatus !== "building") return;
    const timer = setTimeout(() => {
      void updateProject({ current_step: pathStep }).catch(() => {});
    }, 0);
    return () => clearTimeout(timer);
  }, [pathStep, activeProjectId, activeProjectStep, activeProjectStatus, updateProject]);

  const toggleAutoRefresh = () => {
    setAutoRefresh((prev) => {
      const next = !prev;
      window.localStorage.setItem(AUTO_REFRESH_STORAGE_KEY, String(next));
      return next;
    });
  };

  const navLinkStyle = (active: boolean) => ({
    color: active ? "var(--text-primary)" : "var(--text-secondary)",
    background: active ? "var(--panel-raised)" : "transparent",
    borderLeft: active ? "2px solid var(--series-1)" : "2px solid transparent",
  });

  return (
    <div className="app-shell flex h-screen w-full overflow-hidden" style={{ background: "var(--plane)" }}>
      <aside
        className="flex w-52 shrink-0 flex-col border-r"
        style={{ borderColor: "var(--border)" }}
      >
        <div
          className="flex h-9 items-center border-b px-3"
          style={{ borderColor: "var(--border)" }}
        >
          <span className="text-sm font-bold tracking-tight">HEIMDALL</span>
        </div>

        <div className="border-b px-3 py-3" style={{ borderColor: "var(--border)" }}>
          <div className="panel-label mb-1.5">Project</div>
          <select
            className="input text-[11.5px]"
            value={activeProject?.id ?? ""}
            disabled={projectsLoading}
            onChange={(e) => selectProject(e.target.value || null)}
            aria-label="Active project"
          >
            {orderedProjects.length === 0 && <option value="">No projects yet</option>}
            {orderedProjects.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
          </select>
          <button
            onClick={openNewProject}
            className="mt-1.5 w-full rounded px-2 py-1 text-[11px]"
            style={{ background: "var(--panel-raised)", color: "var(--series-1)" }}
          >
            + New project
          </button>
        </div>

        <nav className="flex-1 overflow-y-auto py-2">
          <div className="mb-2">
            <Link
              href="/"
              className="block px-3 py-1.5 text-[12.5px] transition-colors"
              style={navLinkStyle(pathname === "/")}
            >
              Project Home
            </Link>
          </div>
          <div className="mb-4">
            <div className="panel-label px-3 pb-1.5">Workflow</div>
            {PROJECT_STEPS.map((step) => {
              const active = pathname === step.href;
              const count = stepArtifactCount(activeProject, step.id);
              const complete = count !== null && count > 0;
              return (
                <Link
                  key={step.id}
                  href={step.href}
                  className="flex items-center gap-2 px-3 py-1.5 text-[12.5px] transition-colors"
                  style={navLinkStyle(active)}
                  title={step.description}
                >
                  <span
                    className="tabular flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-[9px]"
                    style={{
                      background: complete ? "rgba(12, 163, 12, 0.16)" : "var(--panel-raised)",
                      color: active
                        ? "var(--series-1)"
                        : complete
                          ? "var(--status-good)"
                          : "var(--text-muted)",
                    }}
                  >
                    {complete ? "✓" : step.number}
                  </span>
                  <span className="min-w-0 flex-1 truncate">{step.label}</span>
                  {complete && count !== null && count > 1 && (
                    <span className="tabular text-[9.5px]" style={{ color: "var(--text-muted)" }}>
                      {count}
                    </span>
                  )}
                </Link>
              );
            })}
          </div>
          <div className="mb-4">
            <div className="panel-label px-3 pb-1.5">System</div>
            {process.env.NEXT_PUBLIC_AGENT_ENABLED === "true" && (
              <Link
                href="/assistant"
                className="block px-3 py-1.5 text-[12.5px] transition-colors"
                style={navLinkStyle(pathname === "/assistant")}
              >
                Assistant
              </Link>
            )}
            <Link
              href="/guides"
              className="block px-3 py-1.5 text-[12.5px] transition-colors"
              style={navLinkStyle(pathname === "/guides")}
            >
              Guides
            </Link>
            <Link
              href="/guides/examples"
              className="block px-3 py-1.5 text-[12.5px] transition-colors"
              style={navLinkStyle(pathname === "/guides/examples")}
            >
              Functions &amp; Examples
            </Link>
            <Link
              href="/guides/api"
              className="block px-3 py-1.5 text-[12.5px] transition-colors"
              style={navLinkStyle(pathname === "/guides/api")}
            >
              API &amp; Examples
            </Link>
            <Link
              href="/settings"
              className="block px-3 py-1.5 text-[12.5px] transition-colors"
              style={navLinkStyle(pathname === "/settings")}
            >
              Settings
            </Link>
          </div>
        </nav>
        {activeProject && (
          <div className="border-t px-3 py-2.5 text-[10.5px]" style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}>
            <div className="truncate" title={activeProject.description || activeProject.name}>
              {activeProject.description || "No project objective yet"}
            </div>
          </div>
        )}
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
            {nduMessage && (
              <span className="max-w-72 truncate text-[10.5px]" style={{ color: "var(--status-critical)" }} title={nduMessage}>
                {nduMessage}
              </span>
            )}
            <StatusDot label="IB GATEWAY" ok={conn.ibkr} detail={conn.ibkr ? conn.ibkrAccountId : null} />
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
          <div className="flex items-center gap-3 text-[11px]" style={{ color: "var(--text-muted)" }}>
            {activeProject && (
              <span className="max-w-56 truncate" title={activeProject.name}>
                Project · {activeProject.name}
              </span>
            )}
            <span className="tabular">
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
            </span>
          </div>
        </header>
        <main className="flex-1 overflow-y-auto p-6">{children}</main>
      </div>
    </div>
  );
}
