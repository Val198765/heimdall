"use client";

import { useEffect, useMemo, useState } from "react";
import { apiDelete, apiGet, apiPost } from "@/lib/api";
import { DEFAULT_PROJECT_END, DEFAULT_PROJECT_START, autoSplitDates } from "@/lib/dateSplits";
import type { NotebookSummary } from "@/lib/libraryTypes";
import { CodeEditor } from "../components/CodeEditor";
import { MultiSeriesChart, type NamedSeries } from "../components/MultiSeriesChart";
import { useProjects } from "../components/ProjectContext";

/* ---------------------------------------------------------------------------------------------
 * Types
 * ------------------------------------------------------------------------------------------- */
type SearchSecurity = {
  symbol: string;
  name: string;
  database: string;
  asset_class: string;
  delisted: boolean;
};
type SearchIndex = { name: string; kind: string };
type SearchResponse = { securities: SearchSecurity[]; indices: SearchIndex[] };

type RecentBar = {
  date: string;
  open?: number | null;
  high?: number | null;
  low?: number | null;
  close?: number | null;
  adj_close?: number | null;
  volume?: number | null;
  dividend?: number | null;
};
type SymbolSnapshot = {
  symbol: string;
  name: string;
  asset_class: string;
  currency: string;
  exchange: string;
  domicile: string;
  is_continuous: boolean;
  point_value: number;
  tick_size: number;
  initial_margin: number;
  summary: {
    last_price: number;
    last_date: string;
    change_1d: number | null;
    return_30d: number | null;
    return_252d: number | null;
    annualized_vol_60d: number | null;
    avg_volume_30d: number | null;
    high_52w: number | null;
    low_52w: number | null;
    dividend_count: number;
    last_dividend: number | null;
    rows: number;
    first_date: string;
    last_bar_date: string;
  };
  chart: { dates: string[]; close: (number | null)[]; adj_close: (number | null)[]; volume: (number | null)[] };
  recent_bars: RecentBar[];
  dividends: { date: string; amount: number }[];
  splits: { date: string; factor: number }[];
};

type IndexMember = { symbol: string; name: string; date?: string };
type IndexDetails = {
  name: string;
  as_of: string;
  members: IndexMember[];
  member_count: number;
  current_members: IndexMember[];
  current_member_count: number;
  changes: {
    start: string;
    end: string;
    added: IndexMember[];
    removed: IndexMember[];
    added_count: number;
    removed_count: number;
  } | null;
  roster_count: number;
};

type ChartSpec = {
  title?: string;
  series: { name: string; points: { date: string; value: number }[] }[];
};
type TableSpec = { columns: string[]; rows: unknown[][]; row_count: number };
type ExecuteResponse = {
  ok: boolean;
  stdout: string;
  error: string | null;
  result_type: string;
  result: unknown;
  chart?: ChartSpec;
  table?: TableSpec;
  truncated?: boolean;
};
type NotebookCell = {
  id: string;
  cell_type: "code" | "markdown";
  source: string;
  outputs?: ExecuteResponse | null;
};
type Notebook = {
  id?: string;
  title: string;
  cells: NotebookCell[];
  updated_at?: string;
};
const CHART_COLORS = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)", "var(--series-5)"];

const newId = () => Math.random().toString(36).slice(2, 10);

function buildMlNotebook(project: { universe_index?: string | null; splits?: { train: { start: string; end: string }; validation: { start: string; end: string }; oos: { start: string; end: string } } } | null): Notebook {
  const splits = project?.splits
    ?? autoSplitDates(DEFAULT_PROJECT_START, DEFAULT_PROJECT_END)
    ?? {
      train: { start: DEFAULT_PROJECT_START, end: DEFAULT_PROJECT_START },
      validation: { start: DEFAULT_PROJECT_START, end: DEFAULT_PROJECT_START },
      oos: { start: DEFAULT_PROJECT_START, end: DEFAULT_PROJECT_END },
    };
  const universe = (project?.universe_index || "S&P TSX 60").replaceAll('"', '\\"');
  return {
    title: "AI / ML Research Template",
    cells: [
      {
        id: newId(),
        cell_type: "markdown",
        source:
          "## AI / ML research template\n"
          + "Follow the project's **Train → Validation → OOS** date splits. Fit models only on Train, "
          + "compare variants on Validation; OOS data stays locked everywhere until the project's one-time OOS test is recorded.\n\n"
          + `Current window: Train ${splits.train.start}..${splits.train.end} · Validation ${splits.validation.start}..${splits.validation.end} · OOS ${splits.oos.start}..${splits.oos.end}.\n\n`
          + "`ml` helpers: `ml.build_panel(...)`, `ml.CrossSectionalModel(...)`, `ml.RidgeRegressor(...)`, "
          + "`ml.LogisticClassifier(...)`, `ml.weights_from_scores(...)`. Fitted models can be saved as plain-JSON "
          + "artifacts with `ml.save_model(name, model, metrics=val_metrics)` and loaded read-only in Strategy "
          + "Console / OOS with `ml.load_model(name_or_id)` (the strategy sandbox has no save_model).",
      },
      {
        id: newId(),
        cell_type: "code",
        source:
          `UNIVERSE = "${universe}"\n`
          + `TRAIN_START, TRAIN_END = "${splits.train.start}", "${splits.train.end}"\n`
          + `VAL_START, VAL_END = "${splits.validation.start}", "${splits.validation.end}"\n`
          + `OOS_START, OOS_END = "${splits.oos.start}", "${splits.oos.end}"\n`
          + `members = data.index_members(UNIVERSE)\n`
          + `symbols = list(members["symbol"])[:20]\n`
          + `bars = {s: data.bars(s, start=TRAIN_START, end=VAL_END, adjusted=True) for s in symbols}\n`
          + `print(f"Loaded {len(bars)} symbols; Train {TRAIN_START}..{TRAIN_END} / Val {VAL_START}..{VAL_END}; OOS data is hidden until the one-time OOS test.")`,
      },
      {
        id: newId(),
        cell_type: "code",
        source:
          "panel = ml.build_panel(bars, feature_windows=(5, 21, 63), label_horizon=21)\n"
          + "print(panel.shape, 'features:', ml.feature_columns(panel))\n"
          + "panel.tail()",
      },
      {
        id: newId(),
        cell_type: "code",
        source:
          "model = ml.CrossSectionalModel(ml.RidgeRegressor(alpha=50.0))\n"
          + "model.fit(panel, train_start=TRAIN_START, train_end=TRAIN_END)\n"
          + "train_metrics = model.evaluate(panel, start=TRAIN_START, end=TRAIN_END)\n"
          + "val_metrics = model.evaluate(panel, start=VAL_START, end=VAL_END)\n"
          + "print('Train:', train_metrics)\n"
          + "print('Validation:', val_metrics)",
      },
      {
        id: newId(),
        cell_type: "markdown",
        source:
          "### One-time OOS cell (after freeze)\n"
          + "This cell requests data through the OOS window, so it raises PermissionError while the project is still **building**. "
          + "Freeze the fully layered project first; then run this cell once. OOS is one-time only and cannot be reset.",
      },
      {
        id: newId(),
        cell_type: "code",
        source:
          "# ONE-TIME OOS EVALUATION — only works after the project is frozen; freezes the model plan.\n"
          + "oos_bars = {s: data.bars(s, start=TRAIN_START, end=OOS_END, adjusted=True) for s in symbols}\n"
          + "oos_panel = ml.build_panel(oos_bars, feature_windows=(5, 21, 63), label_horizon=21)\n"
          + "oos_metrics = model.evaluate(oos_panel, start=OOS_START, end=OOS_END)\n"
          + "print('OOS (one-time):', oos_metrics)\n"
          + "model.weights(panel, as_of=VAL_END, top_n=10, gross=1.0)",
      },
    ],
  };
}

const DEFAULT_NOTEBOOK: Notebook = {
  title: "Research Notebook",
  cells: [
    {
      id: newId(),
      cell_type: "markdown",
      source:
        "## Research notebook\nUse Python cells with live Norgate data (nothing is cached to disk).\n\nHelpers: `data.bars(symbol, start=, end=, adjusted=)`, `data.search(q)`, `data.instrument(symbol)`, `data.indices()`, `data.index_members(index, as_of=)`, `data.index_details(...)`, `plot(series, title=)`, and `ml` for AI/ML model training (`ml.build_panel`, `ml.CrossSectionalModel`, `ml.RidgeRegressor`, `ml.LogisticClassifier`). `pd` and `np` are available. Use `start=` / `end=` date strings.",
    },
    {
      id: newId(),
      cell_type: "code",
      source:
        'df = data.bars("RY.ca", start="2025-06-02")\nprint(f"{len(df)} rows; last close {df[\'close\'].iloc[-1]:.2f} CAD")\nplot(df["close"], title="RY.ca close")',
    },
    {
      id: newId(),
      cell_type: "code",
      source:
        'members = data.index_members("S&P TSX 60")\nprint(f"{len(members)} current constituents")\nmembers.head(15)',
    },
  ],
};

function fmtNum(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return v.toLocaleString(undefined, { maximumFractionDigits: digits, minimumFractionDigits: digits });
}
function fmtPct(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${(v * 100).toFixed(digits)}%`;
}
function fmtCompact(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  if (Math.abs(v) >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (Math.abs(v) >= 1e6) return `${(v / 1e6).toFixed(2)}M`;
  if (Math.abs(v) >= 1e3) return `${(v / 1e3).toFixed(1)}K`;
  return v.toFixed(0);
}
function cellValue(v: unknown): string {
  if (v === null || v === undefined) return "—";
  if (typeof v === "number") return fmtNum(v, 4);
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

/* ---------------------------------------------------------------------------------------------
 * Small presentational helpers
 * ------------------------------------------------------------------------------------------- */
function Stat({ label, value, tone }: { label: string; value: string; tone?: "good" | "bad" }) {
  const color = tone === "good" ? "var(--status-good)" : tone === "bad" ? "var(--status-critical)" : undefined;
  return (
    <div className="rounded border px-2.5 py-2" style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}>
      <div className="panel-label">{label}</div>
      <div className="tabular mt-0.5 text-[13px]" style={{ color }}>{value}</div>
    </div>
  );
}

function OutputTable({ table, truncated }: { table: TableSpec; truncated?: boolean }) {
  return (
    <div>
      <div className="max-h-72 overflow-auto">
        <table className="tabular w-full text-[11.5px]">
          <thead>
            <tr style={{ color: "var(--text-muted)" }}>
              {table.columns.map((c, i) => (
                <th key={`${c}-${i}`} className="whitespace-nowrap px-2 py-1 text-left">{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {table.rows.map((row, ri) => (
              <tr key={ri} style={{ borderTop: "1px solid var(--border)" }}>
                {row.map((v, ci) => (
                  <td key={ci} className="whitespace-nowrap px-2 py-0.5">{cellValue(v)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="mt-1 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
        {table.row_count} rows{truncated ? ` (showing first ${table.rows.length})` : ""}
      </div>
    </div>
  );
}

function ChartOutput({ chart, height = 240 }: { chart: ChartSpec; height?: number }) {
  const named: NamedSeries[] = useMemo(
    () =>
      chart.series.map((s, i) => ({
        name: s.name,
        color: CHART_COLORS[i % CHART_COLORS.length],
        points: s.points.map((p) => ({ date: p.date, value: p.value })),
      })),
    [chart],
  );
  if (!named.length) return null;
  return (
    <div>
      {chart.title && <div className="panel-label mb-1">{chart.title}</div>}
      <MultiSeriesChart series={named} height={height} valueFormat="number" />
    </div>
  );
}

function CellOutput({ output }: { output: ExecuteResponse | null | undefined }) {
  if (!output) return null;
  return (
    <div className="mt-2 flex flex-col gap-2 text-[12px]">
      {output.error && (
        <pre className="overflow-x-auto rounded p-2 text-[11.5px]" style={{ background: "rgba(230,103,103,0.1)", color: "var(--status-critical)" }}>
          {output.error}
        </pre>
      )}
      {output.stdout && (
        <pre className="overflow-x-auto rounded p-2 text-[11.5px]" style={{ background: "var(--panel-raised)", color: "var(--text-secondary)" }}>
          {output.stdout}
        </pre>
      )}
      {output.result_type === "chart" && output.chart && <ChartOutput chart={output.chart} />}
      {output.result_type === "table" && output.table && (
        <OutputTable table={output.table} truncated={output.truncated} />
      )}
      {output.result_type === "json" && (
        <pre className="max-h-72 overflow-auto rounded p-2 text-[11.5px]" style={{ background: "var(--panel-raised)", color: "var(--text-secondary)" }}>
          {JSON.stringify(output.result, null, 2)}
        </pre>
      )}
      {(output.result_type === "text" || output.result_type === "value") && output.result !== null && (
        <pre className="overflow-x-auto rounded p-2 text-[11.5px]" style={{ background: "var(--panel-raised)" }}>
          {String(output.result)}
        </pre>
      )}
    </div>
  );
}

/* ---------------------------------------------------------------------------------------------
 * Page
 * ------------------------------------------------------------------------------------------- */
export default function ResearchPage() {
  const { activeProject, projects, loading: projectsLoading, linkArtifact, unlinkArtifact } = useProjects();
  /* Search + explorer */
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SearchResponse | null>(null);
  const [searching, setSearching] = useState(false);
  const [explorerLoading, setExplorerLoading] = useState(false);
  const [explorerError, setExplorerError] = useState<string | null>(null);
  const [symbolData, setSymbolData] = useState<SymbolSnapshot | null>(null);
  const [indexData, setIndexData] = useState<IndexDetails | null>(null);
  const [indexAsOf, setIndexAsOf] = useState("");
  const [indexStart, setIndexStart] = useState("2026-01-02");
  const [indexEnd, setIndexEnd] = useState("2026-12-16");

  /* Notebook */
  const [notebooks, setNotebooks] = useState<NotebookSummary[]>([]);
  const [notebook, setNotebook] = useState<Notebook>(DEFAULT_NOTEBOOK);
  const [saveStatus, setSaveStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [runningCell, setRunningCell] = useState<string | null>(null);
  const [sessionId, setSessionId] = useState(() => newId());

  const refreshNotebooks = () => {
    apiGet<NotebookSummary[]>("/research/notebooks").then(setNotebooks).catch(() => setNotebooks([]));
  };

  const projectId = activeProject?.id ?? null;
  const frozenNotebookIds = new Set(
    projects
      .filter((p) => p.status !== "building")
      .flatMap((p) => p.notebook_ids ?? [])
  );
  const projectLocked = Boolean(
    (activeProject && activeProject.status !== "building") ||
    (notebook.id && frozenNotebookIds.has(notebook.id))
  );
  const oosDataLocked = Boolean(
    activeProject && (activeProject.status === "building" || !activeProject.oos_evaluated)
  );

  useEffect(() => {
    if (projectsLoading) return;
    const timer = setTimeout(() => {
      if (activeProject?.splits) {
        setIndexStart(activeProject.splits.train.start);
        // Until the one-time OOS test is recorded, keep the explorer on or before validation end
        // so OOS data stays hidden in research too.
        setIndexEnd(
          activeProject.status === "building" || !activeProject.oos_evaluated
            ? activeProject.splits.validation.end
            : activeProject.splits.oos.end
        );
      } else {
        if (activeProject?.start) setIndexStart(activeProject.start);
        if (activeProject?.end) setIndexEnd(activeProject.end);
      }
    }, 0);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectsLoading, projectId, activeProject?.status, activeProject?.oos_evaluated]);

  useEffect(() => {
    if (projectsLoading) return;
    let cancelled = false;
    apiGet<NotebookSummary[]>("/research/notebooks")
      .then((list) => {
        if (cancelled) return null;
        setNotebooks(list);
        if (list.length === 0) return null;
        const linkedId = activeProject?.notebook_ids?.find((id) =>
          list.some((nb) => nb.id === id)
        );
        const targetId = linkedId ?? list[0].id;
        return apiGet<Notebook>(`/research/notebooks/${targetId}`).then((nb) => {
          if (!cancelled) setNotebook(nb);
        });
      })
      .catch(() => {
        if (!cancelled) setNotebooks([]);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectsLoading, projectId]);

  /* Debounced search */
  useEffect(() => {
    const q = query.trim();
    if (q.length < 2) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      setSearching(true);
      apiGet<SearchResponse>(`/research/search?q=${encodeURIComponent(q)}&limit=25`)
        .then((res) => {
          if (!cancelled) setResults(res);
        })
        .catch(() => {
          if (!cancelled) setResults(null);
        })
        .finally(() => {
          if (!cancelled) setSearching(false);
        });
    }, 250);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [query]);

  const loadSymbol = async (symbol: string) => {
    setExplorerLoading(true);
    setExplorerError(null);
    setIndexData(null);
    setQuery("");
    setResults(null);
    try {
      const projectParam = activeProject?.id ? `&project_id=${encodeURIComponent(activeProject.id)}` : "";
      const snap = await apiGet<SymbolSnapshot>(`/research/symbols/${encodeURIComponent(symbol)}?limit=500${projectParam}`);
      setSymbolData(snap);
    } catch (e) {
      setSymbolData(null);
      setExplorerError(String(e));
    } finally {
      setExplorerLoading(false);
    }
  };

  const loadIndex = async (name: string, asOf = "", start = indexStart, end = indexEnd) => {
    setExplorerLoading(true);
    setExplorerError(null);
    setSymbolData(null);
    setQuery("");
    setResults(null);
    try {
      const params = new URLSearchParams({ include_changes: start && end ? "true" : "false" });
      if (asOf) params.set("as_of", asOf);
      if (activeProject?.id) params.set("project_id", activeProject.id);
      if (start && end) {
        params.set("start", start);
        params.set("end", end);
      }
      const data = await apiGet<IndexDetails>(`/research/indices/${encodeURIComponent(name)}?${params.toString()}`);
      setIndexData(data);
      setIndexAsOf(asOf);
    } catch (e) {
      setIndexData(null);
      setExplorerError(String(e));
    } finally {
      setExplorerLoading(false);
    }
  };

  /* Notebook actions */
  const updateCell = (cellId: string, patch: Partial<NotebookCell>) => {
    if (projectLocked) return;
    setNotebook((nb) => ({
      ...nb,
      cells: nb.cells.map((c) => (c.id === cellId ? { ...c, ...patch } : c)),
    }));
    setSaveStatus("idle");
  };

  const addCell = (kind: "code" | "markdown", source = "") => {
    if (projectLocked) return;
    setNotebook((nb) => ({
      ...nb,
      cells: [...nb.cells, { id: newId(), cell_type: kind, source }],
    }));
    setSaveStatus("idle");
  };

  const removeCell = (cellId: string) => {
    if (projectLocked) return;
    setNotebook((nb) => ({ ...nb, cells: nb.cells.filter((c) => c.id !== cellId) }));
    setSaveStatus("idle");
  };

  const runCell = async (cellId: string) => {
    if (projectLocked) return;
    const cell = notebook.cells.find((c) => c.id === cellId);
    if (!cell || cell.cell_type !== "code") return;
    setRunningCell(cellId);
    try {
      const res = await apiPost<ExecuteResponse>("/research/execute", {
        code: cell.source,
        session_id: sessionId,
        project_id: activeProject?.id ?? null,
      });
      setNotebook((nb) => ({
        ...nb,
        cells: nb.cells.map((c) => (c.id === cellId ? { ...c, outputs: res } : c)),
      }));
    } catch (e) {
      const res: ExecuteResponse = {
        ok: false, stdout: "", error: String(e), result_type: "none", result: null,
      };
      setNotebook((nb) => ({
        ...nb,
        cells: nb.cells.map((c) => (c.id === cellId ? { ...c, outputs: res } : c)),
      }));
    } finally {
      setRunningCell(null);
      setSaveStatus("idle");
    }
  };

  const runAll = async () => {
    if (projectLocked) return;
    let current = notebook;
    for (const cell of current.cells) {
      if (cell.cell_type !== "code") continue;
      setRunningCell(cell.id);
      try {
        const res = await apiPost<ExecuteResponse>("/research/execute", {
          code: cell.source,
          session_id: sessionId,
          project_id: activeProject?.id ?? null,
        });
        current = {
          ...current,
          cells: current.cells.map((c) => (c.id === cell.id ? { ...c, outputs: res } : c)),
        };
      } catch (e) {
        const res: ExecuteResponse = {
          ok: false, stdout: "", error: String(e), result_type: "none", result: null,
        };
        current = {
          ...current,
          cells: current.cells.map((c) => (c.id === cell.id ? { ...c, outputs: res } : c)),
        };
      }
      setNotebook(current);
    }
    setRunningCell(null);
    setSaveStatus("idle");
  };

  const saveNotebook = async () => {
    if (projectLocked) return;
    setSaveStatus("saving");
    try {
      const stored = await apiPost<Notebook>("/research/notebooks", {
        id: notebook.id ?? null,
        title: notebook.title || "Untitled Notebook",
        cells: notebook.cells,
      });
      setNotebook(stored);
      setSaveStatus("saved");
      if (activeProject && stored.id) {
        try {
          await linkArtifact("notebook_ids", stored.id);
        } catch {
          // Linking to the active project is best-effort; the notebook itself is saved.
        }
      }
      refreshNotebooks();
    } catch {
      setSaveStatus("error");
    }
  };

  const openNotebook = async (id: string) => {
    try {
      const nb = await apiGet<Notebook>(`/research/notebooks/${id}`);
      setNotebook(nb);
      setSessionId(newId());
      setSaveStatus("idle");
    } catch {
      setSaveStatus("error");
    }
  };

  const deleteNotebook = async (id: string) => {
    if (projectLocked) return;
    try {
      await apiDelete(`/research/notebooks/${id}`);
      if (activeProject?.notebook_ids.includes(id)) {
        try {
          await unlinkArtifact("notebook_ids", id);
        } catch {
          // Keep deletion successful even if project link cleanup fails.
        }
      }
      refreshNotebooks();
      if (notebook.id === id) {
        setNotebook({ ...DEFAULT_NOTEBOOK, id: undefined });
        setSessionId(newId());
      }
    } catch {
      setSaveStatus("error");
    }
  };

  const insertCell = (source: string) => {
    addCell("code", source);
  };

  /* Derived explorer chart series */
  const explorerChart: NamedSeries[] = useMemo(() => {
    if (!symbolData) return [];
    const pts = symbolData.chart.dates
      .map((d, i) => ({ date: d, value: symbolData.chart.adj_close[i] ?? symbolData.chart.close[i] }))
      .filter((p): p is { date: string; value: number } => p.value !== null && p.value !== undefined);
    return [{ name: symbolData.symbol, color: "var(--series-1)", points: pts }];
  }, [symbolData]);

  const dropdownOpen = query.trim().length >= 2 && (results !== null || searching);

  return (
    <div className="flex flex-col gap-4">
      {/* Header + global search */}
      <div className="panel relative z-20 p-3">
        <div className="flex flex-wrap items-center gap-3">
          <div>
            <div className="text-[14px] font-semibold">Research Lab</div>
            <div className="text-[11px]" style={{ color: "var(--text-muted)" }}>
              Manual data explorer, point-in-time index inclusions and a Python notebook over live Norgate data
            </div>
          </div>
          <div className="relative min-w-[280px] flex-1">
            <input
              className="input"
              placeholder="Search stocks, ETFs, futures, FX or indices… e.g. RY, Royal Bank, TSX 60, ES"
              value={query}
              onChange={(e) => {
                const v = e.target.value;
                setQuery(v);
                if (v.trim().length < 2) setResults(null);
              }}
            />
            {searching && (
              <span className="absolute right-2 top-2 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                searching…
              </span>
            )}
            {dropdownOpen && results && (
              <div
                className="absolute left-0 right-0 mt-1 max-h-[420px] overflow-y-auto rounded border shadow-lg"
                style={{ background: "var(--panel)", borderColor: "var(--border-strong)" }}
              >
                {results.indices.length > 0 && (
                  <div>
                    <div className="panel-label px-3 pt-2 pb-1">Indices / Watchlists</div>
                    {results.indices.map((idx) => (
                      <button
                        key={idx.name}
                        className="flex w-full items-center justify-between px-3 py-1.5 text-left text-[12px] hover:opacity-80"
                        style={{ background: "transparent" }}
                        onClick={() => void loadIndex(idx.name)}
                      >
                        <span>{idx.name}</span>
                        <span className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>inclusions</span>
                      </button>
                    ))}
                  </div>
                )}
                {results.securities.length > 0 && (
                  <div>
                    <div className="panel-label px-3 pt-2 pb-1">Securities</div>
                    {results.securities.map((s) => (
                      <button
                        key={`${s.database}:${s.symbol}`}
                        className="flex w-full items-baseline gap-2 px-3 py-1.5 text-left text-[12px] hover:opacity-80"
                        style={{ background: "transparent" }}
                        onClick={() => void loadSymbol(s.symbol)}
                      >
                        <span className="tabular w-28 shrink-0" style={{ color: "var(--series-1)" }}>{s.symbol}</span>
                        <span className="min-w-0 flex-1 truncate" style={{ color: "var(--text-secondary)" }}>{s.name}</span>
                        <span className="shrink-0 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                          {s.asset_class}{s.delisted ? " · delisted" : ""}
                        </span>
                      </button>
                    ))}
                  </div>
                )}
                {results.securities.length === 0 && results.indices.length === 0 && (
                  <div className="px-3 py-3 text-[12px]" style={{ color: "var(--text-muted)" }}>
                    No matches.
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
        {explorerError && (
          <div className="mt-2 text-[12px]" style={{ color: "var(--status-critical)" }}>{explorerError}</div>
        )}
      </div>

      {/* Data explorer */}
      {explorerLoading && (
        <div className="panel p-4 text-[12px]" style={{ color: "var(--text-muted)" }}>Loading live Norgate data…</div>
      )}

      {symbolData && !explorerLoading && (
        <section className="panel p-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <div className="flex items-baseline gap-2">
                <span className="tabular text-[15px] font-semibold">{symbolData.symbol}</span>
                <span className="text-[12px]" style={{ color: "var(--text-secondary)" }}>{symbolData.name}</span>
              </div>
              <div className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                {symbolData.asset_class} · {symbolData.exchange || "—"} · {symbolData.currency}
                {symbolData.domicile ? ` · ${symbolData.domicile}` : ""}
                {symbolData.is_continuous ? " · continuous futures (signals only)" : ""}
                {symbolData.asset_class === "future"
                  ? ` · point value ${fmtNum(symbolData.point_value)} · tick ${fmtNum(symbolData.tick_size, 3)} · initial margin ${fmtNum(symbolData.initial_margin)}`
                  : ""}
              </div>
            </div>
            <div className="flex gap-2">
              <button
                className="rounded px-2 py-1 text-[11px]"
                style={{ background: "var(--panel-raised)", color: "var(--series-1)" }}
                disabled={projectLocked}
                title={projectLocked ? "Not allowed: project is frozen — notebooks cannot be edited" : undefined}
                onClick={() => insertCell(`df = data.bars("${symbolData.symbol}", start="2025-06-02")\nprint(df.tail())\nplot(df["adj_close"], title="${symbolData.symbol}")`)}
              >
                + Notebook cell
              </button>
            </div>
          </div>

          <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-8">
            <Stat label="Last" value={fmtNum(symbolData.summary.last_price)} />
            <Stat label="1D" value={fmtPct(symbolData.summary.change_1d)} tone={(symbolData.summary.change_1d ?? 0) >= 0 ? "good" : "bad"} />
            <Stat label="30D" value={fmtPct(symbolData.summary.return_30d)} tone={(symbolData.summary.return_30d ?? 0) >= 0 ? "good" : "bad"} />
            <Stat label="252D" value={fmtPct(symbolData.summary.return_252d)} tone={(symbolData.summary.return_252d ?? 0) >= 0 ? "good" : "bad"} />
            <Stat label="Vol 60D ann." value={fmtPct(symbolData.summary.annualized_vol_60d)} />
            <Stat label="Avg vol 30D" value={fmtCompact(symbolData.summary.avg_volume_30d)} />
            <Stat label="52W range" value={`${fmtNum(symbolData.summary.low_52w)} – ${fmtNum(symbolData.summary.high_52w)}`} />
            <Stat label="Last dividend" value={fmtNum(symbolData.summary.last_dividend, 3)} />
          </div>

          <div className="mt-3">
            <div className="panel-label mb-1">Adjusted close (live Norgate history through {symbolData.summary.last_bar_date})</div>
            <ChartOutput chart={{ title: "", series: [{ name: symbolData.symbol, points: explorerChart[0]?.points ?? [] }] }} height={260} />
          </div>

          <div className="mt-3 grid grid-cols-1 gap-4 xl:grid-cols-2">
            <div>
              <div className="panel-label mb-1">Recent daily bars</div>
              <div className="max-h-64 overflow-auto rounded border" style={{ borderColor: "var(--border)" }}>
                <table className="tabular w-full text-[11px]">
                  <thead style={{ position: "sticky", top: 0, background: "var(--panel)" }}>
                    <tr style={{ color: "var(--text-muted)" }}>
                      {["Date", "Open", "High", "Low", "Close", "Adj Close", "Volume", "Div"].map((c) => (
                        <th key={c} className="px-2 py-1 text-right first:text-left">{c}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {[...symbolData.recent_bars].reverse().map((b) => (
                      <tr key={b.date} style={{ borderTop: "1px solid var(--border)" }}>
                        <td className="px-2 py-0.5">{b.date}</td>
                        <td className="px-2 py-0.5 text-right">{fmtNum(b.open, 2)}</td>
                        <td className="px-2 py-0.5 text-right">{fmtNum(b.high, 2)}</td>
                        <td className="px-2 py-0.5 text-right">{fmtNum(b.low, 2)}</td>
                        <td className="px-2 py-0.5 text-right">{fmtNum(b.close, 2)}</td>
                        <td className="px-2 py-0.5 text-right">{fmtNum(b.adj_close, 2)}</td>
                        <td className="px-2 py-0.5 text-right">{fmtCompact(b.volume)}</td>
                        <td className="px-2 py-0.5 text-right">{b.dividend ? fmtNum(b.dividend, 3) : ""}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
            <div>
              <div className="panel-label mb-1">Dividends & splits</div>
              <div className="max-h-64 overflow-auto rounded border" style={{ borderColor: "var(--border)" }}>
                <table className="tabular w-full text-[11px]">
                  <tbody>
                    {symbolData.dividends.length === 0 && symbolData.splits.length === 0 && (
                      <tr><td className="px-2 py-2" style={{ color: "var(--text-muted)" }}>No dividends or splits in range.</td></tr>
                    )}
                    {symbolData.dividends.map((d) => (
                      <tr key={`div-${d.date}`} style={{ borderBottom: "1px solid var(--border)" }}>
                        <td className="px-2 py-1">{d.date}</td>
                        <td className="px-2 py-1">Dividend</td>
                        <td className="px-2 py-1 text-right">{fmtNum(d.amount, 4)} {symbolData.currency}</td>
                      </tr>
                    ))}
                    {symbolData.splits.map((s) => (
                      <tr key={`split-${s.date}`} style={{ borderBottom: "1px solid var(--border)" }}>
                        <td className="px-2 py-1">{s.date}</td>
                        <td className="px-2 py-1">Split factor</td>
                        <td className="px-2 py-1 text-right">{fmtNum(s.factor, 4)}x</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </section>
      )}

      {indexData && !explorerLoading && (
        <section className="panel p-3">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="text-[15px] font-semibold">{indexData.name}</div>
              <div className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                {indexData.member_count} constituents as of {indexData.as_of} · {indexData.roster_count} ever-members in roster · current watchlist {indexData.current_member_count}
              </div>
            </div>
            <div className="flex flex-wrap items-end gap-2">
              <label className="flex flex-col gap-1 text-[11px]">
                <span style={{ color: "var(--text-muted)" }}>As-of (point-in-time)</span>
                <input type="date" className="input" value={indexAsOf} onChange={(e) => setIndexAsOf(e.target.value)} />
              </label>
              <label className="flex flex-col gap-1 text-[11px]">
                <span style={{ color: "var(--text-muted)" }}>Changes start</span>
                <input type="date" className="input" value={indexStart} onChange={(e) => setIndexStart(e.target.value)} />
              </label>
              <label className="flex flex-col gap-1 text-[11px]">
                <span style={{ color: "var(--text-muted)" }}>Changes end</span>
                <input type="date" className="input" value={indexEnd} onChange={(e) => setIndexEnd(e.target.value)} />
              </label>
              <button
                className="btn-primary"
                onClick={() => void loadIndex(indexData.name, indexAsOf, indexStart, indexEnd)}
              >
                Apply
              </button>
              <button
                className="rounded px-2 py-1 text-[11px]"
                style={{ background: "var(--panel-raised)", color: "var(--series-1)" }}
                disabled={projectLocked}
                title={projectLocked ? "Not allowed: project is frozen — notebooks cannot be edited" : undefined}
                onClick={() => insertCell(`members = data.index_members("${indexData.name}", as_of="${indexData.as_of}")\nprint(len(members))\nmembers`)}
              >
                + Notebook cell
              </button>
            </div>
          </div>

          <div className="mt-3 grid grid-cols-1 gap-4 xl:grid-cols-3">
            <div className="xl:col-span-2">
              <div className="panel-label mb-1">Constituents ({indexData.member_count})</div>
              <div className="max-h-80 overflow-auto rounded border" style={{ borderColor: "var(--border)" }}>
                <table className="tabular w-full text-[11.5px]">
                  <thead style={{ position: "sticky", top: 0, background: "var(--panel)" }}>
                    <tr style={{ color: "var(--text-muted)" }}>
                      <th className="px-2 py-1 text-left">Symbol</th>
                      <th className="px-2 py-1 text-left">Name</th>
                      <th className="px-2 py-1 text-left">Lookup</th>
                    </tr>
                  </thead>
                  <tbody>
                    {indexData.members.map((m) => (
                      <tr key={m.symbol} style={{ borderTop: "1px solid var(--border)" }}>
                        <td className="px-2 py-0.5" style={{ color: "var(--series-1)" }}>{m.symbol}</td>
                        <td className="px-2 py-0.5">{m.name}</td>
                        <td className="px-2 py-0.5">
                          <button className="text-[10.5px] underline" onClick={() => void loadSymbol(m.symbol)}>open data</button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
            <div>
              <div className="panel-label mb-1">
                Membership changes{indexData.changes ? ` (${indexData.changes.start} → ${indexData.changes.end})` : ""}
              </div>
              {indexData.changes ? (
                <div className="flex flex-col gap-3">
                  <div>
                    <div className="text-[11px] font-semibold" style={{ color: "var(--status-good)" }}>
                      Added ({indexData.changes.added_count})
                    </div>
                    <div className="max-h-32 overflow-auto rounded border p-1" style={{ borderColor: "var(--border)" }}>
                      {indexData.changes.added.length === 0 ? (
                        <span className="text-[11px]" style={{ color: "var(--text-muted)" }}>None</span>
                      ) : indexData.changes.added.map((m) => (
                        <button key={m.symbol} className="flex w-full items-baseline gap-1.5 truncate text-left text-[11px] hover:underline" onClick={() => void loadSymbol(m.symbol)}>
                          <span className="tabular shrink-0" style={{ color: "var(--text-muted)" }}>{m.date}</span>
                          <span className="shrink-0">{m.symbol}</span>
                          <span className="truncate" style={{ color: "var(--text-muted)" }}>{m.name}</span>
                        </button>
                      ))}
                    </div>
                  </div>
                  <div>
                    <div className="text-[11px] font-semibold" style={{ color: "var(--status-critical)" }}>
                      Removed ({indexData.changes.removed_count})
                    </div>
                    <div className="max-h-32 overflow-auto rounded border p-1" style={{ borderColor: "var(--border)" }}>
                      {indexData.changes.removed.length === 0 ? (
                        <span className="text-[11px]" style={{ color: "var(--text-muted)" }}>None</span>
                      ) : indexData.changes.removed.map((m) => (
                        <button key={m.symbol} className="flex w-full items-baseline gap-1.5 truncate text-left text-[11px] hover:opacity-80" onClick={() => void loadSymbol(m.symbol)}>
                          <span className="tabular shrink-0" style={{ color: "var(--text-muted)" }}>{m.date}</span>
                          <span className="shrink-0">{m.symbol}</span>
                          <span className="truncate" style={{ color: "var(--text-muted)" }}>{m.name}</span>
                        </button>
                      ))}
                    </div>
                  </div>
                </div>
              ) : (
                <span className="text-[11.5px]" style={{ color: "var(--text-muted)" }}>Select a start/end range to see additions and removals.</span>
              )}
            </div>
          </div>
        </section>
      )}

      {/* Notebook */}
      <section className="panel p-3">
        {projectLocked && (
          <div className="mb-3 rounded border px-3 py-2 text-[11.5px]" style={{ borderColor: "var(--status-warning, #c98500)", color: "var(--text-secondary)" }}>
            <b style={{ color: "var(--status-warning, #c98500)" }}>Notebook is read-only (frozen project).</b>{" "}
            Editing, saving, deleting, adding/removing cells, notebook templates and cell execution are locked forever.
            {oosDataLocked ? " OOS data remains locked in Research until the one-time OOS test is recorded." : ""}
          </div>
        )}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b pb-2" style={{ borderColor: "var(--border)" }}>
          <div className="flex flex-wrap items-center gap-2">
            <span className="panel-label">Notebook</span>
            <input
              className="input w-56"
              value={notebook.title}
              disabled={projectLocked}
              title={projectLocked ? "Locked: project is frozen — notebooks cannot be edited" : undefined}
              onChange={(e) => {
                if (projectLocked) return;
                setNotebook((nb) => ({ ...nb, title: e.target.value }));
                setSaveStatus("idle");
              }}
            />
            <select
              className="input w-44"
              value={notebook.id ?? ""}
              onChange={(e) => { if (e.target.value) void openNotebook(e.target.value); }}
            >
              <option value="">{notebook.id ? "Current" : "Unsaved notebook"}</option>
              {notebooks.map((nb) => (
                <option key={nb.id} value={nb.id}>{nb.title}</option>
              ))}
              {notebook.id && !notebooks.some((nb) => nb.id === notebook.id) && (
                <option value={notebook.id}>{notebook.title}</option>
              )}
            </select>
            <button
              className="rounded px-2 py-1 text-[11px]"
              style={{ background: "var(--panel-raised)" }}
              disabled={projectLocked}
              title={projectLocked ? "Not allowed: project is frozen — notebooks cannot be edited" : undefined}
              onClick={() => { if (projectLocked) return; setNotebook({ ...DEFAULT_NOTEBOOK, cells: DEFAULT_NOTEBOOK.cells.map((c) => ({ ...c, id: newId() })) }); setSessionId(newId()); setSaveStatus("idle"); }}
            >
              New
            </button>
            <button
              className="rounded px-2 py-1 text-[11px]"
              style={{ background: "var(--panel-raised)", color: "var(--series-1)" }}
              disabled={projectLocked}
              title={projectLocked ? "Not allowed: project is frozen — notebooks cannot be edited" : "Create a Train / Validation / OOS ML research notebook using the active project's date splits"}
              onClick={() => {
                if (projectLocked) return;
                setNotebook(buildMlNotebook(activeProject));
                setSessionId(newId());
                setSaveStatus("idle");
              }}
            >
              ML template
            </button>
            <button
              className="btn-primary"
              onClick={() => void saveNotebook()}
              disabled={saveStatus === "saving" || projectLocked}
              title={projectLocked ? "Not allowed: project is frozen — notebooks cannot be edited or saved" : undefined}
            >
              {saveStatus === "saving" ? "Saving…" : saveStatus === "saved" ? "Saved" : saveStatus === "error" ? "Save failed" : "Save"}
            </button>
            <button
              className="rounded px-2 py-1 text-[11px]"
              style={{ background: "var(--panel-raised)", color: "var(--series-1)" }}
              onClick={() => void runAll()}
              disabled={runningCell !== null || projectLocked}
              title={projectLocked ? "Not allowed: project is frozen — notebook execution is locked" : undefined}
            >
              {runningCell ? "Running…" : "Run all"}
            </button>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              className="rounded px-2 py-1 text-[11px]"
              style={{ background: "var(--panel-raised)" }}
              disabled={projectLocked}
              title={projectLocked ? "Not allowed: project is frozen — notebooks cannot be edited" : undefined}
              onClick={() => addCell("code")}
            >
              + Code
            </button>
            <button
              className="rounded px-2 py-1 text-[11px]"
              style={{ background: "var(--panel-raised)" }}
              disabled={projectLocked}
              title={projectLocked ? "Not allowed: project is frozen — notebooks cannot be edited" : undefined}
              onClick={() => addCell("markdown")}
            >
              + Markdown
            </button>
            {notebook.id && (
              <button
                className="rounded px-2 py-1 text-[11px]"
                style={{ background: "var(--panel-raised)", color: "var(--status-critical)" }}
                disabled={projectLocked}
                title={projectLocked ? "Not allowed: project is frozen — notebooks cannot be deleted" : undefined}
                onClick={() => void deleteNotebook(notebook.id as string)}
              >
                Delete
              </button>
            )}
          </div>
        </div>

        <div className="mt-3 flex flex-col gap-3">
          {notebook.cells.map((cell, idx) => (
            <div key={cell.id} className="rounded border" style={{ borderColor: "var(--border)" }}>
              <div className="flex items-center justify-between border-b px-2 py-1" style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}>
                <span className="panel-label">
                  {cell.cell_type === "code" ? `In [${idx + 1}]` : "Markdown"}
                </span>
                <div className="flex items-center gap-2">
                  {cell.cell_type === "code" && (
                    <button
                      className="rounded px-2 py-0.5 text-[11px]"
                      style={{ background: "var(--series-1)", color: "var(--plane)" }}
                      onClick={() => void runCell(cell.id)}
                      disabled={runningCell !== null || projectLocked}
                      title={projectLocked ? "Not allowed: project is frozen — notebook execution is locked" : undefined}
                    >
                      {runningCell === cell.id ? "Running…" : "▶ Run"}
                    </button>
                  )}
                  <button
                    className="text-[11px]"
                    style={{ color: "var(--text-muted)" }}
                    disabled={projectLocked}
                    title={projectLocked ? "Not allowed: project is frozen — notebook cells cannot be removed" : undefined}
                    onClick={() => removeCell(cell.id)}
                  >
                    ✕
                  </button>
                </div>
              </div>
              <div className="p-2">
                {cell.cell_type === "code" ? (
                  <CodeEditor value={cell.source} onChange={(v) => updateCell(cell.id, { source: v })} height={130} readOnly={projectLocked} />
                ) : (
                  <textarea
                    className="input min-h-16 font-mono"
                    value={cell.source}
                    disabled={projectLocked}
                    title={projectLocked ? "Locked: project is frozen — notebook cells cannot be edited" : undefined}
                    onChange={(e) => updateCell(cell.id, { source: e.target.value })}
                  />
                )}
                {cell.cell_type === "code" && <CellOutput output={cell.outputs} />}
              </div>
            </div>
          ))}
          <div className="flex gap-2">
            <button
              className="rounded px-2 py-1 text-[11px]"
              style={{ background: "var(--panel-raised)" }}
              disabled={projectLocked}
              title={projectLocked ? "Not allowed: project is frozen — notebooks cannot be edited" : undefined}
              onClick={() => addCell("code")}
            >
              + Code cell
            </button>
            <button
              className="rounded px-2 py-1 text-[11px]"
              style={{ background: "var(--panel-raised)" }}
              disabled={projectLocked}
              title={projectLocked ? "Not allowed: project is frozen — notebooks cannot be edited" : undefined}
              onClick={() => addCell("markdown")}
            >
              + Markdown cell
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
