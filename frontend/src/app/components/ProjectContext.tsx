"use client";

import { useRouter } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { apiDelete, apiGet, apiPost, apiPut } from "@/lib/api";
import { autoSplitDates, validateDateSplits, type DateSplits } from "@/lib/dateSplits";

export type ProjectStepId = "research" | "strategy" | "portfolio" | "risk" | "live";
export type SplitStage = "train" | "validation" | "oos";
export type ProjectStatus = "building" | "frozen" | "deployed";

export type Project = {
  id: string;
  name: string;
  description: string;
  current_step: ProjectStepId;
  start: string | null;
  end: string | null;
  splits: DateSplits;
  universe_index: string | null;
  benchmark_symbol: string;
  notebook_ids: string[];
  strategy_ids: string[];
  portfolio_ids: string[];
  notes: string;
  status: ProjectStatus;
  frozen_at: string | null;
  deployed_at: string | null;
  deployment: Record<string, unknown>;
  oos_evaluated: boolean;
  oos_evaluated_at: string | null;
  oos_evaluation_run_id: string | null;
  oos_evaluation_kind: string | null;
  oos_evaluation_name: string | null;
  oos_evaluation_summary: Record<string, number>;
  created_at: string;
  updated_at: string;
};

export type ProjectStep = {
  id: ProjectStepId;
  number: string;
  label: string;
  href: string;
  description: string;
};

export const PROJECT_STEPS: ProjectStep[] = [
  {
    id: "research",
    number: "01",
    label: "Research",
    href: "/research",
    description: "Explore Norgate data, point-in-time indices and save the research notebook.",
  },
  {
    id: "strategy",
    number: "02",
    label: "Strategy",
    href: "/strategies",
    description: "Turn the research idea into a ledger-backed strategy and run its backtest.",
  },
  {
    id: "portfolio",
    number: "03",
    label: "Portfolio & Layers",
    href: "/portfolio",
    description: "Blend project strategies into sleeves and define alpha/beta layers.",
  },
  {
    id: "risk",
    number: "04",
    label: "Risk & Optimization",
    href: "/risk",
    description: "Optimize sleeve allocations, review risk and test the final blend.",
  },
  {
    id: "live",
    number: "05",
    label: "Live Paper",
    href: "/live",
    description: "Preview and reconcile the project portfolio against the IBKR paper account.",
  },
];

export type ProjectPatch = Partial<
  Pick<
    Project,
    | "name"
    | "description"
    | "current_step"
    | "universe_index"
    | "benchmark_symbol"
    | "notebook_ids"
    | "strategy_ids"
    | "portfolio_ids"
    | "notes"
  >
>;

export type NewProjectInput = {
  name: string;
  description?: string;
  start?: string | null;
  end?: string | null;
  splits?: DateSplits;
  universe_index?: string | null;
  benchmark_symbol?: string;
  notes?: string;
};

export type LinkKind = "notebook_ids" | "strategy_ids" | "portfolio_ids";

type ProjectContextValue = {
  projects: Project[];
  activeProject: Project | null;
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
  selectProject: (projectId: string | null) => void;
  createProject: (input: NewProjectInput) => Promise<Project>;
  updateProject: (patch: ProjectPatch) => Promise<Project | null>;
  deleteProject: (projectId: string) => Promise<void>;
  linkArtifact: (kind: LinkKind, artifactId: string) => Promise<Project | null>;
  unlinkArtifact: (kind: LinkKind, artifactId: string) => Promise<Project | null>;
  freezeProject: (projectId: string) => Promise<Project>;
  deployProject: (projectId: string) => Promise<Project>;
  openNewProject: () => void;
  closeNewProject: () => void;
};

const ACTIVE_PROJECT_KEY = "heimdall.activeProjectId";

const ProjectContext = createContext<ProjectContextValue | null>(null);

function ProjectCreateDialog({
  onClose,
}: {
  onClose: () => void;
}) {
  const router = useRouter();
  const { createProject } = useProjects();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [universeIndex, setUniverseIndex] = useState("S&P TSX 60");
  const [benchmark, setBenchmark] = useState("SPY");
  const initialSplits = autoSplitDates("2025-06-02", "2026-12-15") as DateSplits;
  const [trainStart, setTrainStart] = useState(initialSplits.train.start);
  const [trainEnd, setTrainEnd] = useState(initialSplits.train.end);
  const [valStart, setValStart] = useState(initialSplits.validation.start);
  const [valEnd, setValEnd] = useState(initialSplits.validation.end);
  const [oosStart, setOosStart] = useState(initialSplits.oos.start);
  const [oosEnd, setOosEnd] = useState(initialSplits.oos.end);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const splits: DateSplits = {
    train: { start: trainStart, end: trainEnd },
    validation: { start: valStart, end: valEnd },
    oos: { start: oosStart, end: oosEnd },
  };
  const autoSplit = () => {
    const next = autoSplitDates(trainStart, oosEnd);
    if (!next) {
      setError("Need a valid overall span (Train start to OOS end, at least 3 days).");
      return;
    }
    setTrainEnd(next.train.end);
    setValStart(next.validation.start);
    setValEnd(next.validation.end);
    setOosStart(next.oos.start);
    setOosEnd(next.oos.end);
    setError(null);
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) {
      setError("Give the project a name.");
      return;
    }
    const splitErr = validateDateSplits(splits);
    if (splitErr) {
      setError(splitErr);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await createProject({
        name: name.trim(),
        description: description.trim(),
        splits,
        start: splits.train.start,
        end: splits.oos.end,
        universe_index: universeIndex.trim() || null,
        benchmark_symbol: benchmark.trim() || "SPY",
      });
      onClose();
      router.push("/");
    } catch (err) {
      setError(String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      style={{ background: "rgba(0, 0, 0, 0.62)" }}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <form
        onSubmit={(e) => void submit(e)}
        className="panel w-full max-w-lg p-4"
        style={{ background: "var(--panel)" }}
      >
        <div className="mb-3 flex items-start justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold tracking-tight">New project</h2>
            <p className="mt-0.5 text-[11px]" style={{ color: "var(--text-muted)" }}>
              One thread from research notebook to strategy, portfolio, risk and paper trading.
            </p>
          </div>
          <button
            type="button"
            className="text-[11px]"
            style={{ color: "var(--text-muted)" }}
            onClick={onClose}
          >
            Close
          </button>
        </div>
        <div className="flex flex-col gap-3">
          <label className="block">
            <span className="panel-label mb-1 block">Project name</span>
            <input
              className="input"
              autoFocus
              placeholder="e.g. TSX Momentum Study"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label className="block">
            <span className="panel-label mb-1 block">Objective / description</span>
            <textarea
              className="input min-h-16"
              placeholder="What are we researching or testing?"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="panel-label mb-1 block">Index universe</span>
              <input
                className="input"
                placeholder="e.g. S&P TSX 60"
                value={universeIndex}
                onChange={(e) => setUniverseIndex(e.target.value)}
              />
            </label>
            <label className="block">
              <span className="panel-label mb-1 block">Benchmark symbol</span>
              <input
                className="input"
                placeholder="SPY or $SPTSX60TR.ca"
                value={benchmark}
                onChange={(e) => setBenchmark(e.target.value)}
              />
            </label>
            <div className="md:col-span-2 flex items-center justify-between gap-2 pt-1">
              <span className="panel-label">Dates — locked after creation</span>
              <button
                type="button"
                className="rounded px-2 py-1 text-[10.5px]"
                style={{ background: "var(--panel-raised)", color: "var(--series-1)" }}
                onClick={autoSplit}
              >
                Auto-split 60 / 20 / 20
              </button>
            </div>
            {[
              { title: "Train", s: trainStart, e: trainEnd, setS: setTrainStart, setE: setTrainEnd },
              { title: "Validation", s: valStart, e: valEnd, setS: setValStart, setE: setValEnd },
              { title: "OOS test (one-time)", s: oosStart, e: oosEnd, setS: setOosStart, setE: setOosEnd },
            ].map((w) => (
              <div key={w.title} className="rounded border p-2 md:col-span-2" style={{ borderColor: "var(--border)" }}>
                <div className="mb-1 text-[10.5px] font-semibold">{w.title}</div>
                <div className="grid grid-cols-2 gap-2">
                  <input type="date" className="input" value={w.s} onChange={(e) => w.setS(e.target.value)} aria-label={`${w.title} start`} />
                  <input type="date" className="input" value={w.e} onChange={(e) => w.setE(e.target.value)} aria-label={`${w.title} end`} />
                </div>
              </div>
            ))}
          </div>
          <p className="text-[10.5px] leading-snug" style={{ color: "var(--text-muted)" }}>
            Train fits models, Validation compares variants, and OOS is a one-time test only
            unlocked after the layered project is frozen. Once created, dates cannot be changed.
          </p>
          {error && <p className="text-[11.5px]" style={{ color: "var(--status-critical)" }}>{error}</p>}
          <div className="flex items-center justify-end gap-2 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <button type="button" className="rounded px-3 py-1 text-[11.5px]" style={{ background: "var(--panel-raised)" }} onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="btn-primary" disabled={saving}>
              {saving ? "Creating…" : "Create project"}
            </button>
          </div>
        </div>
      </form>
    </div>
  );
}

export function ProjectProvider({ children }: { children: ReactNode }) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [activeProjectId, setActiveProjectId] = useState<string | null>(() => {
    if (typeof window === "undefined") return null;
    try {
      return window.localStorage.getItem(ACTIVE_PROJECT_KEY);
    } catch {
      return null;
    }
  });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [newProjectOpen, setNewProjectOpen] = useState(false);

  const selectProject = useCallback((projectId: string | null) => {
    setActiveProjectId(projectId);
  }, []);

  useEffect(() => {
    let cancelled = false;
    apiGet<Project[]>("/projects")
      .then((list) => {
        if (cancelled) return;
        setProjects(list);
        setActiveProjectId((prev) => {
          if (prev && list.some((p) => p.id === prev)) return prev;
          const sorted = [...list].sort((a, b) =>
            String(b.updated_at || "").localeCompare(String(a.updated_at || ""))
          );
          return sorted[0]?.id ?? null;
        });
        setError(null);
      })
      .catch((e) => {
        if (!cancelled) setError(String(e));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (typeof window === "undefined") return;
    try {
      if (activeProjectId) window.localStorage.setItem(ACTIVE_PROJECT_KEY, activeProjectId);
      else window.localStorage.removeItem(ACTIVE_PROJECT_KEY);
    } catch {
      // localStorage can be unavailable in private contexts; the in-memory selection still works.
    }
  }, [activeProjectId]);

  const activeProject = useMemo(
    () => projects.find((p) => p.id === activeProjectId) ?? null,
    [projects, activeProjectId]
  );

  const refresh = useCallback(async () => {
    try {
      const list = await apiGet<Project[]>("/projects");
      setProjects(list);
      setActiveProjectId((prev) => (prev && list.some((p) => p.id === prev) ? prev : list[0]?.id ?? null));
      setError(null);
    } catch (e) {
      setError(String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  const createProject = useCallback(async (input: NewProjectInput): Promise<Project> => {
    const payload: Record<string, unknown> = {
      name: input.name,
      description: input.description ?? "",
      universe_index: input.universe_index ?? null,
      benchmark_symbol: input.benchmark_symbol || "SPY",
      notes: input.notes ?? "",
    };
    if (input.splits) payload.splits = input.splits;
    if (input.start) payload.start = input.start;
    if (input.end) payload.end = input.end;
    const created = await apiPost<Project>("/projects", payload);
    setProjects((prev) => [...prev, created]);
    setActiveProjectId(created.id);
    return created;
  }, []);

  const updateProject = useCallback(
    async (patch: ProjectPatch): Promise<Project | null> => {
      if (!activeProjectId) return null;
      const active = projects.find((p) => p.id === activeProjectId);
      if (active && active.status !== "building") {
        throw new Error("Project is frozen and immutable.");
      }
      const updated = await apiPut<Project>(`/projects/${activeProjectId}`, patch);
      setProjects((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
      return updated;
    },
    [activeProjectId, projects]
  );

  const deleteProject = useCallback(
    async (projectId: string): Promise<void> => {
      await apiDelete(`/projects/${projectId}`);
      const remaining = projects.filter((p) => p.id !== projectId);
      setProjects(remaining);
      if (activeProjectId === projectId) {
        setActiveProjectId(remaining[0]?.id ?? null);
      }
    },
    [activeProjectId, projects]
  );

  const linkArtifact = useCallback(
    async (kind: LinkKind, artifactId: string): Promise<Project | null> => {
      if (!activeProjectId || !artifactId) return null;
      const current = projects.find((p) => p.id === activeProjectId);
      if (!current) return null;
      const existing = current[kind] ?? [];
      if (existing.includes(artifactId)) return current;
      await updateProject({ [kind]: [...existing, artifactId] } as ProjectPatch);
      return projects.find((p) => p.id === activeProjectId) ?? current;
    },
    [activeProjectId, projects, updateProject]
  );

  const unlinkArtifact = useCallback(
    async (kind: LinkKind, artifactId: string): Promise<Project | null> => {
      if (!activeProjectId) return null;
      const current = projects.find((p) => p.id === activeProjectId);
      if (!current) return null;
      const existing = current[kind] ?? [];
      if (!existing.includes(artifactId)) return current;
      await updateProject({ [kind]: existing.filter((id) => id !== artifactId) } as ProjectPatch);
      return projects.find((p) => p.id === activeProjectId) ?? current;
    },
    [activeProjectId, projects, updateProject]
  );

  const freezeProject = useCallback(async (projectId: string): Promise<Project> => {
    const updated = await apiPost<Project>(`/projects/${projectId}/freeze`, {});
    setProjects((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
    return updated;
  }, []);

  const deployProject = useCallback(async (projectId: string): Promise<Project> => {
    const updated = await apiPost<Project>(`/projects/${projectId}/deploy`, {});
    setProjects((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
    return updated;
  }, []);

  const openNewProject = useCallback(() => setNewProjectOpen(true), []);
  const closeNewProject = useCallback(() => setNewProjectOpen(false), []);

  const value = useMemo<ProjectContextValue>(
    () => ({
      projects,
      activeProject,
      loading,
      error,
      refresh,
      selectProject,
      createProject,
      updateProject,
      deleteProject,
      linkArtifact,
      unlinkArtifact,
      freezeProject,
      deployProject,
      openNewProject,
      closeNewProject,
    }),
    [
      projects,
      activeProject,
      loading,
      error,
      refresh,
      selectProject,
      createProject,
      updateProject,
      deleteProject,
      linkArtifact,
      unlinkArtifact,
      freezeProject,
      deployProject,
      openNewProject,
      closeNewProject,
    ]
  );

  return (
    <ProjectContext.Provider value={value}>
      {children}
      {newProjectOpen && <ProjectCreateDialog onClose={closeNewProject} />}
    </ProjectContext.Provider>
  );
}

export function useProjects(): ProjectContextValue {
  const ctx = useContext(ProjectContext);
  if (!ctx) throw new Error("useProjects must be used inside <ProjectProvider>");
  return ctx;
}
