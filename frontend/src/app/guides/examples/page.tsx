"use client";

import Link from "next/link";
import { useMemo, useState, type ReactNode } from "react";

/* --------------------------------------------------------------------------------------------
 * Shared navigation & overview helpers
 * ------------------------------------------------------------------------------------------ */

type TocItem = { id: string; label: string };

const TOC: TocItem[] = [
  { id: "functions", label: "Functions & APIs" },
  { id: "examples", label: "Worked examples" },
  { id: "practices", label: "Best practices" },
  { id: "gotchas", label: "Gotchas & limits" },
  { id: "docs", label: "Reference docs" },
];

const QUICK_LINKS: { href: string; label: string }[] = [
  { href: "/research", label: "Research Lab" },
  { href: "/strategies", label: "Strategy Console" },
  { href: "/portfolio", label: "Portfolio & Layers" },
  { href: "/risk", label: "Risk & Optimization" },
  { href: "/live", label: "Live Paper" },
  { href: "/settings", label: "Settings" },
];

const AT_A_GLANCE: { label: string; tone: string; text: string }[] = [
  {
    label: "Research notebook",
    tone: "var(--series-1)",
    text: "pd, np, ml, data, plot — no imports, persistent session kernel, tables capped at 200 rows.",
  },
  {
    label: "Strategy runtime",
    tone: "var(--series-2)",
    text: "pd, np, ml (no save_model) + snapshot.as_of / snapshot.bars; signal N executes at N+1 close.",
  },
  {
    label: "Optimization",
    tone: "var(--series-4)",
    text: "POST /api/accounting/optimize re-solves sleeve weights walk-forward against an ex-ante target TE.",
  },
  {
    label: "OOS gate",
    tone: "var(--status-warning)",
    text: "OOS data stays hidden until the one-time OOS test is recorded; project dates are immutable.",
  },
];

function jumpTo(id: string, onSelect?: (id: string) => void) {
  onSelect?.(id);
  if (typeof document === "undefined") return;
  const el = document.getElementById(id);
  if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
}

function toggleKey(current: Set<string>, key: string, force?: boolean): Set<string> {
  const next = new Set(current);
  const open = force ?? !next.has(key);
  if (open) next.add(key);
  else next.delete(key);
  return next;
}

/* --------------------------------------------------------------------------------------------
 * Function / API reference data
 * ------------------------------------------------------------------------------------------ */

type ParamDoc = { label: string; desc: string };

type FnEntry = {
  id: string;
  name: string;
  kind: string;
  summary: string;
  signature: string;
  params?: ParamDoc[];
  returns?: string;
  notes: string[];
  example?: string;
};

type CategoryId = "research" | "notebook-ml" | "strategy" | "accounting" | "platform";

type FnCategory = {
  id: CategoryId;
  title: string;
  tabLabel: string;
  accent: string;
  blurb: string;
  entries: FnEntry[];
};

const FN_CATEGORIES: FnCategory[] = [
  {
    id: "research",
    title: "Research DataAPI",
    tabLabel: "Research DataAPI",
    accent: "var(--series-1)",
    blurb:
      "Notebook-only helpers injected as data and plot. They call live Norgate NDU in memory — nothing is written to a local market-data store. Strategy code uses snapshot.bars instead.",
    entries: [
      {
        id: "data-search",
        name: "data.search",
        kind: "function",
        summary: "Search live Norgate securities and index watchlists.",
        signature: "data.search(query: str, limit: int = 20) -> dict",
        params: [
          { label: "query: str", desc: "Ticker or name text; an empty query returns indices only." },
          { label: "limit: int = 20", desc: "Clamped by the service to 1–100." },
        ],
        returns: '{"securities": [...], "indices": [...]}',
        notes: [
          "Securities items: {symbol, name, database, asset_class, delisted}.",
          "Indices items: {name, kind}; matching is a case-insensitive substring.",
          "An empty query returns securities=[] and matching indices.",
        ],
        example: String.raw`found = data.search("RY", limit=5)
print(found["securities"][:2])
print([i["name"] for i in found["indices"][:3]])`,
      },
      {
        id: "data-instrument",
        name: "data.instrument",
        kind: "function",
        summary: "Fetch instrument metadata, currency, exchange and futures contract specs.",
        signature: "data.instrument(symbol: str) -> dict",
        params: [{ label: "symbol: str", desc: 'Norgate symbol, e.g. "RY.ca", "&ES" or a dated contract.' }],
        returns: "Instrument fields dict",
        notes: [
          "Keys include symbol, asset_class, currency, exchange, name, domicile, point_value, tick_size, initial_margin, maintenance_margin, lot_size, is_continuous, futures_market, futures_session, last_trade_date.",
          "Decimal fields may arrive as strings when serialized; convert with float(...) before doing math.",
          "Raises ValueError for unknown or unsupported symbols.",
        ],
        example: String.raw`inst = data.instrument("RY.ca")
print(inst["name"], inst["currency"], inst["exchange"], inst["asset_class"])`,
      },
      {
        id: "data-indices",
        name: "data.indices",
        kind: "function",
        summary: "List available Norgate watchlists / index names.",
        signature: "data.indices() -> list[str]",
        returns: "list[str]",
        notes: [
          "Returned sorted; a trailing ' Current & Past' suffix is stripped from watchlist names.",
          "Use a returned name with data.index_members() or data.index_details().",
        ],
        example: String.raw`names = data.indices()
print(names[:10], "total:", len(names))`,
      },
      {
        id: "data-index-members",
        name: "data.index_members",
        kind: "function",
        summary: "Point-in-time index constituents as a DataFrame.",
        signature: "data.index_members(index_name: str, as_of: str | date | None = None) -> pd.DataFrame",
        params: [
          { label: "index_name: str", desc: "Name from data.indices()." },
          {
            label: "as_of: str | date | None = None",
            desc: "Inclusive date; uses the latest membership date on or before as_of. Omitted uses current membership (or the project cap).",
          },
        ],
        returns: "DataFrame[symbol, name]",
        notes: [
          "Point-in-time when as_of is given; an unknown index raises KeyError.",
          "While a project data cap is active, an omitted as_of and dates beyond the cap resolve to Validation end.",
          "Pass a date string (YYYY-MM-DD) or date; keep as_of on or before Validation end while building.",
        ],
        example: String.raw`members = data.index_members("S&P TSX 60", as_of="2026-03-04")
print(len(members), members.head(5))`,
      },
      {
        id: "data-index-details",
        name: "data.index_details",
        kind: "function",
        summary: "Point-in-time constituents plus membership additions and removals.",
        signature: "data.index_details(index_name: str, as_of=None, start=None, end=None) -> dict",
        params: [
          { label: "index_name: str", desc: "Name from data.indices()." },
          { label: "as_of", desc: "Point-in-time date for the member snapshot." },
          { label: "start, end", desc: "Inclusive change window; added/removed lists are built only when start < end." },
        ],
        returns:
          "{name, as_of, members, member_count, current_members, current_member_count, changes, roster_count}",
        notes: [
          "members is [{symbol, name}]; changes is None unless start < end.",
          "changes: {start, end, added: [{symbol, name, date}], removed: [...], added_count, removed_count}; added/removed lists are capped at 200 each while counts are full.",
          "Dates beyond the project cap clamp to Validation end, and current_members mirrors members so today's live roster cannot leak.",
        ],
        example: String.raw`d = data.index_details("S&P TSX 60", as_of="2026-03-04",
                         start="2025-06-02", end="2026-03-04")
print("members:", d["member_count"], "roster:", d["roster_count"])
if d["changes"] is not None:
    print("added:", d["changes"]["added_count"], "removed:", d["changes"]["removed_count"])`,
      },
      {
        id: "data-bars",
        name: "data.bars",
        kind: "function",
        summary: "Daily OHLCV, dividends and split factors for one symbol as a DataFrame.",
        signature: "data.bars(symbol: str, start=None, end=None, adjusted: bool = False) -> pd.DataFrame",
        params: [
          { label: "symbol: str", desc: "Norgate symbol." },
          {
            label: "start, end",
            desc: "Date range; end defaults to today auto-clamped to the project cap; start defaults to end − 760 calendar days.",
          },
          {
            label: "adjusted: bool = False",
            desc: "When true, adds close_raw and replaces open/high/low/close with CAPITAL-adjusted adj_* series when present.",
          },
        ],
        returns: "Date-indexed DataFrame with normalized sorted DatetimeIndex",
        notes: [
          "Base columns: open, high, low, close, volume; optional turnover, unadjusted_close, open_interest, delivery_month, adj_open/adj_high/adj_low/adj_close.",
          "dividend and split_factor are added and filled with 0.0 / 1.0 when available.",
          "adjusted=True matches strategy signal prices (CAPITAL-adjusted, split-continuous) and keeps raw close as close_raw.",
          "Raises KeyError if there is no data and PermissionError if an explicit end/start exceeds the project cap.",
        ],
        example: String.raw`bars = data.bars("RY.ca", start="2025-06-02", end="2026-03-04",
                  adjusted=True)
print("columns:", list(bars.columns))
print(bars[["close", "adj_close", "close_raw", "volume"]].tail(3))`,
      },
      {
        id: "plot-helper",
        name: "plot",
        kind: "function",
        summary: "Render a line chart from a Series, numeric-column DataFrame or dict.",
        signature: 'plot(value, title: str = "", kind: str = "line") -> dict',
        params: [
          { label: "value", desc: "pd.Series, pd.DataFrame (numeric columns become series), or dict {index: value}; an existing chart spec dict passes through." },
          { label: "title: str", desc: "Chart title." },
          { label: 'kind: str = "line"', desc: "Chart kind stored in the spec." },
        ],
        returns: "{__chart__, title, kind, series: [{name, points: [{date, value}]}]}",
        notes: [
          "Make plot(...) the cell's final expression to render the chart.",
          "Non-numeric DataFrame columns are skipped and NaN values are dropped; raises TypeError for other value types.",
          "Date-like indexes serialize as ISO dates; other indexes as strings.",
        ],
        example: String.raw`bars = data.bars("RY.ca", start="2025-06-02", adjusted=True)
plot(bars["adj_close"], title="RY.ca adjusted close")`,
      },
    ],
  },
  {
    id: "notebook-ml",
    title: "Notebook & ML — ml.*",
    tabLabel: "Notebook & ML",
    accent: "var(--series-6)",
    blurb:
      "Notebook execution, sessions, the project data cap, and the pure NumPy/Pandas ml.* framework. Notebooks can fit, evaluate, save and load plain-JSON artifacts; Strategy Console gets read-only load/list and inline fitting helpers.",
    entries: [
      {
        id: "notebook-namespace",
        name: "Notebook namespace & safe builtins",
        kind: "runtime",
        summary: "What Research Lab cells can see and call.",
        signature: "pd, np, ml, data, plot; trimmed builtins; no __import__",
        returns: "Notebook global namespace",
        notes: [
          "Injected objects: pd (pandas), np (numpy), ml (full notebook ML API including save_model), data (DataAPI), plot.",
          "No __import__, open, eval, exec or filesystem/network globals. Use the injected objects; no import statements.",
          "Types: bool, dict, float, int, list, set, str, tuple, frozenset, bytes.",
          "Functional/math: abs, all, any, enumerate, filter, iter, len, map, max, min, next, range, reversed, round, sorted, sum, zip, format, pow, divmod, slice, repr, chr, ord, bin, hex, oct, callable, hash.",
          "Introspection: getattr, hasattr, isinstance, issubclass, type.",
          "IO/errors: print and Exception, ValueError, TypeError, KeyError, IndexError, AttributeError, ZeroDivisionError, RuntimeError, StopIteration, ArithmeticError, NameError, ImportError, NotImplementedError.",
        ],
        example: String.raw`values = sorted([3, 1, 2])
print(values, round(sum(values) / len(values), 2))`,
      },
      {
        id: "notebook-execute",
        name: "Cell execution, sessions & response shape",
        kind: "endpoint",
        summary: "Run a notebook cell, keep variables in a session and render rich results.",
        signature: "POST /api/research/execute",
        params: [
          { label: "code: str", desc: "Python source. The last expression (or a result variable) is evaluated and rendered." },
          { label: "session_id: str | None", desc: "Reuse the same id to keep variables alive; omit for an ephemeral environment." },
          { label: "project_id: str | None", desc: "Applies the project OOS data cap and notebook ML availability." },
        ],
        returns: "{ok, stdout, error, result_type, result, ...}",
        notes: [
          "In-memory LRU kernel is bounded to 64 sessions; reset a session with POST /api/research/notebooks/{notebook_id}/kernel/reset.",
          "DataFrame/Series render as tables (first 200 rows plus a truncated flag); dict/list/ndarray render as JSON; chart specs render charts; stdout is capped at 30,000 chars.",
          "result_type is table, chart, json, text, value or none. Errors return {ok: false, error: 'Type: message'} and do not crash the kernel.",
          "Notebook CRUD: GET/POST /api/research/notebooks, GET/DELETE /api/research/notebooks/{notebook_id}. Frozen project notebooks are read-only and cell execution / ML saving are locked.",
        ],
        example: String.raw`POST /api/research/execute
Content-Type: application/json

{
  "code": "x = data.indices()[:3]\nprint(len(x))",
  "session_id": "nb-123",
  "project_id": "<project-id>"
}`,
      },
      {
        id: "notebook-data-cap",
        name: "Project data cap & OOS lock",
        kind: "runtime",
        summary: "How project_id limits notebook data access and ML saving.",
        signature: "project_id passed via /api/research/execute",
        returns: "max_date = splits.validation.end while capped",
        notes: [
          "While a project is building — and while frozen before oos_evaluated is recorded — data access is capped at Validation end.",
          "Explicit end/start/as_of/index_details dates beyond the cap raise PermissionError; data.bars with omitted end auto-clamps; index lookups clamp and hide current-only rosters.",
          "After the one-time OOS evaluation is recorded, normal data access is allowed for inspection.",
          "Executing with a frozen/deployed project_id uses the read-only ML namespace (no save_model); frozen notebooks are read-only in the UI.",
        ],
        example: String.raw`# While building, keep explicit dates on or before Validation end.
bars = data.bars("RY.ca", start="2025-06-02")  # end auto-clamps to cap
print(bars.index[-1].date())`,
      },
      {
        id: "ml-api-surface",
        name: "ml namespace by environment",
        kind: "runtime",
        summary: "Full ML API in notebooks, read-only artifact loading in strategies.",
        signature: "ml.*",
        returns:
          "Notebook: core + save_model/load_model/list_models; Strategy: core + load_model/list_models",
        notes: [
          "Core API: RidgeRegressor, LogisticClassifier, StandardScaler, CrossSectionalModel, build_panel, feature_columns, weights_from_scores, default_splits.",
          "save_model is notebook-only and only available while the project is building; the strategy sandbox, OOS/live code and frozen/deployed notebooks do not expose save_model.",
          "load_model returns a read-only model (read_only=True); calling .fit(...) on it raises RuntimeError.",
          "Artifacts are plain JSON only — no pickle, executable code, tree/boosted/MLP estimators or external model server.",
        ],
        example: String.raw`model = ml.CrossSectionalModel(ml.RidgeRegressor(alpha=50.0))
# Fit/evaluate/save in a building notebook; load read-only in Strategy Console.
print([m["name"] for m in ml.list_models()])`,
      },
      {
        id: "ml-build-panel",
        name: "ml.build_panel",
        kind: "function",
        summary: "Build a leak-free (date, symbol) feature and forward-return panel.",
        signature:
          "ml.build_panel(bars_by_symbol, *, feature_windows=(5, 21, 63), label_horizon=21, include_volume=True) -> pd.DataFrame",
        params: [
          { label: "bars_by_symbol", desc: "Mapping symbol -> DataFrame with a close column." },
          { label: "feature_windows=(5, 21, 63)", desc: "Sorted unique positive windows; each emits mom_w and vol_w." },
          { label: "label_horizon=21", desc: "Forward return horizon in rows; must be >= 1." },
          { label: "include_volume=True", desc: "Adds volume_trend when volume exists." },
        ],
        returns: "MultiIndex(date, symbol) panel",
        notes: [
          "Exact feature columns: ret_1; for each positive window w: mom_w = close/close.shift(w)−1 and vol_w = rolling std(ddof=0, min_periods=max(2, min(w, 10))) * sqrt(252); ma_gap_21 (rolling 21, min_periods 10); ma_gap_63 (rolling 63, min_periods 20); volume_trend = log(mean_vol_5d/mean_vol_63d) when positive (min_periods 2 / 20).",
          "forward_return = close.shift(-label_horizon)/close − 1; label_date = index.shift(-label_horizon).",
          "Rows with all features NaN are dropped; inf becomes NaN. Raises ValueError for label_horizon < 1 or no positive windows.",
          "Returns an empty frame with only forward_return when no symbol has usable data; symbols with fewer than 2 valid closes are skipped.",
        ],
        example: String.raw`panel = ml.build_panel(bars, feature_windows=(5, 21, 63), label_horizon=21)
print(panel.shape, ml.feature_columns(panel))
print(panel[["forward_return", "label_date"]].tail(3))`,
      },
      {
        id: "ml-feature-columns",
        name: "ml.feature_columns",
        kind: "function",
        summary: "List numeric feature columns excluding the label column.",
        signature: "ml.feature_columns(panel: pd.DataFrame, label_column: str = 'forward_return') -> list[str]",
        params: [
          { label: "panel: pd.DataFrame", desc: "Panel built by build_panel or a compatible frame." },
          { label: "label_column: str = 'forward_return'", desc: "Column to exclude." },
        ],
        returns: "list[str]",
        notes: [
          "Numeric columns only; label_date is non-numeric and excluded naturally.",
          "Saved models store their ordered feature_columns_ spec; keep panel construction aligned with it.",
        ],
        example: String.raw`cols = ml.feature_columns(panel)
print(cols)
print(panel[cols].isna().mean().round(3))`,
      },
      {
        id: "ml-model-fit",
        name: "ml.CrossSectionalModel.fit",
        kind: "method",
        summary: "Fit a cross-sectional model on an inclusive training date range.",
        signature:
          "ml.CrossSectionalModel(model=None, *, label_column='forward_return', read_only=False).fit(panel, *, train_start=None, train_end=None, feature_columns=None) -> self",
        params: [
          { label: "model=None", desc: "Estimator instance such as ml.RidgeRegressor(...) or ml.LogisticClassifier(...); defaults to Ridge(alpha=10)." },
          { label: "label_column='forward_return'", desc: "Panel column used as the training target." },
          { label: "read_only=False", desc: "Loaded artifacts set this true; .fit(...) raises RuntimeError." },
          { label: "train_start, train_end", desc: "Inclusive date bounds on the panel date index." },
          { label: "feature_columns=None", desc: "Explicit ordered feature list; defaults to a prior spec or numeric features inferred from the panel." },
        ],
        returns: "self (CrossSectionalModel)",
        notes: [
          "Fits only on rows with finite labels and complete features inside [train_start, train_end].",
          "If train_end is given and the panel has label_date, rows whose label_date is after train_end are excluded to prevent label leakage into Validation.",
          "Raises RuntimeError when read_only; ValueError for an empty/invalid panel, missing label column, no numeric features, or no complete rows in range.",
        ],
        example: String.raw`model = ml.CrossSectionalModel(ml.RidgeRegressor(alpha=50.0))
model.fit(panel, train_start="2025-06-02", train_end="2026-03-04")
print("features:", model.feature_columns_)`,
      },
      {
        id: "ml-model-predict-scores",
        name: "ml.CrossSectionalModel.predict_scores",
        kind: "method",
        summary: "Score the latest cross-section on or before as_of.",
        signature: "predict_scores(panel, *, as_of=None) -> pd.Series",
        params: [
          { label: "panel: pd.DataFrame", desc: "Non-empty MultiIndex (date, symbol) panel containing the model features." },
          { label: "as_of", desc: "Use the latest panel date <= as_of; omitted uses the latest panel date." },
        ],
        returns: "pd.Series named 'score', indexed by symbol",
        notes: [
          "Model must be fitted first (RuntimeError otherwise).",
          "LogisticClassifier uses predict_proba as continuous scores; other estimators use predict.",
          "Returns an empty float Series when there are no dates or no complete feature rows; duplicate symbols are averaged.",
        ],
        example: String.raw`scores = model.predict_scores(panel, as_of="2026-07-21")
print(scores.sort_values(ascending=False).head(5))`,
      },
      {
        id: "ml-model-weights",
        name: "ml.CrossSectionalModel.weights",
        kind: "method",
        summary: "Convert latest cross-sectional scores into target portfolio weights.",
        signature:
          "weights(panel, *, as_of=None, top_n=10, long_short=False, dollar_neutral=False, gross=1.0) -> dict[str, float]",
        params: [
          { label: "panel, as_of", desc: "Same scoring inputs as predict_scores()." },
          { label: "top_n=10", desc: "Number of names per leg." },
          { label: "long_short=False, dollar_neutral=False", desc: "Either flag triggers long/short mode." },
          { label: "gross=1.0", desc: "Total gross fraction split across legs." },
        ],
        returns: "dict[str, float]",
        notes: [
          "Calls predict_scores() then weights_from_scores(); returns {} when no scores are available.",
          "Ideal for strategy code: return model.weights(panel, as_of=snapshot.as_of, top_n=10).",
        ],
        example: String.raw`book = model.weights(panel, as_of="2026-07-21", top_n=10, gross=1.0)
print(book)`,
      },
      {
        id: "ml-model-evaluate",
        name: "ml.CrossSectionalModel.evaluate",
        kind: "method",
        summary: "Average cross-sectional IC, rank IC and directional hit rate on a window.",
        signature: "evaluate(panel, *, start=None, end=None) -> dict",
        params: [
          { label: "panel: pd.DataFrame", desc: "Panel with label column and model features." },
          { label: "start, end", desc: "Inclusive date bounds; end also filters label_date <= end when label_date exists." },
        ],
        returns: "{n_dates, n_obs, ic, rank_ic, hit_rate}",
        notes: [
          "ic is average daily Pearson correlation of scores and labels; rank_ic is average Spearman (rank) correlation; hit_rate is sign agreement.",
          "Days with fewer than 3 usable rows or constant predictions/labels are skipped; fields are None if nothing is scorable.",
          "Model must be fitted first (RuntimeError otherwise); start/end are inclusive.",
        ],
        example: String.raw`val = model.evaluate(panel, start="2026-03-05", end="2026-07-21")
print(val)  # {"n_dates": ..., "n_obs": ..., "ic": ..., "rank_ic": ..., "hit_rate": ...}`,
      },
      {
        id: "ml-model-state",
        name: "ml.CrossSectionalModel.export_state / from_state",
        kind: "method",
        summary: "Serialize a fitted model to a plain JSON artifact and rebuild it.",
        signature:
          "export_state() -> dict; CrossSectionalModel.from_state(state, *, read_only=True) -> CrossSectionalModel",
        params: [
          { label: "state: Mapping", desc: "Artifact dict with feature_columns, label_column, model_type, params, scaler, coef and intercept." },
          { label: "read_only=True", desc: "from_state defaults to read-only so loaded artifacts cannot be refit." },
        ],
        returns: "JSON-serializable state dict / CrossSectionalModel",
        notes: [
          "State contains label_column, feature_columns, model_type, params, scaler {mean, scale}, coef and intercept.",
          "Only fitted RidgeRegressor and LogisticClassifier models are exportable/rebuildable; feature dimensions and finite values are validated.",
          "export_state raises RuntimeError if the model is not fitted.",
        ],
        example: String.raw`state = model.export_state()
restored = ml.CrossSectionalModel.from_state(state, read_only=True)
print(restored.feature_columns_, restored.label_column)`,
      },
      {
        id: "ml-ridge",
        name: "ml.RidgeRegressor",
        kind: "class",
        summary: "Closed-form standardized ridge regression estimator.",
        signature: "ml.RidgeRegressor(alpha: float = 10.0, fit_intercept: bool = True)",
        params: [
          { label: "alpha: float = 10.0", desc: "L2 regularization strength; must be >= 0." },
          { label: "fit_intercept: bool = True", desc: "Fit an intercept on the target mean." },
        ],
        returns: ".fit(X, y) -> self; .predict(X) -> np.ndarray; attributes coef_, intercept_, scaler_",
        notes: [
          "Standardizes features internally with StandardScaler; closed-form solve with pseudo-inverse fallback.",
          "Raises ValueError for alpha < 0, mismatched rows, or fewer than 2 finite observations; predict before fit raises RuntimeError.",
        ],
        example: String.raw`est = ml.RidgeRegressor(alpha=50.0)
est.fit(panel[ml.feature_columns(panel)], panel["forward_return"])
print(est.predict(panel[ml.feature_columns(panel)]).shape)`,
      },
      {
        id: "ml-logistic",
        name: "ml.LogisticClassifier",
        kind: "class",
        summary: "Standardized L2 logistic regression trained with full-batch gradient descent.",
        signature:
          "ml.LogisticClassifier(l2: float = 1.0, learning_rate: float = 0.25, epochs: int = 300, threshold: float = 0.5)",
        params: [
          { label: "l2: float = 1.0", desc: "L2 penalty; must be >= 0." },
          { label: "learning_rate: float = 0.25", desc: "Gradient step size; must be > 0." },
          { label: "epochs: int = 300", desc: "Full-batch iterations; must be >= 1." },
          { label: "threshold: float = 0.5", desc: "Decision threshold used by .predict()." },
        ],
        returns: ".fit(X, y) -> self; .predict_proba(X); .predict(X)",
        notes: [
          "Labels are converted to binary y > 0; deterministic full-batch GD after standardization.",
          "A single-class training sample produces a constant class probability instead of failing.",
          "Inside CrossSectionalModel, predict_proba is used as the continuous score.",
        ],
        example: String.raw`clf = ml.LogisticClassifier(l2=1.0, epochs=220)
feat = panel[ml.feature_columns(panel)]
y = (panel["forward_return"] > 0).astype(float)
y[panel["forward_return"].isna()] = np.nan
clf.fit(feat, y)
print(clf.predict_proba(feat)[:5])`,
      },
      {
        id: "ml-scaler",
        name: "ml.StandardScaler",
        kind: "class",
        summary: "Column standardization helper used by ML estimators.",
        signature: "ml.StandardScaler(mean_=None, scale_=None)",
        params: [
          { label: "mean_, scale_", desc: "Optional precomputed arrays; otherwise fit on data." },
        ],
        returns: ".fit(X); .transform(X); .fit_transform(X)",
        notes: [
          "fit computes nanmean/nanstd; near-zero or non-finite scales become 1.0; non-finite means become 0.0.",
          "transform replaces NaN/inf with 0.0 after scaling; must be fitted before transform (RuntimeError).",
        ],
        example: String.raw`sc = ml.StandardScaler().fit(panel[["ret_1", "mom_21"]].fillna(0.0))
print(sc.transform(panel[["ret_1", "mom_21"]].fillna(0.0))[:3])`,
      },
      {
        id: "ml-weights-from-scores",
        name: "ml.weights_from_scores",
        kind: "function",
        summary: "Turn symbol scores into normalized long-only or long/short target weights.",
        signature:
          "ml.weights_from_scores(scores: Mapping | pd.Series, *, top_n: int = 10, long_short: bool = False, dollar_neutral: bool = False, gross: float = 1.0) -> dict[str, float]",
        params: [
          { label: "scores", desc: "Mapping or Series of symbol -> numeric score; non-finite values are dropped." },
          { label: "top_n: int = 10", desc: "Names per leg; long/short uses n = max(1, min(top_n, len(scores)//2))." },
          { label: "long_short=False, dollar_neutral=False", desc: "Either flag triggers long/short mode." },
          { label: "gross: float = 1.0", desc: "Total gross exposure; each leg receives gross/2." },
        ],
        returns: "dict[str, float]",
        notes: [
          "Long-only: top_n by descending score, each weight gross / n.",
          "Long/short: longs are top n, shorts are bottom n, each ±(gross/2)/n.",
          "Returns {} for empty scores, top_n < 1, gross <= 0, or fewer than 2 names in long/short mode.",
        ],
        example: String.raw`scores = {"A": 1.2, "B": 0.4, "C": -0.3, "D": -1.1}
print(ml.weights_from_scores(scores, top_n=1, long_short=True, gross=1.0))`,
      },
      {
        id: "ml-save-model",
        name: "ml.save_model",
        kind: "function",
        summary: "Persist a fitted CrossSectionalModel as a named plain-JSON artifact.",
        signature:
          "ml.save_model(name: str, model: CrossSectionalModel, *, description: str = '', metrics: Mapping | None = None, overwrite: bool = False) -> dict",
        params: [
          { label: "name: str", desc: "Artifact name; must be non-empty and unique unless overwrite=True." },
          { label: "model: CrossSectionalModel", desc: "Fitted model wrapping RidgeRegressor or LogisticClassifier." },
          { label: "description: str = ''", desc: "Free-text description stored with the artifact." },
          { label: "metrics: Mapping | None", desc: "Optional JSON-serializable validation metrics (e.g. evaluate() output)." },
          { label: "overwrite: bool = False", desc: "Replace an existing artifact with the same name." },
        ],
        returns: "summary dict {id, name, description, model_type, label_column, feature_columns, n_features, metrics, created_at, updated_at}",
        notes: [
          "Notebook-only while the project is building; strategy code has no ml.save_model.",
          "Writes plain JSON to backend/data/ml_models.json — no pickle or executable code.",
          "Duplicate names raise ValueError unless overwrite=True; requires a fitted model wrapping RidgeRegressor or LogisticClassifier.",
        ],
        example: String.raw`summary = ml.save_model(
    "tsx_ridge_21d",
    model,
    description="Ridge on 5/21/63 features fitted on Train",
    metrics=model.evaluate(panel, start="2026-03-05", end="2026-07-21"),
)
print(summary["id"], summary["model_type"], summary["n_features"])`,
      },
      {
        id: "ml-load-list-models",
        name: "ml.load_model / ml.list_models",
        kind: "function",
        summary: "List saved artifacts and load one read-only by id or name.",
        signature: "ml.load_model(identifier: str) -> CrossSectionalModel; ml.list_models() -> list[dict]",
        params: [
          { label: "identifier: str", desc: "Artifact id or name." },
        ],
        returns: "read-only CrossSectionalModel / list of summary dicts",
        notes: [
          "load_model raises KeyError if the id or name is missing; the returned model has read_only=True so .fit(...) raises RuntimeError.",
          "Available in notebooks (building projects), Strategy Console, OOS and live code; list_models returns summaries without coefficient arrays.",
        ],
        example: String.raw`print([(m["name"], m["model_type"], m["n_features"]) for m in ml.list_models()])
loaded = ml.load_model("tsx_ridge_21d")
print(loaded.feature_columns_, loaded.label_column)`,
      },
      {
        id: "ml-default-splits",
        name: "ml.default_splits",
        kind: "function",
        summary: "Shared Train / Validation / OOS date split helper.",
        signature: "ml.default_splits(start=None, end=None, ratios=(0.6, 0.2, 0.2)) -> DateSplits",
        params: [
          { label: "start=None, end=None", desc: "Sample bounds; defaults 2025-06-02 to 2026-12-15." },
          { label: "ratios=(0.6, 0.2, 0.2)", desc: "Train/Validation/OOS fraction by inclusive calendar days; at least 3 calendar days required." },
        ],
        returns: "DateSplits with .train/.validation/.oos DateRange objects (.start, .end) and .as_dict()",
        notes: [
          "Alias of the backend default_date_splits helper; windows are contiguous and ordered.",
          "Project workflows use the project's own immutable split dates; this helper is useful for notebook experimentation.",
        ],
        example: String.raw`splits = ml.default_splits("2025-06-02", "2026-12-15")
print(splits.as_dict())
print(splits.validation.start, splits.validation.end)`,
      },
      {
        id: "ml-artifact-endpoints",
        name: "Model artifact endpoints",
        kind: "endpoint",
        summary: "Inspect and delete saved model artifacts over HTTP.",
        signature: "GET /api/ml-models; GET /api/ml-models/{identifier}; DELETE /api/ml-models/{identifier}",
        params: [
          { label: "identifier", desc: "Artifact id or name in the path." },
        ],
        returns: "summary list / full record with plain-JSON artifact state / {ok: true}",
        notes: [
          "GET /api/ml-models returns summary dicts; GET /api/ml-models/{identifier} returns the full record including artifact state; DELETE removes it.",
          "MCP equivalents: list_ml_models, get_ml_model and resource heimdall://ml-models.",
          "Only RidgeRegressor and LogisticClassifier inside CrossSectionalModel are supported; no pickle or opaque binaries.",
        ],
        example: String.raw`GET /api/ml-models
GET /api/ml-models/tsx_ridge_21d
DELETE /api/ml-models/tsx_ridge_21d`,
      },
    ],
  },
  {
    id: "strategy",
    title: "Strategy Console runtime & contract",
    tabLabel: "Strategy Console",
    accent: "var(--series-2)",
    blurb:
      "on_rebalance(snapshot) code runs under trimmed builtins in Strategy Console, Portfolio & Layers and Risk & Optimization, executed through the ledger-backed accounting engine. Signal day N executes at N+1 close.",
    entries: [
      {
        id: "strategy-namespace",
        name: "Strategy namespace & safe builtins",
        kind: "runtime",
        summary: "Injected objects and restricted imports available to strategy code.",
        signature: "pd, np, ml (no save_model); trimmed builtins; restricted __import__",
        returns: "Strategy compile namespace",
        notes: [
          "Injected: pd (pandas), np (numpy), ml (STRATEGY_ML_API: core ml helpers plus load_model/list_models, no save_model).",
          "No data or plot objects — strategy code reads snapshot.bars only.",
          "Safe builtins: types bool, dict, float, int, list, set, str, tuple, frozenset; functional abs, all, any, enumerate, filter, iter, len, map, max, min, next, range, reversed, round, sorted, sum, zip; introspection getattr, hasattr, isinstance, issubclass, type; print + Exception, ValueError, TypeError, KeyError, IndexError, AttributeError, ZeroDivisionError, RuntimeError, StopIteration, ArithmeticError.",
          "__import__ is a restricted shim that only allows module roots 'numpy' and 'pandas' (level 0) for lazy internal operations; use injected pd/np. Other imports raise ImportError.",
          "No open, eval, exec, file or network access. Code must define a callable on_rebalance(snapshot); otherwise compile raises StrategyRunError.",
        ],
        example: String.raw`# Use injected pd / np / ml; no import statements needed.
def on_rebalance(snapshot):
    return {"RY.ca": 0.25}`,
      },
      {
        id: "on-rebalance",
        name: "on_rebalance(snapshot)",
        kind: "function",
        summary: "Required strategy entry point returning target weights.",
        signature: "def on_rebalance(snapshot) -> dict[str, float]",
        params: [
          { label: "snapshot: MarketSnapshot", desc: "Has snapshot.as_of (date) and snapshot.bars (Mapping[str, pd.DataFrame])." },
        ],
        returns: "dict[str, float] target weights",
        notes: [
          "Must return a plain dict[str, float] — a list, Series or other type raises StrategyRunError. Use weights.to_dict() if starting from a Series.",
          "Omitted symbols mean weight 0; returning {} is valid and means 100% cash.",
          "Exceptions raised inside on_rebalance are wrapped in StrategyRunError with the failing date and type.",
          "Weekly/monthly cadence calls on_rebalance only on period-start decision days; other days carry prior target weights at zero turnover.",
        ],
        example: String.raw`def on_rebalance(snapshot):
    symbols = sorted(snapshot.bars.keys())
    if not symbols:
        return {}
    weight = 1.0 / len(symbols)
    return {sym: weight for sym in symbols}`,
      },
      {
        id: "snapshot-as-of",
        name: "snapshot.as_of",
        kind: "runtime",
        summary: "Signal date for the current decision (day N).",
        signature: "snapshot.as_of: datetime.date",
        returns: "datetime.date",
        notes: [
          "Use snapshot.as_of for any date-aware logic instead of hardcoding future dates.",
          "Timing: signal computed from data through day N executes at day N+1 close; first realized return is N+1 → N+2.",
          "For weekly/monthly cadence, decision days are the first trading day of a new week or month.",
        ],
        example: String.raw`def on_rebalance(snapshot):
    print("deciding on", snapshot.as_of.isoformat())
    return {}`,
      },
      {
        id: "snapshot-bars",
        name: "snapshot.bars",
        kind: "runtime",
        summary: "History mapping sliced through as_of inclusive, with lazy slicing.",
        signature: "snapshot.bars: Mapping[str, pd.DataFrame]",
        returns: "Mapping of symbol -> DataFrame",
        notes: [
          "Supports keys(), values(), items(), [symbol], `in`, len() and iteration. In the accounting engine it is a LazyBars mapping that slices a symbol's history on first access.",
          "Always sliced through as_of inclusive; no bar after as_of is visible.",
          "With a universe_index, keys are that day's actual point-in-time constituents; a name that leaves the index disappears from snapshot.bars and residual holdings are sold at the next close.",
          "With fixed symbols, keys are the configured symbols that have data.",
        ],
        example: String.raw`def on_rebalance(snapshot):
    for sym in snapshot.bars.keys():
        bars = snapshot.bars[sym]
        if len(bars) < 21:
            continue
    return {}`,
      },
      {
        id: "snapshot-columns",
        name: "snapshot.bars columns & signal prices",
        kind: "runtime",
        summary: "OHLC are CAPITAL-adjusted for signals; accounting executes on raw prices.",
        signature: "DatetimeIndex; open/high/low/close = CAPITAL-adjusted signal prices",
        returns: "pd.DataFrame per symbol with date index",
        notes: [
          "open/high/low/close are replaced with CAPITAL-adjusted adj_* series when present (split-continuous signal prices).",
          "Common columns: volume, dividend, split_factor, split_ratio; optional adj_open/adj_high/adj_low/adj_close, turnover, unadjusted_close, open_interest, delivery_month depend on asset class and vendor data.",
          "Accounting and execution use raw prices plus inferred split factors internally; your signal sees adjusted OHLC.",
          "Only EOD data is available — no fundamentals, sectors, intraday quotes or daily index weights. Guard optional columns with `if \"volume\" in df.columns` before access.",
        ],
        example: String.raw`def on_rebalance(snapshot):
    for sym, df in snapshot.bars.items():
        if "volume" not in df.columns:
            continue
        close = df["close"].to_numpy(dtype=float)
        volume = df["volume"].to_numpy(dtype=float)
    return {}`,
      },
      {
        id: "weights-execution",
        name: "Weight & execution semantics",
        kind: "runtime",
        summary: "How target weights become ledger fills, cash and short collateral.",
        signature: "positive = long, negative = short, sum(abs(weights)) = gross",
        returns: "T signal → T+1 close execution; whole shares / integer futures",
        notes: [
          "Weights are target fractions of NAV and need not sum to 1. Accounting scales/clamps gross to Settings max_gross_leverage and reserves min_cash_pct (default 2%) free-cash floor.",
          "Orders trade whole shares and integer futures contracts; small positions and high-priced shares round.",
          "Shorts post restricted collateral (default 102% of short market value), accrue borrow fees and pay short dividends.",
          "Settings filters apply to opening/increasing orders: point-in-time membership, min_price, min_adv_dollars and max_participation_rate of trailing ADV. Excess clips to residuals until max_residual_calendar_days or is dropped when carry is off.",
          "Costs, spreads, slippage, MER, financing and FX spreads come from Settings (or a single-sleeve STRATEGY_SETTINGS override), not from your weights. Leverage above 1x requires margin and revolver enabled.",
        ],
        example: String.raw`def on_rebalance(snapshot):
    # 50% gross long leg + 50% gross short leg = 1.0 gross, dollar-neutral.
    return {"RY.ca": 0.25, "TD.ca": 0.25, "SHOP.ca": -0.25, "BNS.ca": -0.25}`,
      },
      {
        id: "module-declarations",
        name: "Module declarations",
        kind: "declaration",
        summary: "Declarations read when a strategy compiles and runs.",
        signature: "WARMUP_DAYS, REBALANCE_FREQUENCY, RECOMMENDED_MARGIN_MODE, STRATEGY_SETTINGS",
        returns: "Parsed at compile/run by the runtime and accounting request builder",
        notes: [
          "WARMUP_DAYS: non-negative int calendar days. Effective lookback = max(request lookback_days, WARMUP_DAYS, STRATEGY_SETTINGS warmup/lookback). If data lacks that much pre-start history, effective start shifts to data_coverage_start + warmup_days (diagnostics.warmup.start_adjusted) and errors if that lands on or after end.",
          "REBALANCE_FREQUENCY: 'daily' | 'weekly' | 'monthly'. Declaring it next to the signal makes cadence travel with saved strategies and sleeves.",
          "RECOMMENDED_MARGIN_MODE: 'institutional' | 'reg_t' — informational only; it does not override Settings margin/collateral/borrow.",
          "STRATEGY_SETTINGS: literal dict parsed with ast.literal_eval (or matching top-level uppercase constants). Invalid/non-literal/unknown keys raise StrategySettingsError.",
        ],
        example: String.raw`WARMUP_DAYS = 150
REBALANCE_FREQUENCY = "monthly"
RECOMMENDED_MARGIN_MODE = "institutional"
STRATEGY_SETTINGS = {"min_cash_pct": 0.05}

def on_rebalance(snapshot):
    return {}`,
      },
      {
        id: "strategy-settings",
        name: "STRATEGY_SETTINGS overrides",
        kind: "declaration",
        summary: "Per-run EngineSettings overrides declared in strategy code, never persisted globally.",
        signature: "STRATEGY_SETTINGS = { ... } or uppercase constants (MAX_GROSS_LEVERAGE, MIN_CASH_PCT, ...)",
        params: [
          { label: "book / cash / leverage", desc: "base_currency, aum, rebalance_frequency, min_cash_pct, max_gross_leverage, cash_parking_spread, financing_spread, allow_margin, auto_repay_margin, cash_sweep_enabled, short_collateral_ratio, short_borrow_bps, fx_spread_bps, default_policy_rate, policy_rate_symbols, fx_symbols, mer_annual." },
          { label: "execution & filters", desc: "max_participation_rate, adv_window, auction_spread_bps, slippage_bps, impact_bps, commission_per_share, min_commission, commission_bps, futures_commission_per_contract, min_price, min_adv_dollars, carry_residual, max_residual_calendar_days, norgate_max_workers." },
          { label: "futures & delisting", desc: "futures_contract_offset, futures_roll_days_before_expiry, delisting_grace_sessions, delisting_haircut_bps." },
          { label: "aliases", desc: "margin_spread → financing_spread; initial_capital/capital → aum; leverage/gross_leverage/max_leverage → max_gross_leverage; min_cash/cash_floor → min_cash_pct; frequency → rebalance_frequency." },
          { label: "timing keys", desc: "warmup / warmup_days and lookback_days (non-negative ints), handled alongside WARMUP_DAYS and request lookback." },
        ],
        returns: "Per-run overrides; applied values appear in diagnostics.strategy_settings_overrides",
        notes: [
          "STRATEGY_SETTINGS must be a literal dict parsed without executing code; unknown keys or invalid values raise StrategySettingsError.",
          "Nothing is persisted to global Settings — overrides apply only to this run/sleeve.",
          "Single-sleeve books apply full settings overrides. Multi-sleeve books keep global book-level execution/cash settings, while each sleeve still controls its own cadence/warmup/lookback in code.",
          "Non-whitelisted EngineSettings fields (including agent/secret settings) are not overridable; leverage above 1x warns unless margin and revolver are enabled.",
        ],
        example: String.raw`STRATEGY_SETTINGS = {
    "max_gross_leverage": 1.0,
    "min_cash_pct": 0.05,
    "max_participation_rate": 0.02,
    "futures_contract_offset": 1,
    "futures_roll_days_before_expiry": 5,
}

def on_rebalance(snapshot):
    return {}`,
      },
      {
        id: "pit-futures",
        name: "Point-in-time membership & continuous futures",
        kind: "runtime",
        summary: "How index universes and continuous futures aliases behave in the accounting engine.",
        signature: "universe_index or symbols; '&ES' alias in weights",
        returns: "PIT snapshot constituents / dated contracts, roll events and ledger fills",
        notes: [
          "With universe_index, snapshot.bars keys are that day's actual point-in-time constituents. A name leaving the index disappears from snapshot.bars, so the strategy stops targeting it and the simulator sells the residual holding at the next T+1 close.",
          "Continuous futures: configure fixed symbols such as ['&ES'] and return {'&ES': weight}. Accounting resolves the dated contract using futures_contract_offset (0 = front, 1 = next deferred) and futures_roll_days_before_expiry, auto-rolls with futures_roll events, and reads point_value / tick_size / initial_margin from Norgate metadata.",
          "Continuous aliases are signal-only and not directly routable; routing an alias directly is rejected with continuous_futures_not_tradable.",
          "Symbol conventions: Canadian equities .ca (RY.ca), delisted dates embedded (ACO.Y-202512.ca), continuous futures &ES, dated ES-2026H, FX CADUSD/USDCAD, rates %FFYE.",
        ],
        example: String.raw`WARMUP_DAYS = 320
REBALANCE_FREQUENCY = "monthly"
# Configure the strategy universe as fixed symbols: ["&ES"].
def on_rebalance(snapshot):
    if "&ES" not in snapshot.bars:
        return {}
    bars = snapshot.bars["&ES"]
    if len(bars) < 200:
        return {}
    close = bars["close"].to_numpy(dtype=float)
    window = close[-200:]
    return {"&ES": 0.25} if window[-1] > window.mean() else {}`,
      },
    ],
  },
  {
    id: "accounting",
    title: "Accounting & Optimization",
    tabLabel: "Accounting & Optimization",
    accent: "var(--series-4)",
    blurb:
      "Active optimizer operation: POST /api/accounting/optimize re-solves sleeve allocations walk-forward against an annualized ex-ante target tracking error, then re-simulates the final blend through the same ledger accounting engine.",
    entries: [
      {
        id: "accounting-optimize-endpoint",
        name: "POST /api/accounting/optimize",
        kind: "endpoint",
        summary: "Run walk-forward target-TE sleeve optimization and re-simulated blend.",
        signature: "POST /api/accounting/optimize | POST /api/accounting/optimize/start",
        params: [
          { label: "name?: str", desc: "Optional run label." },
          { label: "sleeves: list", desc: "At least one sleeve {name, code, symbols | universe_index, weight}; exactly one of symbols/universe_index per sleeve." },
          { label: "start, end: ISO dates", desc: "Run window; start must be before end. With split_stage, must exactly match the project split window." },
          { label: "lookback_days: int = 0", desc: "0–3650 calendar days; combined with WARMUP_DAYS and STRATEGY_SETTINGS warmup/lookback." },
          { label: "rebalance_frequency?: str", desc: "daily | weekly | monthly or null (defaults to Settings/strategy declaration)." },
          { label: "target_tracking_error: float = 0.10", desc: "Annualized ex-ante TE target; must be > 0 and <= 2. The Risk & Optimization UI sends percent / 100." },
          { label: "bounds: {sleeve: [min, max]}", desc: "Per-sleeve allocation bounds, default [0, 1]; keys must match sleeve names." },
          { label: "allocation_rebalance_frequency: str = 'monthly'", desc: "daily | weekly | monthly cadence for re-solving sleeve weights." },
          { label: "optimize_mode: str = 'target_te'", desc: "Optimization objective; target_te is the default and active mode." },
          { label: "project_id?, split_stage?: train|validation|oos", desc: "Optional project validation; split_stage requires project_id and exact split dates." },
        ],
        returns: "AccountingBacktestResponse with diagnostics.optimization",
        notes: [
          "max_gross_leverage and min_cash_pct come from Settings (a single-sleeve book may override them via STRATEGY_SETTINGS).",
          "Synchronous /optimize returns the full response; /optimize/start returns {job_id} and is polled with GET /api/accounting/jobs/{job_id}.",
          "A Validation optimization with project_id + split_stage='validation' records its run id, mode, target TE and allocation frequency on the project for the one-time OOS optimization gate.",
          "Every decision uses only sleeve return history strictly before its decision date; target weights execute at the next close and the final blend is re-simulated through the ledger engine.",
        ],
        example: String.raw`POST /api/accounting/optimize
Content-Type: application/json

{
  "name": "Layered portfolio validation optimization",
  "sleeves": [
    {
      "name": "Alpha Momentum",
      "code": "def on_rebalance(snapshot):\n    ...",
      "universe_index": "S&P TSX 60",
      "weight": 0.6
    },
    {
      "name": "Beta Core",
      "code": "def on_rebalance(snapshot):\n    ...",
      "universe_index": "S&P TSX 60",
      "weight": 0.4
    }
  ],
  "start": "2026-03-05",
  "end": "2026-07-21",
  "target_tracking_error": 0.05,
  "allocation_rebalance_frequency": "monthly",
  "bounds": {
    "Alpha Momentum": [0.0, 0.8],
    "Beta Core": [0.2, 1.0]
  },
  "project_id": "<project-id>",
  "split_stage": "validation"
}`,
      },
      {
        id: "walk-forward-target-te",
        name: "Target-TE walk-forward allocation",
        kind: "method",
        summary: "How sleeve weights are re-solved ex-ante without lookahead, then re-simulated.",
        signature: "re-solve at each allocation decision day using sleeve returns strictly before decision_date",
        returns: "Time-varying allocation schedule applied at T+1 close",
        notes: [
          "Each sleeve is simulated standalone through the ledger accounting engine to produce its return history on the full trading-day calendar.",
          "The first decision seeds from the input sleeve weights clipped to bounds and the gross cap; each decision uses only sleeve returns strictly before decision_date and requires at least 5 observations before solving, otherwise it keeps prior weights.",
          "The solver maximizes expected return (annualized historical mean) subject to forecasted annualized ex-ante tracking error <= target_tracking_error, per-sleeve bounds and the gross leverage cap. It uses daily Ledoit-Wolf shrinkage covariance, finds a minimum-TE feasible allocation first, then maximizes return, falling back to the minimum-risk allocation if the budget is infeasible.",
          "When all sleeves share the same index universe, joint covariance includes the index total-return benchmark and te_basis='benchmark_tracking_error' (benchmark_symbol set). Otherwise it uses a total-volatility budget with te_basis='portfolio_volatility'.",
          "Decision target weights execute at T+1 close; the final blended schedule is re-simulated through the same ledger engine (whole shares, costs, cash, collateral, futures rolls).",
        ],
        example: String.raw`# Ex-ante decision at T uses returns < T; target executes at T+1 close.
# Sleeve return histories -> daily Ledoit-Wolf shrinkage covariance.
# If all sleeves share one index universe:
#   te = sqrt([w_sleeves, -1] @ cov_joint @ [w_sleeves, -1]) * sqrt(252)
# else:
#   te = sqrt(w_sleeves @ cov @ w_sleeves) * sqrt(252)
# Constraint: maximize mu.w subject to te <= target_tracking_error,
# bounds[lo, hi] and sum(abs(w)) <= max_gross_leverage.`,
      },
      {
        id: "optimize-diagnostics",
        name: "Optimization diagnostics & interpretation",
        kind: "response",
        summary: "Read weight_history, ex-ante vs ex-post TE, and sleeve diagnostics.",
        signature: "response.diagnostics.optimization",
        params: [
          { label: "solved_sleeve_weights / final_sleeve_weights", desc: "Final sleeve weights after the last decision." },
          { label: "initial_sleeve_weights / average_sleeve_weights", desc: "Seed weights (clipped bounds/input weights) and average across weight_history decisions." },
          { label: "target_tracking_error", desc: "Annualized ex-ante TE target from the request." },
          { label: "ex_ante_tracking_error / _avg / _max", desc: "Latest, average and maximum forecasted TE across decisions." },
          { label: "te_basis / benchmark_symbol", desc: "'benchmark_tracking_error' with the chosen index total-return benchmark, or 'portfolio_volatility' when no common index benchmark applies." },
          { label: "ex_post_tracking_error / ex_post_benchmark_symbol", desc: "Realized blended-vs-benchmark tracking error from benchmark.comparison.tracking_error and benchmark.symbol." },
          { label: "weight_history: list", desc: "One row per allocation decision: decision_date, execution_date, weights, weight_changes, ex_ante_tracking_error, target_tracking_error, te_basis, expected_return_annualized, expected_volatility_annualized, estimation_start, estimation_end, estimation_observations, benchmark_symbol, reason." },
          { label: "sleeve_metrics: dict", desc: "Per sleeve: final_nav, total_return, annualized_return, annualized_vol, sharpe, information_ratio, active_return_annualized, active_risk_annualized, weight_latest, weight_average, weight_min, weight_max, information_coefficient, breadth, effective_breadth, implied_information_ratio." },
          { label: "rebalance_count, dynamic_allocation, allocation_rebalance_frequency, execution_timing, optimize_mode", desc: "Schedule/run metadata; execution_timing is 'signal day T close -> T+1 close'." },
        ],
        returns: "Meta object under response.diagnostics.optimization (also mirrored in diagnostics.portfolio for optimized runs)",
        notes: [
          "weight_history.reason is 'solved', 'initial_weights' (seed decision) or 'fallback_previous_weights' (fewer than 5 observations or solver fallback).",
          "Ex-ante TE is forward-looking at each decision time from shrinkage covariance of prior sleeve returns; ex-post TE is realized from the re-simulated blended NAV vs benchmark and can differ because of walk-forward weight changes, whole-share execution, costs and cash.",
          "Sleeve fundamental-law fields are approximate/nullable diagnostics computed from signal weights and T+1→T+2 forward close returns: information_coefficient, breadth, effective_breadth, implied_information_ratio.",
          "diagnostics.portfolio lists sleeves with name, weight, rebalance_days, trading_days and empty_weight_days; top-level diagnostics.warmup and diagnostics.execution_capacity explain start adjustments and capacity limits.",
        ],
        example: String.raw`opt = resp["diagnostics"]["optimization"]
print("target:", opt["target_tracking_error"],
      "ex-ante avg/max:", opt["ex_ante_tracking_error_avg"], opt["ex_ante_tracking_error_max"],
      "ex-post:", opt.get("ex_post_tracking_error"))
print("basis:", opt["te_basis"], "benchmark:", opt.get("benchmark_symbol"),
      "ex-post benchmark:", opt.get("ex_post_benchmark_symbol"))

for row in opt["weight_history"]:
    print(row["decision_date"], "->", row["execution_date"], row["reason"],
          row["weights"], "TE:", row["ex_ante_tracking_error"],
          "obs:", row["estimation_observations"], row["te_basis"])

for name, m in opt["sleeve_metrics"].items():
    print(name, "weight:", m["weight_latest"], "Sharpe:", m["sharpe"],
          "IR:", m["information_ratio"], "active risk:", m["active_risk_annualized"])`,
      },
    ],
  },
  {
    id: "platform",
    title: "Platform & helpers",
    tabLabel: "Platform & helpers",
    accent: "var(--series-5)",
    blurb:
      "Accounting API operations, result artifacts and exports, Settings defaults, project OOS gates, the MCP surface and the active backend optimization helpers.",
    entries: [
      {
        id: "accounting-run-endpoints",
        name: "Accounting backtest & portfolio endpoints",
        kind: "endpoint",
        summary: "Run single-strategy or multi-sleeve ledger backtests, synchronously or as jobs.",
        signature:
          "POST /api/accounting/backtest/run|start; POST /api/accounting/portfolio/run|start; GET /api/accounting/jobs/{job_id}",
        params: [
          { label: "backtest request", desc: "name?, code, exactly one of symbols or universe_index, start, end, lookback_days (0–3650), rebalance_frequency (daily|weekly|monthly|null), project_id?, split_stage?." },
          { label: "portfolio request", desc: "name?, sleeves [{name, code, symbols | universe_index, weight}], start, end, lookback_days, rebalance_frequency, project_id?, split_stage?." },
          { label: "split_stage", desc: "train | validation | oos; requires project_id and exact project split dates." },
        ],
        returns: "AccountingBacktestResponse (sync) or {job_id} (start); job poll returns {status, completed, total, phase, result, error}",
        notes: [
          "Project split/OOS validation is identical on synchronous and background paths.",
          "A successful run persists its run_id and replaces the previous latest run artifacts; there is no run-history archive.",
          "Portfolio OOS on a frozen project uses the saved layered portfolio; risk optimization is ignored/skipped for that fixed-layer route.",
        ],
        example: String.raw`POST /api/accounting/backtest/start
Content-Type: application/json

{
  "name": "Momentum validation",
  "code": "def on_rebalance(snapshot):\n    ...",
  "universe_index": "S&P TSX 60",
  "start": "2025-06-02",
  "end": "2026-03-04",
  "project_id": "<project-id>",
  "split_stage": "train"
}

GET /api/accounting/jobs/{job_id}`,
      },
      {
        id: "accounting-response",
        name: "Accounting response & diagnostics",
        kind: "response",
        summary: "Fields returned by accounting runs and where to inspect execution quality.",
        signature: "AccountingBacktestResponse",
        params: [
          { label: "identity", desc: "ok, error, run_id." },
          { label: "series & metrics", desc: "nav [{date, nav}], returns [{date, return}], summary (return/risk metrics; the stored run summary also adds ledger_balanced and cost_totals), benchmark (symbol, metrics, comparison), cost_totals." },
          { label: "execution detail", desc: "fills, rejected (capped at 500 in the payload), events (capped at 500), exposure, cash_by_currency." },
          { label: "ledger & attribution", desc: "trial_balance, accounting_identity, pnl_attribution." },
          { label: "diagnostics", desc: "strategy_runner, warmup, strategy_settings_overrides, execution_capacity, futures_rolls, benchmark / benchmark_error, policy_rate_symbols_used/missing, fx_symbols_used, portfolio, optimization." },
        ],
        returns: "AccountingBacktestResponse JSON",
        notes: [
          "diagnostics.strategy_runner: elapsed_seconds, total_rebalance_days, empty_weight_days, effective_lookback_days.",
          "diagnostics.warmup: requested_start, effective_start, data_coverage_start, warmup_days, start_adjusted (and per-sleeve details for multi-sleeve runs).",
          "diagnostics.execution_capacity: avg_gross_exposure_pct_nav, max_gross_exposure_pct_nav, avg_cash_pct_nav, orders_capped, residual_orders_expired, below_min_adv_rejections, capacity_limited.",
          "diagnostics.portfolio: per-sleeve name, weight, rebalance_days, trading_days, empty_weight_days plus optimization metadata; optimized runs also expose diagnostics.optimization.",
          "diagnostics.strategy_settings_overrides reports applied STRATEGY_SETTINGS per sleeve; diagnostics.futures_rolls summarizes roll schedule/events when futures aliases are used.",
        ],
        example: String.raw`{
  "ok": true,
  "run_id": "abc123def456",
  "summary": {"final_nav": ..., "total_return": ..., "sharpe": ...},
  "diagnostics": {
    "warmup": {"requested_start": "2026-03-05", "effective_start": "2026-03-05",
               "data_coverage_start": "...", "warmup_days": 150, "start_adjusted": false},
    "execution_capacity": {"capacity_limited": false, "orders_capped": 0, ...},
    "optimization": {"target_tracking_error": 0.05, "te_basis": "benchmark_tracking_error", ...}
  }
}`,
      },
      {
        id: "result-reads-exports",
        name: "Result reads & exports",
        kind: "endpoint",
        summary: "Read the stored latest run's holdings, ledger, events and trades; export reports.",
        signature:
          "GET /api/accounting/runs/{run_id}[/holdings|/ledger|/events|/trades|/export?format=csv|excel|pdf&template=board_review|ic_pack|fact_sheet]",
        params: [
          { label: "holdings?date=YYYY-MM-DD", desc: "Daily holdings, cash and margin snapshot; date defaults to the latest date in the run." },
          { label: "ledger?date_from=&date_to=&account=&page=1&page_size=100", desc: "Paginated ledger entries/postings; page_size is 1–500." },
          { label: "export format", desc: "csv (zipped CSV bundle), excel (xlsx workbook) or pdf." },
          { label: "export template", desc: "PDF templates: board_review (default, 10 pages), ic_pack (4 pages), fact_sheet (1 page)." },
        ],
        returns: "Stored run JSON / holdings / ledger / events / trades / file download",
        notes: [
          "GET /api/accounting/runs/{run_id} returns the stored run with request, settings, summary, diagnostics and result (backfills pnl_attribution when missing).",
          "CSV zip includes summary, NAV, returns, exposure, holdings, cash, events, fills, rejected, ledger, trial balance and benchmark.",
          "Only the latest run is kept; each new successful accounting run replaces previous artifacts, so export reports you want to keep.",
        ],
        example: String.raw`GET /api/accounting/runs/{run_id}
GET /api/accounting/runs/{run_id}/holdings?date=2026-03-04
GET /api/accounting/runs/{run_id}/ledger?account=Assets&page=1&page_size=100
GET /api/accounting/runs/{run_id}/export?format=pdf&template=ic_pack`,
      },
      {
        id: "capabilities-books",
        name: "Capabilities & accounting books",
        kind: "endpoint",
        summary: "Probe Norgate capabilities and inspect persisted accounting ledger books.",
        signature:
          "GET /api/accounting/capabilities; GET /api/accounting/books; GET /api/accounting/books/{book_id}/trial-balance",
        params: [
          { label: "book_id", desc: "Accounting ledger book id from GET /api/accounting/books." },
        ],
        returns:
          "Capability probe / list of books / {book_id, base_currency, balanced, total_debit, total_credit, rows, equity_and_earnings, entries}",
        notes: [
          "capabilities is a read-only Norgate subscription/trial probe; it returns {connected, error} instead of failing when NDU is unreachable.",
          "books returns [] when no accounting.sqlite exists; trial-balance returns 404 for no books or an unknown book_id.",
          "rows contain account, account_type, debit and credit per account.",
        ],
        example: String.raw`GET /api/accounting/capabilities
GET /api/accounting/books
GET /api/accounting/books/{book_id}/trial-balance`,
      },
      {
        id: "settings-endpoints",
        name: "Settings endpoints & defaults",
        kind: "endpoint",
        summary: "Read/update global EngineSettings persisted to backend/data/settings.json.",
        signature: "GET /api/settings; PUT /api/settings; GET /api/settings/risk-free-rate-status",
        params: [
          { label: "PUT body", desc: "EngineSettings JSON (same fields returned by GET /api/settings)." },
        ],
        returns: "EngineSettings JSON / risk-free-rate sync status",
        notes: [
          "Portfolio/cash defaults: base_currency CAD, aum 10,000,000, rebalance_frequency daily, min_cash_pct 0.02, max_gross_leverage 1.0, allow_margin true, allow_revolver true, auto_repay_margin true, cash_sweep_enabled true, short_collateral_ratio 1.02, short_borrow_bps 30, cash_parking_spread 0, financing_spread 0.01, collateral_haircut 1.02, fx_spread_bps 5.",
          "Execution/filter defaults: max_participation_rate 0.03, adv_window 30, auction_spread_bps 2, slippage_bps 5, impact_bps 5, commission_per_share 0.005, min_commission 1, commission_bps 1, futures_commission_per_contract 2.5, min_price 1, min_adv_dollars 1,000,000, carry_residual true, max_residual_calendar_days 5.",
          "Financing, futures, delisting & data defaults: mer_annual 0.01, risk_free_rate 0, default_policy_rate 0, policy_rate_symbols {}, fx_symbols {}, futures_contract_offset 0, futures_roll_days_before_expiry 5, delisting_grace_sessions 5, delisting_haircut_bps 1000, norgate_max_workers 12, margin_mode institutional.",
          "risk-free-rate-status reports whether the synced historical short-rate series drives Sharpe/Sortino and financing or the flat fallback is used.",
          "Per-run overrides live in strategy STRATEGY_SETTINGS and never modify global Settings. Leverage above 1x needs both margin and revolver enabled.",
        ],
        example: String.raw`GET /api/settings

{
  "base_currency": "CAD",
  "aum": 10000000.0,
  "rebalance_frequency": "daily",
  "min_cash_pct": 0.02,
  "max_gross_leverage": 1.0,
  "futures_contract_offset": 0,
  "futures_roll_days_before_expiry": 5
}`,
      },
      {
        id: "mcp-read-tools",
        name: "MCP read tools — libraries, results & ML",
        kind: "MCP tool",
        summary: "Always-on library, settings, accounting and ML tools over stdio or token-gated HTTP.",
        signature:
          "list_strategies, get_strategy, list_portfolios, get_portfolio, list_projects, get_project, list_ml_models, get_ml_model, get_settings, get_data_coverage, list_universes, search_symbols, run_accounting_backtest, get_latest_accounting_run, get_accounting_holdings, get_accounting_ledger, get_accounting_events, export_accounting_fact_sheet",
        params: [
          {
            label: "run_accounting_backtest",
            desc: "(code, start, end, symbols=None, universe_index=None, lookback_days=0, rebalance_frequency=None, name=None, project_id=None, split_stage=None) — persists latest run and enforces project/OOS rules.",
          },
          { label: "get_accounting_holdings", desc: "(date=None) — latest run holdings/cash/margin snapshot." },
          { label: "get_accounting_ledger", desc: "(date_from=None, date_to=None, account=None, page=1, page_size=100) — paginated ledger." },
          {
            label: "export_accounting_fact_sheet",
            desc: "(format='pdf'|'csv'|'excel', template='board_review'|'ic_pack'|'fact_sheet') — base64 payload.",
          },
        ],
        returns: "JSON dicts and base64 export payloads",
        notes: [
          "Default transport is stdio: run `python -m app.mcp` from backend/ or `docker compose exec -T backend python -m app.mcp`. Optional streamable HTTP at /mcp requires HEIMDALL_MCP_ENABLE=true and HEIMDALL_MCP_TOKEN (bearer).",
          "run_accounting_backtest returns {ok, run_id, summary, benchmark, diagnostics, fills_count, rejected_count, events_count} or {ok: false, error, error_code}; failures surface clean error codes instead of raising.",
          "Resources: heimdall://strategies, heimdall://projects, heimdall://ml-models, heimdall://settings, heimdall://data-coverage. Prompt: summarize-strategy(code).",
          "Live reads are opt-in under HEIMDALL_MCP_ENABLE_LIVE_TOOLS: get_live_account, get_live_ex_ante_risk, get_live_ex_post_performance, get_live_blotter.",
        ],
        example: String.raw`run_accounting_backtest(
    code="def on_rebalance(snapshot):\n    ...",
    start="2026-03-05",
    end="2026-07-21",
    universe_index="S&P TSX 60",
    name="validation run",
    project_id="<project-id>",
    split_stage="validation",
)
# then: get_latest_accounting_run(), get_accounting_holdings(),
#       export_accounting_fact_sheet(format="pdf", template="fact_sheet")`,
      },
      {
        id: "mcp-write-live-tools",
        name: "MCP opt-in write & live tools",
        kind: "MCP tool",
        summary: "Audited library/project mutations and human-confirmed live staging; no tool places orders.",
        signature: "HEIMDALL_MCP_ENABLE_WRITE_TOOLS=true; HEIMDALL_MCP_ENABLE_LIVE_TOOLS=true",
        params: [
          { label: "write tools", desc: "save_strategy, update_strategy, delete_strategy, create_project, update_project, freeze_project, deploy_project, delete_project, update_settings." },
          { label: "live tools", desc: "preview_rebalance, list_pending_actions, cancel_all_orders (plus live reads above)." },
        ],
        returns: "Audited mutations / staged pending actions",
        notes: [
          "Accepted writes append to backend/data/mcp_audit.jsonl.",
          "preview_rebalance only stages a pending action; a human confirms in /live or Pending Confirmations (staged actions expire after 24h).",
          "cancel_all_orders is remove-only and audited and requires confirmation; no MCP tool can place, modify or submit orders.",
          "HTTP transport at /mcp requires HEIMDALL_MCP_ENABLE=true plus a bearer HEIMDALL_MCP_TOKEN; stdio remains available by default.",
        ],
        example: String.raw`# Enable write tools for one stdio session:
HEIMDALL_MCP_ENABLE_WRITE_TOOLS=true python -m app.mcp

# preview_rebalance stages an action only; confirm it in the UI:
# preview_rebalance(portfolio_id="<portfolio-id>")`,
      },
      {
        id: "project-gates",
        name: "Project split / OOS gates",
        kind: "governance",
        summary: "How project_id + split_stage validate dates and lock OOS access.",
        signature: "project_id + split_stage ('train' | 'validation' | 'oos')",
        params: [
          { label: "project_id: str", desc: "Saved project workspace id; split dates are set at creation and immutable." },
          { label: "split_stage: str", desc: "train | validation | oos; request start/end must exactly equal that project split window." },
        ],
        returns: "Validated split window; diagnostics.research_window records {project_id, split_stage}",
        notes: [
          "While a project is building, any accounting request ending on or after oos.start is rejected; notebooks and the data explorer are capped at Validation end while building and while frozen before OOS evaluation.",
          "After freeze, only the one-time OOS test on the linked saved layered portfolio via /api/accounting/portfolio/* is allowed. One successful run records oos_evaluated=true (no reset) and unlocks deploy; run dates/windows are one-time.",
          "Strategy OOS and optimization OOS are rejected on wrong routes. An optimize OOS request also requires a recorded Validation optimization on the project and must match the recorded optimize_mode, target_tracking_error and allocation_rebalance_frequency exactly.",
          "A frozen project locks linked notebooks, strategies and portfolios (read-only, 409 on edits/deletes); fixed-layer Portfolio & Layers OOS skips optimization.",
        ],
        example: String.raw`{
  "project_id": "<project-id>",
  "split_stage": "validation",
  "start": "<project validation.start>",
  "end": "<project validation.end>"
}`,
      },
      {
        id: "optimization-math-helpers",
        name: "Optimization math helpers (backend)",
        kind: "helper",
        summary: "Active target-TE building blocks used by the accounting optimizer.",
        signature:
          "shrinkage_covariance(returns); risk_budgeted_weights(mu, ex_ante_cov, bounds, max_gross_leverage, target_tracking_error, *, benchmark_name=None); active_tracking_error_annualized(weights, ex_ante_cov, *, benchmark_name=None, periods_per_year=252)",
        params: [
          { label: "shrinkage_covariance(returns)", desc: "Ledoit-Wolf (2004) covariance of a T x N daily return frame, shrunk toward a scaled-identity target; requires at least 2 observations." },
          {
            label: "risk_budgeted_weights(...)",
            desc: "Takes a daily covariance matrix and annualizes internally. Maximizes expected return subject to annualized TE <= target_tracking_error, per-sleeve bounds and gross leverage cap; requires benchmark_name in the covariance matrix when benchmark-relative.",
          },
          {
            label: "active_tracking_error_annualized(...)",
            desc: "Annualized sqrt(active' covariance active) * sqrt(252). With benchmark_name, active weights are [w_sleeves, -1] against the joint covariance; otherwise total portfolio volatility.",
          },
        ],
        returns: "pd.DataFrame covariance / pd.Series sleeve weights / float annualized TE",
        notes: [
          "risk_budgeted_weights solves a minimum-tracking-error feasible allocation first, then maximizes return inside the TE budget, falling back to the minimum-risk allocation when the budget is infeasible.",
          "The accounting walk-forward optimizer builds mu = mean(daily returns) * 252 and daily Ledoit-Wolf covariance from returns strictly before each decision_date, then passes them to these helpers.",
          "These are backend Python helpers used by the API/engine, not notebook or strategy sandbox objects.",
        ],
        example: String.raw`# Backend Python (not sandbox code)
daily_cov = shrinkage_covariance(returns_df)
mu = returns_df.mean() * 252.0
weights = risk_budgeted_weights(
    mu, daily_cov, bounds, max_gross_leverage=1.0,
    target_tracking_error=0.05, benchmark_name="__benchmark__",
)
te = active_tracking_error_annualized(weights, daily_cov, benchmark_name="__benchmark__")`,
      },
    ],
  },
];

/* --------------------------------------------------------------------------------------------
 * Best practices
 * ------------------------------------------------------------------------------------------ */

const BEST_PRACTICES: { title: string; tone: string; points: string[] }[] = [
  {
    title: "No lookahead by construction",
    tone: "var(--series-1)",
    points: [
      "Use only snapshot.bars, which is sliced through snapshot.as_of inclusive; never hardcode future dates or external data.",
      "Timing is signal day N → execute at N+1 close → first realized return N+1 → N+2. Weekly/monthly only call on_rebalance on period-start decision days.",
      "Keep on_rebalance a pure function of snapshot plus constant declarations; avoid mutable module-level caches across dates.",
      "In ML research, fit only on Train with label_date <= train_end; tune on Validation; OOS is one-time after freeze.",
    ],
  },
  {
    title: "Slice first, then transform",
    tone: "var(--series-2)",
    points: [
      "Bound the lookback window before calling pandas transforms: closes.tail(61).pct_change() beats pct_change over full history.",
      "In hot per-symbol loops over large universes, convert once with .to_numpy(dtype=float) and use np.diff / np.mean / np.std.",
      "Chained pandas calls (.tail().pct_change().dropna().std()/.ewm()) pay per-call overhead regardless of window size — often 15–45x slower.",
      "Match ddof: pandas Series.std() uses ddof=1; numpy.std() defaults to ddof=0. Pass ddof=1 explicitly when porting.",
      "For EMA/Wilder smoothing, a small bounded Python loop over the last 60–100 values is cheap and simple.",
    ],
  },
  {
    title: "Declare warmup honestly",
    tone: "var(--status-warning)",
    points: [
      "WARMUP_DAYS is calendar days: multiply trading-day lookbacks by ~1.45 plus a holiday buffer (60 trading ≈ 100; 200 ≈ 300–320; 252+21 skip ≈ 400).",
      "Effective lookback = max(request lookback_days, WARMUP_DAYS, STRATEGY_SETTINGS warmup/lookback). Declaring less than your signal needs produces empty-weight days.",
      "If data lacks requested pre-start history, the run shifts effective start to data_coverage_start + warmup_days (diagnostics.warmup.start_adjusted) and errors if that lands on or after end.",
      "Returning {} is valid 100% cash / cash parking; if every day is empty unintentionally, check diagnostics.strategy_runner.empty_weight_days and raise warmup or move start later.",
    ],
  },
  {
    title: "Match rebalance cadence to the signal",
    tone: "var(--series-3)",
    points: [
      "REBALANCE_FREQUENCY 'monthly' calls on_rebalance only on the first trading day of each month — roughly 21x fewer calls than daily over the same window.",
      "Slow signals (12-1 momentum, 200-day trend, monthly ML) belong on monthly; medium signals weekly; fast-decaying reversal/oscillators/daily-reset only on daily.",
      "Off days carry prior target weights with zero turnover / no new cost; declaring cadence in code makes it travel with saved strategies and sleeves.",
    ],
  },
  {
    title: "Whole-share accounting & capacity",
    tone: "var(--series-4)",
    points: [
      "Target weights are intentions; accounting trades whole shares / integer futures contracts. Small positions and high-priced shares round.",
      "Settings filters apply to opening/increasing orders: point-in-time membership, min_price, min_adv_dollars and max_participation_rate of trailing ADV. Excess clips to residuals until max_residual_calendar_days or is dropped if carry is off.",
      "Targets are scaled to max_gross_leverage and reserve min_cash_pct (default 2%) free-cash floor; leverage >1x needs margin + revolver enabled.",
      "Shorts post restricted collateral (default 102% of short MV), accrue borrow fees and pay short dividends. Costs/spreads/slippage/MER/financing come from Settings, not from your weights.",
      "A flat or under-invested result on illiquid small caps often reflects capacity/rejections, not a missing signal — inspect Rejections & Execution Exceptions and diagnostics.execution_capacity.",
    ],
  },
  {
    title: "PIT membership & data hygiene",
    tone: "var(--series-5)",
    points: [
      "Prefer a point-in-time index universe over hardcoded tickers; snapshot.bars.keys() is that day's actual constituent set, avoiding survivorship bias.",
      "A departed name disappears from snapshot.bars; the simulator sells the residual holding at the next T+1 close.",
      "Guard len(bars) and NaN/zero prices/volumes before dividing; skip names with missing/empty/stale data or optional columns rather than crashing a day.",
      "Strategy snapshots contain EOD OHLCV/dividend/split/futures columns only — no fundamentals, sectors, intraday quotes or daily index weights.",
      "Symbol conventions: Canadian equities .ca (RY.ca), delisted dates embedded (ACO.Y-202512.ca), continuous futures &ES, dated ES-2026H, FX CADUSD/USDCAD, rates %FFYE.",
      "Notebook data.bars(adjusted=False) is raw OHLC plus adj_*; adjusted=True swaps OHLC to adjusted and adds close_raw. Strategy snapshot OHLC is already CAPITAL-adjusted for signals.",
    ],
  },
  {
    title: "ML discipline",
    tone: "var(--series-6)",
    points: [
      "Train in a notebook on Train, evaluate on Validation, save the feature spec/scaler/coefficients with ml.save_model, and load read-only with ml.load_model in strategies.",
      "Loaded artifacts reject .fit(...) with RuntimeError; create a new CrossSectionalModel to retrain (save with overwrite=True or a new name).",
      "Keep feature_windows, label_horizon, include_volume and adjusted-bar conventions identical between notebook training and strategy panel building.",
      "Bound history before ml.build_panel (e.g. last 360 rows/symbol, >=130 rows) and use monthly cadence for expensive refits.",
      "Only RidgeRegressor and LogisticClassifier inside CrossSectionalModel can be saved; artifacts are plain JSON, no pickle or external model server.",
      "ml.save_model exists only in notebooks while the project is building; the strategy sandbox provides load_model/list_models read-only.",
    ],
  },
  {
    title: "Optimization discipline",
    tone: "var(--text-secondary)",
    points: [
      "target_tracking_error is an annualized ex-ante TE budget; the UI sends percent / 100. Bounds keys must match sleeve names.",
      "The first allocation decision seeds from input sleeve weights; each later decision uses only sleeve returns strictly before its decision_date and needs at least 5 observations before solving.",
      "Read weight_history.reason to see whether a decision was solved, seeded as initial_weights or fell back to previous weights.",
      "Compare target_tracking_error, ex-ante TE (latest/avg/max) and ex_post_tracking_error; check te_basis to know whether the budget was benchmark-relative or total-volatility.",
      "Run Validation optimization with project_id + split_stage='validation' to record mode, target TE and allocation frequency required for the one-time OOS optimization route.",
    ],
  },
  {
    title: "Memory, runtime & limits",
    tone: "var(--status-critical)",
    points: [
      "Large universe + daily rebalance is the worst case: bound lookbacks, use raw NumPy, lower cadence if the signal allows, and raise Settings norgate_max_workers for large loads.",
      "Strategy deadline is wall-clock checked between rebalance days; background jobs are polled with a ceiling and global concurrency is capped (HEIMDALL_MAX_CONCURRENT_JOBS default 2).",
      "There is no hard kill of a single hung on_rebalance call — avoid unbounded loops and giant allocations.",
      "Notebook tables cap at 200 rows and stdout at 30,000 chars; data objects call live Norgate per cell (no disk cache), so keep iteration ranges/symbol counts sensible.",
      "Each successful accounting run replaces the previous latest run artifacts; export reports you want to keep.",
    ],
  },
];

const HOT_LOOP_SNIPPET = String.raw`# Best-practice hot loop: bound the window first, then use raw NumPy.
def on_rebalance(snapshot):
    vols = {}
    for sym, bars in snapshot.bars.items():
        if len(bars) < 61:
            continue
        close = bars["close"].to_numpy(dtype=float)[-61:]
        rets = close[1:] / close[:-1] - 1.0
        vols[sym] = float(np.std(rets, ddof=1))
    ranked = sorted(vols, key=lambda s: vols[s])
    if not ranked:
        return {}
    top = ranked[:10]
    weight = 1.0 / len(top)
    return {s: weight for s in top}`;

/* --------------------------------------------------------------------------------------------
 * Worked examples
 * ------------------------------------------------------------------------------------------ */

type ExampleCategory = "Research" | "ML" | "Strategy" | "Futures" | "Optimization" | "API";

type Example = {
  id: string;
  title: string;
  category: ExampleCategory;
  environment: string;
  summary: string;
  code: string;
  tips: string[];
};

const EXAMPLE_CATEGORIES: { id: "all" | ExampleCategory; label: string }[] = [
  { id: "all", label: "All" },
  { id: "Research", label: "Research" },
  { id: "ML", label: "ML" },
  { id: "Strategy", label: "Strategy" },
  { id: "Futures", label: "Futures" },
  { id: "Optimization", label: "Optimization" },
  { id: "API", label: "API" },
];

const EXAMPLE_ACCENT: Record<ExampleCategory, string> = {
  Research: "var(--series-1)",
  ML: "var(--series-6)",
  Strategy: "var(--series-3)",
  Futures: "var(--series-2)",
  Optimization: "var(--series-4)",
  API: "var(--series-5)",
};

const EXAMPLES: Example[] = [
  {
    id: "R1",
    title: "Explore a symbol, columns and chart",
    category: "Research",
    environment: "Research Lab notebook",
    summary:
      "Search the live Norgate catalog, inspect instrument metadata, load adjusted bars, print columns and render a chart.",
    code: String.raw`# Research Lab notebook — uses only injected data, plot and safe builtins.
START = "2025-06-02"
END = "2026-03-04"   # keep <= Validation end while the project is building

found = data.search("RY", limit=5)
print("Securities:", found["securities"][:2])
print("Indices:", [i["name"] for i in found["indices"][:3]])

inst = data.instrument("RY.ca")
print(inst["name"], inst["currency"], inst["exchange"], inst["asset_class"])

bars = data.bars("RY.ca", start=START, end=END, adjusted=True)
print("Columns:", list(bars.columns))
print(bars[["close", "adj_close", "close_raw", "volume"]].tail(3))

plot(bars["adj_close"], title="RY.ca adjusted close")`,
    tips: [
      "No import statements in notebooks; data, plot, pd, np and ml are injected.",
      "Explicit dates beyond the project data cap raise PermissionError; omit end to auto-clamp to the cap.",
      "With adjusted=True, open/high/low/close become CAPITAL-adjusted and close_raw keeps the raw close.",
    ],
  },
  {
    id: "R2",
    title: "Point-in-time index members, changes and a bounded universe",
    category: "Research",
    environment: "Research Lab notebook",
    summary:
      "Read point-in-time constituents and membership changes, then build a bounded dict of adjusted bars while skipping symbols with no data in range.",
    code: String.raw`# Point-in-time index constituents and membership changes (notebook).
START, END = "2025-06-02", "2026-03-04"

members = data.index_members("S&P TSX 60", as_of=END)
print(members.head(3))

details = data.index_details("S&P TSX 60", as_of=END, start=START, end=END)
print("Roster:", details["roster_count"], "Members:", details["member_count"])
ch = details["changes"]
if ch is not None:
    print("Added:", ch["added_count"], "Removed:", ch["removed_count"])
    print("Sample removals:", ch["removed"][:3])

symbols = [m["symbol"] for m in details["members"]][:15]
bars = {}
for sym in symbols:
    try:
        bars[sym] = data.bars(sym, start=START, end=END, adjusted=True)
    except KeyError:
        pass

print("Loaded", len(bars), "symbols")
summary = {}
for sym, df in bars.items():
    close = df["close"]
    summary[sym] = float(close.iloc[-1] / close.iloc[0] - 1.0)
print(sorted(summary.items(), key=lambda kv: kv[1], reverse=True)[:5])`,
    tips: [
      "as_of gives point-in-time constituents; an unknown index raises KeyError.",
      "Try/except KeyError skips symbols with no Norgate history in the requested range.",
      "Under a project data cap, index lookups clamp to Validation end and current_members mirrors members.",
    ],
  },
  {
    id: "M1",
    title: "Build a panel, fit, evaluate and save a model",
    category: "ML",
    environment: "Research Lab notebook",
    summary:
      "Load adjusted bars through Validation end, build a leak-free panel, fit Ridge on Train, evaluate Train/Validation, print weights and save a JSON artifact.",
    code: String.raw`# Notebook cell: Train -> Validation research; OOS stays hidden until freeze/OOS evaluation.
UNIVERSE = "S&P TSX 60"
TRAIN_START, TRAIN_END = "2025-06-02", "2026-03-04"
VAL_START, VAL_END = "2026-03-05", "2026-07-21"

members = data.index_members(UNIVERSE, as_of=VAL_END)
symbols = [s for s in members["symbol"].tolist()][:20]

bars = {}
for sym in symbols:
    try:
        bars[sym] = data.bars(sym, start=TRAIN_START, end=VAL_END, adjusted=True)
    except KeyError:
        pass

panel = ml.build_panel(bars, feature_windows=(5, 21, 63), label_horizon=21)
print("Panel:", panel.shape, "Features:", ml.feature_columns(panel))

model = ml.CrossSectionalModel(ml.RidgeRegressor(alpha=50.0))
model.fit(panel, train_start=TRAIN_START, train_end=TRAIN_END)
train_metrics = model.evaluate(panel, start=TRAIN_START, end=TRAIN_END)
val_metrics = model.evaluate(panel, start=VAL_START, end=VAL_END)
print("Train:", train_metrics)
print("Validation:", val_metrics)
print("Val-end weights:", model.weights(panel, as_of=VAL_END, top_n=10, gross=1.0))

summary = ml.save_model(
    "tsx_ridge_21d",
    model,
    description="Ridge on 5/21/63 features fitted on Train",
    metrics=val_metrics,
)
print(summary["id"], summary["model_type"], summary["n_features"])`,
    tips: [
      "model.fit(..., train_end=TRAIN_END) excludes labels whose label_date spills past the Train end.",
      "ml.save_model is notebook-only while the project is building; duplicate names raise ValueError unless overwrite=True.",
      "Only RidgeRegressor and LogisticClassifier inside CrossSectionalModel can be saved, as plain JSON.",
      "Tune on Validation only; OOS stays hidden until freeze and the one-time OOS evaluation.",
    ],
  },
  {
    id: "M2",
    title: "Load a saved model read-only and score a panel",
    category: "ML",
    environment: "Research Lab notebook",
    summary:
      "List saved artifacts, load one by name, rebuild a matching panel and convert its read-only scores into target weights.",
    code: String.raw`# Notebook cell: list saved artifacts and load one read-only (by name or id).
saved = ml.list_models()
print([(m["name"], m["model_type"], m["n_features"]) for m in saved])

loaded = ml.load_model("tsx_ridge_21d")
print("Features:", loaded.feature_columns_)
print("Label column:", loaded.label_column)

END = "2026-07-21"
members = data.index_members("S&P TSX 60", as_of=END)
symbols = [s for s in members["symbol"].tolist()][:10]
bars = {}
for sym in symbols:
    try:
        bars[sym] = data.bars(sym, start="2025-06-02", end=END, adjusted=True)
    except KeyError:
        pass

panel = ml.build_panel(bars, feature_windows=(5, 21, 63), label_horizon=21)
print(loaded.weights(panel, as_of=END, top_n=5, gross=1.0))

# loaded.fit(panel) raises RuntimeError: saved artifacts are read-only.
# To retrain, create a new ml.CrossSectionalModel(...) and save under a new name or overwrite=True.`,
    tips: [
      "load_model raises KeyError if the id/name does not exist.",
      "Match feature_windows, label_horizon, include_volume and bar adjustment conventions to how the artifact was trained.",
      "Loaded models support predict_scores / weights / evaluate; .fit raises RuntimeError.",
    ],
  },
  {
    id: "S1",
    title: "Equal-weight point-in-time index portfolio (monthly beta core)",
    category: "Strategy",
    environment: "Strategy Console / Portfolio & Layers",
    summary:
      "The minimal survivorship-bias-free strategy: equal-weight whatever names are in today's point-in-time index universe. Use as a project's single beta fund or smoke test.",
    code: String.raw`# Equal-weight whatever names are in the point-in-time universe today.
WARMUP_DAYS = 0
REBALANCE_FREQUENCY = "monthly"

def on_rebalance(snapshot):
    symbols = sorted(snapshot.bars.keys())
    if not symbols:
        return {}
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}`,
    tips: [
      "Choose the point-in-time index universe (e.g. S&P TSX 60) and save as Beta Fund when this is the passive core.",
      "Whole-share rounding, the 2% cash floor and ADV/liquidity filters can leave small residual cash/exposure differences.",
      "snapshot.bars.keys() is that day's point-in-time constituent set, so index changes are handled automatically.",
    ],
  },
  {
    id: "S2",
    title: "Cross-sectional momentum (3-month, top-N)",
    category: "Strategy",
    environment: "Strategy Console",
    summary:
      "Rank names by trailing 63-trading-day return using bounded raw NumPy, hold the top 10 equal-weight, monthly rebalance.",
    code: String.raw`# Hold the top-N names by trailing 3-month price momentum.
WARMUP_DAYS = 150
REBALANCE_FREQUENCY = "monthly"
LOOKBACK = 63
TOP_N = 10

def on_rebalance(snapshot):
    scores = {}
    for sym, bars in snapshot.bars.items():
        if len(bars) < LOOKBACK + 1:
            continue
        close = bars["close"].to_numpy(dtype=float)
        base = close[-LOOKBACK - 1]
        if base <= 0:
            continue
        scores[sym] = float(close[-1] / base - 1.0)

    picked = sorted(scores, key=lambda s: scores[s], reverse=True)[:TOP_N]
    if not picked:
        return {}
    weight = 1.0 / len(picked)
    return {sym: weight for sym in picked}`,
    tips: [
      "WARMUP_DAYS is calendar days; 150 gives a comfortable buffer for ~64 trading days plus holidays.",
      "For a stricter academic 12-1 momentum, skip the most recent month (e.g. 252-day lookback, 21-day skip) and increase WARMUP_DAYS (~400).",
      "Monthly cadence calls on_rebalance ~21x fewer times than daily over the same window.",
    ],
  },
  {
    id: "S3",
    title: "Short-term mean reversion (5-day reversal, weekly)",
    category: "Strategy",
    environment: "Strategy Console",
    summary:
      "Buy the worst recent 5-day performers and equal-weight the top-N losers, rebalancing weekly.",
    code: String.raw`# Buy the worst recent 5-day performers, equal-weight top-N losers.
WARMUP_DAYS = 30
REBALANCE_FREQUENCY = "weekly"
LOOKBACK = 5
TOP_N = 10

def on_rebalance(snapshot):
    scores = {}
    for sym, bars in snapshot.bars.items():
        if len(bars) < LOOKBACK + 1:
            continue
        close = bars["close"].to_numpy(dtype=float)
        base = close[-LOOKBACK - 1]
        if base <= 0:
            continue
        scores[sym] = float(close[-1] / base - 1.0)

    picked = sorted(scores, key=lambda s: scores[s])[:TOP_N]
    if not picked:
        return {}
    weight = 1.0 / len(picked)
    return {sym: weight for sym in picked}`,
    tips: [
      "Sorted ascending selects the biggest recent losers; use reverse=True for momentum.",
      "Weekly cadence reduces strategy calls ~5x vs daily while still reacting to a 5-day signal.",
      "Returning {} when no name has enough history is valid 100% cash; check diagnostics.strategy_runner.empty_weight_days if unexpected.",
    ],
  },
  {
    id: "S4",
    title: "Load a saved ML model read-only in a strategy",
    category: "ML",
    environment: "Strategy Console",
    summary:
      "Use a notebook-trained artifact inside on_rebalance: build a bounded panel, load the frozen model by name and convert scores into target weights.",
    code: String.raw`# Strategy Console: score the current cross-section with a frozen notebook-trained model.
MODEL_NAME = "tsx_ridge_21d"
WARMUP_DAYS = 560
REBALANCE_FREQUENCY = "monthly"
MAX_HISTORY = 360
TOP_N = 10

def on_rebalance(snapshot):
    bars = {}
    for sym, df in snapshot.bars.items():
        if df is None or len(df) < 130:
            continue
        cols = ["close", "volume"] if "volume" in df.columns else ["close"]
        bars[sym] = df[cols].iloc[-MAX_HISTORY:]
    if len(bars) < 2:
        return {}

    panel = ml.build_panel(bars, feature_windows=(5, 21, 63), label_horizon=21)
    if panel.empty:
        return {}
    try:
        model = ml.load_model(MODEL_NAME)
    except KeyError:
        return {}
    return model.weights(panel, as_of=snapshot.as_of, top_n=TOP_N, gross=1.0)`,
    tips: [
      "The strategy sandbox exposes ml.load_model and ml.list_models read-only — there is no ml.save_model in strategy code.",
      "Keep feature_windows / label_horizon / include_volume aligned with the saved model's feature_columns_.",
      "Loaded models reject .fit(...) with RuntimeError; retrain in Research Lab if the model is missing or stale.",
    ],
  },
  {
    id: "S5",
    title: "Continuous futures &ES trend with auto roll",
    category: "Futures",
    environment: "Strategy Console · Fixed symbols: &ES",
    summary:
      "Trade the continuous S&P 500 futures alias &ES with a 200-day trend filter; the accounting engine selects the dated contract and rolls using Settings or per-strategy overrides.",
    code: String.raw`# Trade continuous &ES via a 200-day trend filter; engine picks/rolls dated contract.
WARMUP_DAYS = 320
REBALANCE_FREQUENCY = "monthly"
STRATEGY_SETTINGS = {
    "futures_contract_offset": 0,          # 0 = front, 1 = next deferred
    "futures_roll_days_before_expiry": 5,  # roll before expiry/first notice
}
MA_WINDOW = 200

def on_rebalance(snapshot):
    if "&ES" not in snapshot.bars:
        return {}
    bars = snapshot.bars["&ES"]
    if bars is None or len(bars) < MA_WINDOW:
        return {}
    close = bars["close"].to_numpy(dtype=float)
    window = close[-MA_WINDOW:]
    if window[-1] > window.mean():
        return {"&ES": 0.25}     # target weight on the continuous alias
    return {}`,
    tips: [
      "Choose Fixed symbols (advanced) and enter &ES as the universe.",
      "The continuous alias is signal-only: accounting resolves dated Norgate contracts, sizes with point_value, rolls with futures_roll events and per-contract margin. Routing a continuous alias directly is rejected with continuous_futures_not_tradable.",
      "Set futures_contract_offset=1 to hold the next deferred contract for longer-dated exposure; roll days come from Settings or STRATEGY_SETTINGS.",
    ],
  },
  {
    id: "S6",
    title: "Per-run STRATEGY_SETTINGS and liquidity screen",
    category: "Strategy",
    environment: "Strategy Console",
    summary:
      "Screen out low-price/low-ADV names in code and demonstrate literal per-run Settings overrides without touching global Settings.",
    code: String.raw`# Monthly equal weight after a simple price/ADV screen; overrides apply to this run only.
WARMUP_DAYS = 45
REBALANCE_FREQUENCY = "monthly"
STRATEGY_SETTINGS = {
    "max_gross_leverage": 1.0,
    "min_cash_pct": 0.05,
    "max_participation_rate": 0.02,
    "min_price": 2.0,
    "min_adv_dollars": 2_000_000.0,
}
MIN_PRICE = 2.0
MIN_ADV_DOLLARS = 2_000_000.0

def on_rebalance(snapshot):
    picked = []
    for sym, bars in snapshot.bars.items():
        if len(bars) < 30 or "volume" not in bars.columns:
            continue
        close = bars["close"].to_numpy(dtype=float)
        volume = bars["volume"].to_numpy(dtype=float)
        if close[-1] < MIN_PRICE:
            continue
        adv = float(np.mean(close[-30:] * volume[-30:]))
        if adv < MIN_ADV_DOLLARS:
            continue
        picked.append(sym)
    if not picked:
        return {}
    weight = 1.0 / len(picked)
    return {sym: weight for sym in picked}`,
    tips: [
      "STRATEGY_SETTINGS must be a literal dict parsed without executing code; unknown keys raise StrategySettingsError.",
      "In multi-sleeve books, global book execution/cash settings stay global; each sleeve controls its own cadence and warmup/lookback declared in code.",
      "Settings-level min price/ADV filters and ADV caps also apply to opening orders; inspect rejections and diagnostics.execution_capacity if names are being clipped.",
    ],
  },
  {
    id: "A1",
    title: "Accounting backtest job, result read and export",
    category: "API",
    environment: "REST API — accounting",
    summary:
      "Start a ledger-backed validation backtest on a project split, poll the job, then read the stored result and export a PDF template.",
    code: String.raw`POST /api/accounting/backtest/start
Content-Type: application/json

{
  "name": "Momentum validation",
  "code": "def on_rebalance(snapshot):\n    ...",
  "universe_index": "S&P TSX 60",
  "start": "2025-06-02",
  "end": "2026-03-04",
  "project_id": "<project-id>",
  "split_stage": "train"
}

GET /api/accounting/jobs/{job_id}
GET /api/accounting/runs/{run_id}
GET /api/accounting/runs/{run_id}/export?format=pdf&template=board_review`,
    tips: [
      "Provide exactly one of symbols or universe_index; with split_stage the request dates must exactly equal that project split window.",
      "Use /run for a synchronous response or /start for a {job_id} polled through /api/accounting/jobs/{job_id}.",
      "Only the latest run is stored; a new successful run replaces previous artifacts. PDF templates: board_review, ic_pack, fact_sheet.",
    ],
  },
  {
    id: "O1",
    title: "Target-TE optimize request (Validation)",
    category: "Optimization",
    environment: "API — POST /api/accounting/optimize",
    summary:
      "Request walk-forward target-TE optimization with sleeve bounds, monthly allocation re-solves and a project Validation split.",
    code: String.raw`POST /api/accounting/optimize
Content-Type: application/json

{
  "name": "Layered portfolio validation optimization",
  "sleeves": [
    {
      "name": "Alpha Momentum",
      "code": "def on_rebalance(snapshot):\n    ...",
      "symbols": null,
      "universe_index": "S&P TSX 60",
      "weight": 0.6
    },
    {
      "name": "Beta Core",
      "code": "def on_rebalance(snapshot):\n    ...",
      "symbols": null,
      "universe_index": "S&P TSX 60",
      "weight": 0.4
    }
  ],
  "start": "2026-03-05",
  "end": "2026-07-21",
  "target_tracking_error": 0.05,
  "allocation_rebalance_frequency": "monthly",
  "bounds": {
    "Alpha Momentum": [0.0, 0.8],
    "Beta Core": [0.2, 1.0]
  },
  "project_id": "<project-id>",
  "split_stage": "validation"
}`,
    tips: [
      "Replace placeholder code strings; bounds keys must match sleeve names. max_gross_leverage and min_cash_pct come from Settings (or single-sleeve STRATEGY_SETTINGS).",
      "target_tracking_error is annualized ex-ante TE; the UI sends percent / 100. Use /optimize/start to get a job_id and poll GET /api/accounting/jobs/{job_id}.",
      "Validation optimization with project_id + split_stage='validation' records its mode, target TE and allocation frequency for the one-time OOS optimization path.",
      "Strategies optimize only at allocation_rebalance_frequency using returns strictly before each decision date; allocations execute T+1 close and the final blend is re-simulated by the ledger engine.",
    ],
  },
  {
    id: "O2",
    title: "Interpret optimization diagnostics: weight history and TE",
    category: "Optimization",
    environment: "API — response handling (JSON / Python)",
    summary:
      "Read diagnostics.optimization from the response: walk-forward weight_history, target vs ex-ante vs realized ex-post TE, and per-sleeve diagnostics.",
    code: String.raw`# resp is the JSON body returned by POST /api/accounting/optimize.
opt = resp["diagnostics"]["optimization"]

print("target:", opt["target_tracking_error"],
      "ex-ante avg/max:", opt["ex_ante_tracking_error_avg"],
      opt["ex_ante_tracking_error_max"],
      "ex-post:", opt.get("ex_post_tracking_error"))
print("basis:", opt["te_basis"],
      "benchmark:", opt.get("benchmark_symbol"),
      "ex-post benchmark:", opt.get("ex_post_benchmark_symbol"))

for row in opt["weight_history"]:
    print(row["decision_date"], "->", row["execution_date"],
          row["reason"], row["weights"],
          "TE:", row["ex_ante_tracking_error"],
          "obs:", row["estimation_observations"],
          row["te_basis"])

for name, m in opt["sleeve_metrics"].items():
    print(name, "weight:", m["weight_latest"],
          "Sharpe:", m["sharpe"],
          "IR:", m["information_ratio"],
          "active risk:", m["active_risk_annualized"])`,
    tips: [
      "weight_history.reason is 'solved', 'initial_weights' (first seed decision) or 'fallback_previous_weights' (fewer than 5 observations or solver fallback). Each row also carries weight_changes, expected_return_annualized, expected_volatility_annualized, estimation_start/end, benchmark_symbol and target_tracking_error.",
      "Ex-ante TE is forecast at decision time using daily Ledoit-Wolf shrinkage covariance from sleeve returns strictly before decision_date. te_basis is 'benchmark_tracking_error' when all sleeves share one index universe (joint covariance includes the index total-return benchmark), else 'portfolio_volatility'.",
      "ex_post_tracking_error is the realized blended-vs-benchmark TE from benchmark.comparison.tracking_error (ex_post_benchmark_symbol is benchmark.symbol). It can differ from the ex-ante target because weights update walk-forward and execution uses whole shares, costs and cash.",
      "sleeve_metrics also includes final_nav, total_return, annualized_return/vol, weight_average/min/max, active_return_annualized and approximate fundamental-law diagnostics information_coefficient, breadth, effective_breadth, implied_information_ratio.",
    ],
  },
];

/* --------------------------------------------------------------------------------------------
 * Gotchas & limits
 * ------------------------------------------------------------------------------------------ */

const GOTCHAS: { symptom: string; cause: string; fix: string }[] = [
  {
    symptom: "NameError: name 'data' is not defined in Strategy Console",
    cause: "data helpers exist only in Research Lab notebooks; strategies receive snapshot.bars only.",
    fix: "Do data research in Research Lab; use snapshot.bars inside on_rebalance.",
  },
  {
    symptom: "ImportError: imports are not allowed … / KeyError: '__import__'",
    cause: "Arbitrary imports are blocked. Notebook safe builtins have no __import__; the strategy shim only permits numpy/pandas module roots for lazy internal ops.",
    fix: "Use injected pd, np, data, ml, plot. No requests/os/math/import statements.",
  },
  {
    symptom: "AttributeError / KeyError on an optional column",
    cause: "Optional columns depend on asset class and vendor data (volume, adj_*, turnover, open_interest, delivery_month).",
    fix: "Guard column presence with if 'volume' in df.columns and skip symbols lacking required data.",
  },
  {
    symptom: "PermissionError: … beyond the current project data limit … OOS data is locked",
    cause: "Notebook/explorer data is capped at Validation end while building and while frozen before oos_evaluated is recorded.",
    fix: "Use dates <= Validation end while building; complete freeze + the one-time OOS evaluation for normal OOS inspection.",
  },
  {
    symptom: "Requested dates … do not match project validation window",
    cause: "project_id + split_stage requires request dates to equal that split window exactly.",
    fix: "Use the project's exact split dates from GET /api/projects/{id}, or omit split_stage for dates that end before OOS start while building.",
  },
  {
    symptom: "Backtest starts later than requested / Warmup start adjusted",
    cause: "WARMUP_DAYS asks for more pre-start history than the data source covers; effective start shifts to data_coverage_start + warmup.",
    fix: "Lower WARMUP_DAYS, choose a later start or wider end, and check diagnostics.warmup.",
  },
  {
    symptom: "Run errors: not enough price history for warmup",
    cause: "After warmup resolution the effective start is on or after the requested end.",
    fix: "Widen the date range, move the start later, or reduce WARMUP_DAYS/lookback_days.",
  },
  {
    symptom: "Flat / low-exposure result with a Liquidity / capacity limited banner",
    cause: "Whole-share rounding, ADV participation cap, residual expiry, min price/ADV filters, or illiquid small caps at large AUM.",
    fix: "Check Rejections & Execution Exceptions and diagnostics.execution_capacity; adjust AUM, filters, universe or residual carry.",
  },
  {
    symptom: "on_rebalance returns a Series/list and the run fails",
    cause: "The contract requires a plain dict[str, float].",
    fix: "Return weights.to_dict() or construct a dict instead.",
  },
  {
    symptom: "RuntimeError: Loaded ML model artifacts are read-only; create a new CrossSectionalModel to retrain.",
    cause: "Calling .fit() on a model returned by ml.load_model.",
    fix: "Train a new ml.CrossSectionalModel in Research Lab; use loaded artifacts only for predict_scores / weights / evaluate.",
  },
  {
    symptom: "ml.save_model missing in a strategy or frozen notebook",
    cause: "Strategy sandbox never exposes save_model; frozen/deployed project notebooks use the read-only ML namespace.",
    fix: "Train and save while the project is building; use ml.load_model read-only in strategy code.",
  },
  {
    symptom: "Notebook df['close'] differs from strategy snapshot.bars[sym]['close']",
    cause: "data.bars(adjusted=False) returns raw OHLC plus adj_*; strategy snapshot OHLC is CAPITAL-adjusted.",
    fix: "Use adjusted=True in notebooks (or adj_close) when matching strategy signal prices.",
  },
  {
    symptom: "Continuous &ES errors / continuous_futures_not_tradable",
    cause: "Missing futures contract list/entitlement, alias typo, or routing a continuous alias directly where only dated contracts are routable.",
    fix: "Use fixed symbols ['&ES'] in the strategy universe, ensure futures entitlement, configure futures_contract_offset/roll days; accounting resolves rolls.",
  },
  {
    symptom: "OOS optimization rejected: run a Validation optimization first or match recorded settings",
    cause: "A frozen optimize OOS request requires a recorded Validation optimization on the project and must match its recorded optimize_mode, target_tracking_error and allocation_rebalance_frequency.",
    fix: "Run optimize on the Validation window while building with project_id + split_stage='validation'; for OOS pass the exact recorded values, or use fixed-layer one-time OOS in Portfolio & Layers.",
  },
  {
    symptom: "Project dates return 409 / no unfreeze",
    cause: "Dates are immutable at creation; freeze/deploy are irreversible; there is no OOS reset.",
    fix: "Choose dates carefully at creation; create a new project if different splits are needed.",
  },
  {
    symptom: "Strategy run slow or hitting the deadline",
    cause: "Large universe + daily cadence + chained pandas transforms per symbol per day, or a single unbounded loop inside on_rebalance.",
    fix: "Bound lookback windows, convert once to NumPy, lower REBALANCE_FREQUENCY if the signal allows, raise norgate_max_workers, and avoid unbounded loops/allocations.",
  },
];

const REFERENCES: { path: string; blurb: string }[] = [
  { path: "docs/FUNCTIONS_EXAMPLES.md", blurb: "Markdown reference: function/API coverage, worked examples, performance practices and gotchas." },
  { path: "docs/WRITING_STRATEGIES.md", blurb: "How to write on_rebalance code, timing contract and strategy patterns." },
  { path: "docs/ML_FRAMEWORK.md", blurb: "ml helper API, cross-sectional models and plain-JSON model artifacts." },
  { path: "docs/ACCOUNTING.md", blurb: "Ledger engine, whole-share execution, cash, shorts, futures and Norgate data." },
  { path: "docs/API.md", blurb: "REST endpoint reference for research, accounting, settings, libraries and exports." },
  { path: "docs/USER_GUIDE.md", blurb: "Full human operator guide and FAQ." },
];

/* --------------------------------------------------------------------------------------------
 * UI components
 * ------------------------------------------------------------------------------------------ */

function copyText(text: string): Promise<void> {
  if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
    return navigator.clipboard.writeText(text);
  }
  if (typeof document !== "undefined") {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    document.execCommand("copy");
    document.body.removeChild(area);
  }
  return Promise.resolve();
}

function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);

  const onCopy = async () => {
    try {
      await copyText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  };

  return (
    <button
      type="button"
      onClick={() => void onCopy()}
      className="shrink-0 rounded px-2.5 py-1 text-[10.5px] transition-colors"
      style={{
        background: copied ? "rgba(12, 163, 12, 0.16)" : "var(--panel)",
        color: copied ? "var(--status-good)" : "var(--series-1)",
        border: "1px solid var(--border)",
      }}
    >
      {copied ? "Copied ✓" : label}
    </button>
  );
}

function CodeBlock({
  code,
  label = "Code",
  showCopy = true,
  maxHeightClass = "max-h-[520px]",
}: {
  code: string;
  label?: string;
  showCopy?: boolean;
  maxHeightClass?: string;
}) {
  return (
    <div className="overflow-hidden rounded border" style={{ borderColor: "var(--border)", background: "var(--plane)" }}>
      <div
        className="flex items-center justify-between gap-2 border-b px-3 py-2"
        style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
      >
        <span className="truncate text-[10px] font-medium uppercase tracking-wide" style={{ color: "var(--text-muted)" }}>
          {label}
        </span>
        {showCopy && <CopyButton text={code} />}
      </div>
      <pre
        className={`tabular overflow-auto p-4 text-[11px] leading-relaxed ${maxHeightClass}`}
        style={{ color: "var(--text-secondary)" }}
      >
        <code>{code}</code>
      </pre>
    </div>
  );
}

function Section({
  id,
  eyebrow,
  title,
  description,
  children,
}: {
  id: string;
  eyebrow: string;
  title: string;
  description?: string;
  children: ReactNode;
}) {
  return (
    <section id={id} className="panel p-5 sm:p-6" style={{ scrollMarginTop: 16 }}>
      <div className="mb-5">
        <div className="panel-label">{eyebrow}</div>
        <h2 className="mt-1 text-[17px] font-semibold tracking-tight">{title}</h2>
        {description && (
          <p className="mt-2 max-w-4xl text-[12px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
            {description}
          </p>
        )}
      </div>
      {children}
    </section>
  );
}

function FunctionEntryCard({
  entry,
  accent,
  open,
  onToggle,
}: {
  entry: FnEntry;
  accent: string;
  open: boolean;
  onToggle: () => void;
}) {
  return (
    <div
      className="rounded border"
      style={{
        borderColor: open ? "var(--border-strong)" : "var(--border)",
        background: "var(--panel-raised)",
      }}
    >
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        className="flex w-full items-start justify-between gap-4 px-4 py-4 text-left sm:px-5"
      >
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <code className="tabular text-[12.5px] font-semibold" style={{ color: accent }}>
              {entry.name}
            </code>
            <span
              className="rounded px-1.5 py-0.5 text-[10px]"
              style={{ background: "var(--panel)", color: "var(--text-muted)", border: "1px solid var(--border)" }}
            >
              {entry.kind}
            </span>
          </div>
          <p className="mt-1.5 max-w-3xl text-[12px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
            {entry.summary}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {entry.returns && (
            <span
              className="tabular hidden max-w-[230px] truncate rounded px-2 py-1 text-[10px] sm:inline-block"
              style={{ background: "var(--panel)", color: "var(--text-muted)" }}
              title={entry.returns}
            >
              {entry.returns}
            </span>
          )}
          <span
            className="flex h-6 w-6 items-center justify-center rounded text-[13px]"
            style={{
              background: "var(--panel)",
              color: open ? accent : "var(--text-muted)",
              border: "1px solid var(--border)",
            }}
          >
            {open ? "−" : "+"}
          </span>
        </div>
      </button>

      {open && (
        <div className="border-t px-4 py-5 sm:px-5">
          <div className="grid gap-5 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,0.95fr)]">
            <div className="min-w-0">
              <div className="mb-1.5 flex items-center justify-between gap-2">
                <div className="panel-label">Signature</div>
                <CopyButton text={entry.signature} label="Copy" />
              </div>
              <pre
                className="tabular overflow-x-auto rounded border p-3 text-[11px] leading-relaxed"
                style={{ borderColor: "var(--border)", background: "var(--plane)", color: "var(--text-secondary)" }}
              >
                <code>{entry.signature}</code>
              </pre>

              {entry.params && entry.params.length > 0 && (
                <div className="mt-4">
                  <div className="panel-label mb-2">Parameters</div>
                  <div className="flex flex-col gap-2">
                    {entry.params.map((param) => (
                      <div
                        key={param.label}
                        className="rounded border px-3 py-2"
                        style={{ borderColor: "var(--border)", background: "var(--panel)" }}
                      >
                        <code className="tabular text-[11px] font-medium" style={{ color: "var(--text-primary)" }}>
                          {param.label}
                        </code>
                        <p className="mt-1 text-[11px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
                          {param.desc}
                        </p>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>

            <div className="min-w-0">
              {entry.returns && (
                <div>
                  <div className="panel-label mb-1.5">Returns</div>
                  <div
                    className="rounded border px-3 py-2 text-[11px] leading-relaxed"
                    style={{ borderColor: "var(--border)", background: "var(--panel)", color: "var(--text-secondary)" }}
                  >
                    {entry.returns}
                  </div>
                </div>
              )}
              <div className={entry.returns ? "mt-4" : ""}>
                <div className="panel-label mb-2">Notes</div>
                <ul
                  className="flex list-disc flex-col gap-1.5 pl-4 text-[11.5px] leading-relaxed"
                  style={{ color: "var(--text-secondary)" }}
                >
                  {entry.notes.map((note) => (
                    <li key={note}>{note}</li>
                  ))}
                </ul>
              </div>
            </div>
          </div>

          {entry.example && (
            <div className="mt-5">
              <CodeBlock code={entry.example} label="Compact example" maxHeightClass="max-h-[320px]" />
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function ExampleCard({
  example,
  open,
  onToggle,
}: {
  example: Example;
  open: boolean;
  onToggle: () => void;
}) {
  const accent = EXAMPLE_ACCENT[example.category];

  return (
    <article
      className="rounded border p-4 sm:p-5"
      style={{
        borderColor: open ? "var(--border-strong)" : "var(--border)",
        background: "var(--panel-raised)",
      }}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span
              className="tabular rounded px-2 py-0.5 text-[10.5px] font-semibold"
              style={{ background: "var(--panel)", color: "var(--text-primary)" }}
            >
              {example.id}
            </span>
            <span
              className="rounded px-2 py-0.5 text-[10.5px]"
              style={{ background: "var(--panel)", color: accent }}
            >
              {example.category}
            </span>
            <span className="text-[10.5px] uppercase tracking-wide" style={{ color: "var(--text-muted)" }}>
              {example.environment}
            </span>
          </div>
          <h3 className="mt-2 text-[14px] font-semibold tracking-tight">{example.title}</h3>
          <p className="mt-1.5 max-w-4xl text-[12px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
            {example.summary}
          </p>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <CopyButton text={example.code} label="Copy code" />
          <button
            type="button"
            onClick={onToggle}
            aria-expanded={open}
            className="rounded border px-3 py-1.5 text-[11px] transition-colors"
            style={{
              borderColor: "var(--border)",
              background: open ? "var(--panel)" : "var(--series-1)",
              color: open ? "var(--text-secondary)" : "var(--plane)",
            }}
          >
            {open ? "Hide code" : "Show code"}
          </button>
        </div>
      </div>

      {open && (
        <div className="mt-4">
          <CodeBlock code={example.code} label={example.environment} showCopy={false} maxHeightClass="max-h-[520px]" />
        </div>
      )}

      {example.tips.length > 0 && (
        <div
          className="mt-4 rounded border px-4 py-3"
          style={{ borderColor: "var(--border)", background: "var(--panel)" }}
        >
          <div className="panel-label mb-1.5">Notes</div>
          <ul
            className="flex list-disc flex-col gap-1.5 pl-4 text-[11.5px] leading-relaxed"
            style={{ color: "var(--text-muted)" }}
          >
            {example.tips.map((tip) => (
              <li key={tip}>{tip}</li>
            ))}
          </ul>
        </div>
      )}
    </article>
  );
}

/* --------------------------------------------------------------------------------------------
 * Page
 * ------------------------------------------------------------------------------------------ */

export default function GuideExamplesPage() {
  const [query, setQuery] = useState("");
  const [fnCategory, setFnCategory] = useState<"all" | CategoryId>("all");
  const [exampleCategory, setExampleCategory] = useState<"all" | ExampleCategory>("all");
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [openExamples, setOpenExamples] = useState<Set<string>>(new Set());
  const [activeSection, setActiveSection] = useState("functions");

  const normalizedQuery = query.trim().toLowerCase();

  const totalFunctionCount = useMemo(
    () => FN_CATEGORIES.reduce((total, category) => total + category.entries.length, 0),
    []
  );

  const visibleCategories = useMemo(
    () =>
      FN_CATEGORIES.filter((category) => fnCategory === "all" || category.id === fnCategory)
        .map((category) => ({
          ...category,
          entries: category.entries.filter((entry) => {
            if (!normalizedQuery) return true;
            const paramText = (entry.params ?? []).map((p) => `${p.label} ${p.desc}`).join(" ");
            const hay = [
              entry.name,
              entry.kind,
              entry.summary,
              entry.signature,
              entry.returns ?? "",
              entry.notes.join(" "),
              entry.example ?? "",
              paramText,
            ]
              .join(" ")
              .toLowerCase();
            return hay.includes(normalizedQuery);
          }),
        }))
        .filter((category) => category.entries.length > 0),
    [fnCategory, normalizedQuery]
  );

  const visibleEntryIds = useMemo(
    () => visibleCategories.flatMap((category) => category.entries.map((entry) => entry.id)),
    [visibleCategories]
  );

  const functionMatchCount = visibleEntryIds.length;

  const visibleExamples = useMemo(
    () =>
      EXAMPLES.filter((example) => {
        if (exampleCategory !== "all" && example.category !== exampleCategory) return false;
        if (!normalizedQuery) return true;
        const hay = [
          example.id,
          example.title,
          example.category,
          example.environment,
          example.summary,
          example.code,
          example.tips.join(" "),
        ]
          .join(" ")
          .toLowerCase();
        return hay.includes(normalizedQuery);
      }),
    [exampleCategory, normalizedQuery]
  );

  const exampleCountFor = (id: "all" | ExampleCategory) =>
    id === "all" ? EXAMPLES.length : EXAMPLES.filter((example) => example.category === id).length;

  const expandVisibleEntries = () =>
    setExpanded((prev) => {
      const next = new Set(prev);
      visibleEntryIds.forEach((id) => next.add(id));
      return next;
    });

  const expandVisibleExamples = () =>
    setOpenExamples((prev) => {
      const next = new Set(prev);
      visibleExamples.forEach((example) => next.add(example.id));
      return next;
    });

  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-5">
      {/* Breadcrumb + tabs */}
      <div className="panel flex flex-wrap items-center justify-between gap-3 px-4 py-3">
        <nav aria-label="Guides breadcrumb" className="flex flex-wrap items-center gap-2 text-[11.5px]">
          <Link href="/guides" className="rounded px-1.5 py-0.5 transition-colors" style={{ color: "var(--series-1)" }}>
            Guides
          </Link>
          <span style={{ color: "var(--text-muted)" }}>/</span>
          <span aria-current="page" className="font-medium" style={{ color: "var(--text-primary)" }}>
            Functions &amp; Examples
          </span>
        </nav>
        <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="Guide sections">
          <Link
            href="/guides"
            className="rounded px-3 py-1.5 text-[11px] transition-colors"
            style={{ background: "var(--panel-raised)", color: "var(--text-secondary)" }}
          >
            Overview
          </Link>
          <Link
            href="/guides/examples"
            aria-current="page"
            className="rounded px-3 py-1.5 text-[11px] font-medium"
            style={{ background: "var(--series-1)", color: "var(--plane)" }}
          >
            Functions &amp; Examples
          </Link>
          <Link
            href="/guides/api"
            className="rounded px-3 py-1.5 text-[11px] transition-colors"
            style={{ background: "var(--panel-raised)", color: "var(--text-secondary)" }}
          >
            API &amp; Examples
          </Link>
        </div>
      </div>

      {/* Hero */}
      <section className="panel overflow-hidden">
        <div
          className="border-b px-5 py-6 sm:px-6"
          style={{
            borderColor: "var(--border)",
            background:
              "radial-gradient(1100px 320px at 0% 0%, rgba(57, 135, 229, 0.14), transparent 62%), radial-gradient(700px 220px at 100% 0%, rgba(25, 158, 112, 0.10), transparent 65%)",
          }}
        >
          <div className="grid gap-6 xl:grid-cols-[minmax(0,1.25fr)_minmax(0,0.75fr)] xl:items-start">
            <div className="min-w-0">
              <div className="panel-label mb-2">Guide · Functions &amp; examples</div>
              <h1 className="text-2xl font-semibold tracking-tight sm:text-[26px]">Functions &amp; Examples</h1>
              <p className="mt-3 max-w-3xl text-[13px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                A searchable reference for Research Lab notebooks, the Strategy Console runtime, the accounting
                optimizer and platform APIs — plus copyable worked examples. Filter by category or search across
                signatures, parameters, return shapes and notes.
              </p>
              <div className="mt-4 flex flex-wrap items-center gap-2">
                {QUICK_LINKS.map((link) => (
                  <Link
                    key={link.href}
                    href={link.href}
                    className="rounded border px-3 py-1.5 text-[11.5px] transition-colors"
                    style={{
                      borderColor: "var(--border)",
                      background: "var(--panel)",
                      color: "var(--text-secondary)",
                    }}
                  >
                    {link.label}
                  </Link>
                ))}
              </div>
              <div className="mt-4 text-[11px]" style={{ color: "var(--text-muted)" }}>
                <b style={{ color: "var(--text-primary)" }}>{totalFunctionCount}</b> reference entries ·{" "}
                <b style={{ color: "var(--text-primary)" }}>{EXAMPLES.length}</b> worked examples · Markdown companion:{" "}
                <code className="tabular">docs/FUNCTIONS_EXAMPLES.md</code>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              {AT_A_GLANCE.map((item) => (
                <div
                  key={item.label}
                  className="rounded border p-3.5"
                  style={{ borderColor: "var(--border)", background: "var(--panel)" }}
                >
                  <div className="flex items-center gap-2">
                    <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: item.tone }} />
                    <div className="text-[10.5px] font-semibold uppercase tracking-wide" style={{ color: item.tone }}>
                      {item.label}
                    </div>
                  </div>
                  <p className="mt-2 text-[11px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                    {item.text}
                  </p>
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-[220px_minmax(0,1fr)]">
        {/* Desktop sticky TOC */}
        <aside className="hidden xl:block">
          <div className="panel sticky top-4 p-3">
            <div className="panel-label px-2 pb-2 pt-1">On this page</div>
            <nav className="flex flex-col gap-0.5">
              {TOC.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => jumpTo(item.id, setActiveSection)}
                  className="block rounded-r px-2 py-1.5 text-left text-[11.5px] transition-colors"
                  style={{
                    color: activeSection === item.id ? "var(--text-primary)" : "var(--text-muted)",
                    background: activeSection === item.id ? "var(--panel-raised)" : "transparent",
                    borderLeft:
                      activeSection === item.id ? "2px solid var(--series-1)" : "2px solid transparent",
                  }}
                >
                  {item.label}
                </button>
              ))}
            </nav>

            <div className="mt-4 border-t px-2 pt-3" style={{ borderColor: "var(--border)" }}>
              <div className="panel-label mb-2">Reference categories</div>
              <div className="flex flex-col gap-0.5">
                <button
                  type="button"
                  onClick={() => {
                    setFnCategory("all");
                    jumpTo("functions", setActiveSection);
                  }}
                  className="flex items-center justify-between gap-2 rounded px-2 py-1.5 text-left text-[11px] transition-colors"
                  style={{
                    background: fnCategory === "all" ? "var(--panel-raised)" : "transparent",
                    color: fnCategory === "all" ? "var(--text-primary)" : "var(--text-muted)",
                  }}
                >
                  <span>All functions</span>
                  <span className="tabular text-[10px]">{totalFunctionCount}</span>
                </button>
                {FN_CATEGORIES.map((category) => (
                  <button
                    key={category.id}
                    type="button"
                    onClick={() => {
                      setFnCategory(category.id);
                      jumpTo("functions", setActiveSection);
                    }}
                    className="flex items-center justify-between gap-2 rounded px-2 py-1.5 text-left text-[11px] transition-colors"
                    style={{
                      background: fnCategory === category.id ? "var(--panel-raised)" : "transparent",
                      color: fnCategory === category.id ? "var(--text-primary)" : "var(--text-muted)",
                    }}
                  >
                    <span className="flex min-w-0 items-center gap-2">
                      <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: category.accent }} />
                      <span className="truncate">{category.tabLabel}</span>
                    </span>
                    <span className="tabular text-[10px]">{category.entries.length}</span>
                  </button>
                ))}
              </div>
            </div>

            <div
              className="mt-4 border-t px-2 pt-3 text-[10px] leading-relaxed"
              style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
            >
              Single-operator research sandboxes, not a hard security boundary. Simulated results — not investment
              advice. Live Paper is IBKR paper-only.
            </div>
          </div>
        </aside>

        {/* Content */}
        <div className="flex min-w-0 flex-col gap-5">
          {/* Mobile section nav */}
          <div className="panel flex flex-wrap gap-1.5 p-2.5 xl:hidden">
            {TOC.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => jumpTo(item.id, setActiveSection)}
                className="rounded px-2.5 py-1.5 text-[10.5px]"
                style={{
                  background: activeSection === item.id ? "var(--series-1)" : "var(--panel-raised)",
                  color: activeSection === item.id ? "var(--plane)" : "var(--text-secondary)",
                }}
              >
                {item.label}
              </button>
            ))}
          </div>

          {/* 01 Reference */}
          <Section
            id="functions"
            eyebrow="01 · Reference"
            title="Searchable functions & APIs"
            description="Browse by category or search signatures, parameters, return shapes and rules across the Research DataAPI, notebook runtime and ml.* framework, Strategy Console contract, accounting optimizer and platform operations. The search box filters worked examples below too."
          >
            <div
              className="rounded border p-4"
              style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
            >
              <div className="flex flex-wrap items-center gap-2">
                <input
                  className="input flex-1"
                  style={{ minWidth: 220 }}
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Search functions, signatures, columns, modes… e.g. data.bars, label_date, target_tracking_error"
                  aria-label="Search functions and examples"
                />
                {query && (
                  <button
                    type="button"
                    onClick={() => setQuery("")}
                    className="rounded px-3 py-1.5 text-[11px]"
                    style={{ background: "var(--panel)", color: "var(--text-secondary)", border: "1px solid var(--border)" }}
                  >
                    Clear
                  </button>
                )}
              </div>
              <p className="mt-2 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                Search matches names, signatures, parameters, returns, notes and example snippets. It applies to the
                worked examples section as well.
              </p>

              <div className="mt-3.5 flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => setFnCategory("all")}
                  className="rounded px-2.5 py-1.5 text-[11px]"
                  style={{
                    background: fnCategory === "all" ? "var(--series-1)" : "var(--panel)",
                    color: fnCategory === "all" ? "var(--plane)" : "var(--text-secondary)",
                    border: "1px solid var(--border)",
                  }}
                >
                  All ({totalFunctionCount})
                </button>
                {FN_CATEGORIES.map((category) => (
                  <button
                    key={category.id}
                    type="button"
                    onClick={() => setFnCategory(category.id)}
                    className="rounded px-2.5 py-1.5 text-[11px]"
                    style={{
                      background: fnCategory === category.id ? category.accent : "var(--panel)",
                      color: fnCategory === category.id ? "var(--plane)" : "var(--text-secondary)",
                      border: "1px solid var(--border)",
                    }}
                  >
                    {category.tabLabel} ({category.entries.length})
                  </button>
                ))}
              </div>

              <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t pt-3" style={{ borderColor: "var(--border)" }}>
                <div className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                  Showing <b style={{ color: "var(--text-primary)" }}>{functionMatchCount}</b> of {totalFunctionCount}{" "}
                  entries
                  {normalizedQuery ? ` for “${query.trim()}”` : ""}.
                </div>
                <div className="flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    onClick={expandVisibleEntries}
                    className="rounded px-2.5 py-1 text-[10.5px]"
                    style={{ background: "var(--panel)", color: "var(--text-secondary)", border: "1px solid var(--border)" }}
                  >
                    Expand visible
                  </button>
                  <button
                    type="button"
                    onClick={() => setExpanded(new Set())}
                    className="rounded px-2.5 py-1 text-[10.5px]"
                    style={{ background: "var(--panel)", color: "var(--text-muted)", border: "1px solid var(--border)" }}
                  >
                    Collapse all
                  </button>
                </div>
              </div>
            </div>

            <div className="mt-5 flex flex-col gap-6">
              {visibleCategories.length === 0 && (
                <div
                  className="rounded border p-5 text-[12px]"
                  style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
                >
                  No functions match that search/filter. Try clearing the search or selecting All.
                </div>
              )}
              {visibleCategories.map((category) => (
                <div key={category.id}>
                  <div className="mb-3 flex flex-wrap items-start justify-between gap-3 px-1">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: category.accent }} />
                        <h3 className="text-[13.5px] font-semibold" style={{ color: category.accent }}>
                          {category.title}
                        </h3>
                      </div>
                      <p className="mt-1.5 max-w-4xl text-[11.5px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
                        {category.blurb}
                      </p>
                    </div>
                    <span className="tabular shrink-0 rounded px-2 py-1 text-[10px]" style={{ background: "var(--panel-raised)", color: "var(--text-muted)" }}>
                      {category.entries.length} {category.entries.length === 1 ? "entry" : "entries"}
                    </span>
                  </div>
                  <div className="flex flex-col gap-3">
                    {category.entries.map((entry) => (
                      <FunctionEntryCard
                        key={entry.id}
                        entry={entry}
                        accent={category.accent}
                        open={expanded.has(entry.id)}
                        onToggle={() => setExpanded((prev) => toggleKey(prev, entry.id))}
                      />
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </Section>

          {/* 02 Worked examples */}
          <Section
            id="examples"
            eyebrow="02 · Worked examples"
            title="Worked examples library"
            description="Copy-pasteable examples for Research Lab notebooks, Strategy Console code and the accounting API. Every snippet uses only injected objects and safe builtins; filter by category or search by keyword. Code blocks stay compact until you open them."
          >
            <div
              className="rounded border p-4"
              style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
            >
              <div className="flex flex-wrap items-center gap-2">
                <input
                  className="input flex-1"
                  style={{ minWidth: 220 }}
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Search examples by title, category, environment or code…"
                  aria-label="Search worked examples"
                />
                {query && (
                  <button
                    type="button"
                    onClick={() => setQuery("")}
                    className="rounded px-3 py-1.5 text-[11px]"
                    style={{ background: "var(--panel)", color: "var(--text-secondary)", border: "1px solid var(--border)" }}
                  >
                    Clear
                  </button>
                )}
              </div>

              <div className="mt-3.5 flex flex-wrap gap-2">
                {EXAMPLE_CATEGORIES.map((category) => (
                  <button
                    key={category.id}
                    type="button"
                    onClick={() => setExampleCategory(category.id)}
                    className="rounded px-2.5 py-1.5 text-[11px]"
                    style={{
                      background:
                        exampleCategory === category.id
                          ? category.id === "all"
                            ? "var(--series-1)"
                            : EXAMPLE_ACCENT[category.id]
                          : "var(--panel)",
                      color: exampleCategory === category.id ? "var(--plane)" : "var(--text-secondary)",
                      border: "1px solid var(--border)",
                    }}
                  >
                    {category.label} ({exampleCountFor(category.id)})
                  </button>
                ))}
              </div>

              <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t pt-3" style={{ borderColor: "var(--border)" }}>
                <span className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                  Showing <b style={{ color: "var(--text-primary)" }}>{visibleExamples.length}</b> of {EXAMPLES.length}
                  {normalizedQuery ? ` for “${query.trim()}”` : ""}.
                </span>
                <div className="flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    onClick={expandVisibleExamples}
                    className="rounded px-2.5 py-1 text-[10.5px]"
                    style={{ background: "var(--panel)", color: "var(--text-secondary)", border: "1px solid var(--border)" }}
                  >
                    Expand visible code
                  </button>
                  <button
                    type="button"
                    onClick={() => setOpenExamples(new Set())}
                    className="rounded px-2.5 py-1 text-[10.5px]"
                    style={{ background: "var(--panel)", color: "var(--text-muted)", border: "1px solid var(--border)" }}
                  >
                    Collapse all
                  </button>
                </div>
              </div>
            </div>

            <div className="mt-5 flex flex-col gap-4">
              {visibleExamples.length === 0 && (
                <div
                  className="rounded border p-5 text-[12px]"
                  style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
                >
                  No examples match that filter/search. Clear the search or pick All.
                </div>
              )}
              {visibleExamples.map((example) => (
                <ExampleCard
                  key={example.id}
                  example={example}
                  open={openExamples.has(example.id)}
                  onToggle={() => setOpenExamples((prev) => toggleKey(prev, example.id))}
                />
              ))}
            </div>
          </Section>

          {/* 03 Best practices */}
          <Section
            id="practices"
            eyebrow="03 · Performance & correctness"
            title="Best practices for robust strategy code"
            description="Correctness gates first — no lookahead, honest warmup, point-in-time membership and Train/Validation/OOS discipline — then speed and execution realism. The biggest runtime lever is how you slice and score inside on_rebalance."
          >
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              {BEST_PRACTICES.map((practice) => (
                <div
                  key={practice.title}
                  className="rounded border p-4"
                  style={{
                    borderColor: "var(--border)",
                    background: "var(--panel-raised)",
                    borderTopWidth: 2,
                    borderTopColor: practice.tone,
                  }}
                >
                  <div className="mb-2.5 text-[12px] font-semibold" style={{ color: practice.tone }}>
                    {practice.title}
                  </div>
                  <ul
                    className="flex list-disc flex-col gap-2 pl-4 text-[11.5px] leading-relaxed"
                    style={{ color: "var(--text-secondary)" }}
                  >
                    {practice.points.map((point) => (
                      <li key={point}>{point}</li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>

            <div className="mt-5 grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,0.75fr)]">
              <CodeBlock code={HOT_LOOP_SNIPPET} label="Fast bounded NumPy pattern" />
              <div
                className="rounded border p-4"
                style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
              >
                <div className="panel-label mb-2.5">Rule of thumb</div>
                <ul
                  className="flex flex-col gap-2.5 text-[11.5px] leading-relaxed"
                  style={{ color: "var(--text-secondary)" }}
                >
                  <li>
                    <b>Slow:</b> chained pandas over full history per symbol per day (often 15–45× slower).
                  </li>
                  <li>
                    <b>Fast:</b> slice last N rows, convert once to NumPy, use scalar/vector ops; pass ddof=1
                    explicitly.
                  </li>
                  <li>
                    <b>Cheapest:</b> declare the natural REBALANCE_FREQUENCY — monthly is ~21× fewer on_rebalance calls
                    than daily.
                  </li>
                  <li>
                    <b>Realism:</b> whole-share rounding, ADV caps, price/ADV filters and the 2% cash floor can shape
                    results as much as the signal.
                  </li>
                </ul>
              </div>
            </div>
          </Section>

          {/* 04 Gotchas */}
          <Section
            id="gotchas"
            eyebrow="04 · Limits & traps"
            title="Common gotchas and failure modes"
            description="Known sandbox limits, data conventions and diagnostic banners — check here before assuming a library, column, import or endpoint behavior exists."
          >
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              {GOTCHAS.map((gotcha) => (
                <article
                  key={gotcha.symptom}
                  className="rounded border p-4"
                  style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
                >
                  <h3 className="text-[12.5px] font-semibold leading-snug" style={{ color: "var(--text-primary)" }}>
                    {gotcha.symptom}
                  </h3>
                  <div className="mt-3 flex flex-col gap-2.5">
                    <div>
                      <div className="panel-label mb-1">Cause</div>
                      <p className="text-[11.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                        {gotcha.cause}
                      </p>
                    </div>
                    <div>
                      <div className="panel-label mb-1">Fix</div>
                      <p className="text-[11.5px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
                        {gotcha.fix}
                      </p>
                    </div>
                  </div>
                </article>
              ))}
            </div>
          </Section>

          {/* 05 Reference docs */}
          <section id="docs" className="panel p-5 sm:p-6" style={{ scrollMarginTop: 16 }}>
            <div className="mb-4">
              <div className="panel-label">05 · Reference library</div>
              <h2 className="mt-1 text-[17px] font-semibold tracking-tight">Repository documentation</h2>
              <p className="mt-2 max-w-4xl text-[12px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
                Deeper Markdown references for strategy authoring, machine learning, accounting mechanics, the REST API
                and operator workflows.
              </p>
            </div>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              {REFERENCES.map((doc) => (
                <div
                  key={doc.path}
                  className="rounded border px-4 py-3.5"
                  style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
                >
                  <code className="tabular text-[11px]" style={{ color: "var(--series-1)" }}>
                    {doc.path}
                  </code>
                  <div className="mt-1.5 text-[11px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
                    {doc.blurb}
                  </div>
                </div>
              ))}
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
