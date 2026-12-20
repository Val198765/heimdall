"use client";

import Link from "next/link";
import { useMemo, useState, type ReactNode } from "react";

/* --------------------------------------------------------------------------------------------
 * Navigation & shared data
 * ------------------------------------------------------------------------------------------ */

type TocItem = { id: string; label: string };

const TOC: TocItem[] = [
  { id: "functions", label: "Functions reference" },
  { id: "best-practices", label: "Best practices" },
  { id: "examples", label: "Worked examples" },
  { id: "gotchas", label: "Gotchas & limits" },
];

const QUICK_LINKS: { href: string; label: string }[] = [
  { href: "/guides", label: "Overview guide" },
  { href: "/research", label: "Research Lab" },
  { href: "/strategies", label: "Strategy Console" },
  { href: "/risk", label: "Risk & Optimization" },
  { href: "/settings", label: "Settings" },
];

function jumpTo(id: string, onSelect?: (id: string) => void) {
  onSelect?.(id);
  if (typeof document === "undefined") return;
  const el = document.getElementById(id);
  if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
}

/* --------------------------------------------------------------------------------------------
 * Function reference data
 * ------------------------------------------------------------------------------------------ */

type FnEntry = {
  name: string;
  signature: string;
  returns?: string;
  notes: string;
};

type FnCategory = {
  id: string;
  title: string;
  accent: string;
  blurb: string;
  entries: FnEntry[];
};

const FN_CATEGORIES: FnCategory[] = [
  {
    id: "research-data",
    title: "Research DataAPI — data.*",
    accent: "var(--series-1)",
    blurb:
      "Injected in Research Lab notebooks only (not in Strategy Console). Backed by live Norgate NDU HTTP calls in memory; nothing is written to a local market-data store.",
    entries: [
      {
        name: "data.search",
        signature: "data.search(query: str, limit: int = 20) -> dict",
        returns: "{securities, indices}",
        notes:
          "Searches the live Norgate catalog. securities items: {symbol, name, database, asset_class, delisted}; indices items: {name, kind}. Service clamps limit to 1–100; empty query returns indices only with securities=[].",
      },
      {
        name: "data.instrument",
        signature: "data.instrument(symbol: str) -> dict",
        returns: "Instrument fields",
        notes:
          "Returns Instrument.__dict__.copy() with keys: symbol, asset_class (AssetClass enum), currency, exchange, name, domicile, point_value (Decimal), tick_size (Decimal), initial_margin (Decimal), maintenance_margin (Decimal), lot_size (int), is_continuous (bool), futures_market, futures_session, last_trade_date. Raises ValueError for unknown/unsupported symbols.",
      },
      {
        name: "data.indices",
        signature: "data.indices() -> list[str]",
        returns: "list[str]",
        notes:
          "Sorted Norgate watchlist/index names; a trailing ' Current & Past' suffix is stripped from watchlist names.",
      },
      {
        name: "data.index_members",
        signature:
          "data.index_members(index_name: str, as_of: str | date | None = None) -> pd.DataFrame",
        returns: "DataFrame[symbol, name]",
        notes:
          "Point-in-time constituents when as_of is given (latest membership date <= as_of); current members when omitted. Unknown index raises KeyError; as_of beyond the project data cap raises PermissionError.",
      },
      {
        name: "data.index_details",
        signature:
          "data.index_details(index_name: str, as_of=None, start=None, end=None) -> dict",
        returns: "{name, as_of, members, ..., changes}",
        notes:
          "Keys: name, as_of, members [{symbol, name}], member_count, current_members, current_member_count, changes, roster_count. changes is None unless start < end; otherwise {start, end, added: [{symbol, name, date}], removed: [...], added_count, removed_count} (added/removed lists capped at 200 each, counts full). Dates beyond the project cap raise PermissionError.",
      },
      {
        name: "data.bars",
        signature:
          "data.bars(symbol: str, start=None, end=None, adjusted: bool = False) -> pd.DataFrame",
        returns: "Date-indexed DataFrame",
        notes:
          "Defaults: end=today (auto-clamped to project cap); start=end−760 calendar days. Normalized sorted DatetimeIndex. Base columns: open, high, low, close, volume; optional turnover, unadjusted_close, open_interest, delivery_month; dividend and split_factor are added (0.0/1.0 filled) when available; adj_open/adj_high/adj_low/adj_close appear when CAPITAL-adjusted data exists. adjusted=True adds close_raw and replaces OHLC with adj_* when present. Raises KeyError if no data, PermissionError if explicit end/start exceeds project cap.",
      },
      {
        name: "plot",
        signature: "plot(value, title: str = '', kind: str = 'line') -> dict",
        returns: "chart spec",
        notes:
          "Accepts pd.Series, pd.DataFrame (numeric columns become series; non-numeric skipped), or dict (index → numeric value). Returns {__chart__, title, kind, series: [{name, points: [{date, value}]}]}. Raises TypeError otherwise. Make plot(...) the cell's final expression to render a chart.",
      },
    ],
  },
  {
    id: "notebook-runtime",
    title: "Notebook runtime, kernel & limits",
    accent: "var(--series-3)",
    blurb:
      "How Research Lab cells execute: injected names, safe builtins, session memory, rich result rendering and project data limits.",
    entries: [
      {
        name: "Injected namespace",
        signature: "pd, np, ml, data, plot",
        returns: "Notebook only",
        notes:
          "pd (pandas), np (numpy), ml (full notebook ML API including save_model), data (DataAPI), plot. No __import__, no open/eval/exec, no filesystem/network access. Strategy Console instead injects pd, np, ml (no save_model) plus snapshot — it does not get data or plot.",
      },
      {
        name: "Notebook safe builtins",
        signature: "types + functional/math + introspection + exceptions",
        returns: "trimmed builtins",
        notes:
          "Types: bool, dict, float, int, list, set, str, tuple, frozenset, bytes. Functional/math: abs, all, any, enumerate, filter, iter, len, map, max, min, next, range, reversed, round, sorted, sum, zip, format, pow, divmod, slice, repr, chr, ord, bin, hex, oct, callable, hash. Introspection: getattr, hasattr, isinstance, issubclass, type. IO/errors: print, Exception, ValueError, TypeError, KeyError, IndexError, AttributeError, ZeroDivisionError, RuntimeError, StopIteration, ArithmeticError, NameError, ImportError, NotImplementedError.",
      },
      {
        name: "Kernel, sessions & serialization",
        signature: "same session_id keeps variables; last expression or result variable renders",
        returns: "{ok, stdout, error, result_type, result, ...}",
        notes:
          "In-memory LRU kernel bounded to 64 sessions; omitting session_id runs ephemeral. DataFrame/Series render as tables (first 200 rows, truncated flag); dict/list/numpy arrays JSON; plot spec chart; stdout capped at 30,000 chars; errors return {ok:false, error:'Type: message'}. POST /api/research/notebooks/{id}/kernel/reset clears a session. Failed cells do not crash the kernel.",
      },
      {
        name: "Project data cap",
        signature: "project_id passed via /api/research/execute",
        returns: "max_date = splits.validation.end",
        notes:
          "While the project is building — and while frozen before oos_evaluated is recorded — data access is capped at Validation end. Explicit end/start/as_of/index_details dates beyond the cap raise PermissionError; data.bars with omitted end auto-clamps. After the one-time OOS evaluation is recorded, normal data access is allowed for inspection.",
      },
    ],
  },
  {
    id: "strategy-runtime",
    title: "Strategy Console runtime & contract",
    accent: "var(--series-2)",
    blurb:
      "on_rebalance code runs under trimmed builtins in both engines. Strategy Console / Portfolio & Layers / Risk & Optimization use the authoritative ledger-backed accounting engine.",
    entries: [
      {
        name: "on_rebalance(snapshot)",
        signature: "def on_rebalance(snapshot) -> dict[str, float]",
        returns: "dict[str, float]",
        notes:
          "Required callable. snapshot.as_of is a datetime.date (signal day N). snapshot.bars is a Mapping[str, pd.DataFrame] of history through as_of inclusive (LazyBars in accounting: supports keys/values/items/[]/in/len and slices lazily on first access). Return target weights; omitting a symbol means weight 0; returning {} is valid (100% cash). Must return a dict, not a list/Series.",
      },
      {
        name: "snapshot.bars columns",
        signature: "accounting: CAPITAL-adjusted OHLC; legacy: Date-indexed adjusted frame",
        returns: "pd.DataFrame per symbol",
        notes:
          "Accounting engine (Strategy Console, Portfolio & Layers, Risk & Optimization): DatetimeIndex; open/high/low/close = CAPITAL-adjusted (split-continuous) signal prices; volume, dividend, split_factor, split_ratio; optional adj_open/adj_high/adj_low/adj_close, turnover, unadjusted_close, futures open_interest/delivery_month. Legacy fast engine (/api/backtest, /portfolio, /risk): index name Date; open/high/low/close CAPITAL-adjusted, volume, turnover, unadjusted_close, dividend, split_ratio, optional open_interest. Execution/accounting uses raw prices internally.",
      },
      {
        name: "Weight & execution semantics",
        signature: "positive = long, negative = short, sum(abs(weights)) = gross",
        returns: "T → T+1 close execution",
        notes:
          "Weights are target fractions of NAV and need not sum to 1. Accounting scales/clamps gross to Settings max_gross_leverage and reserves min_cash_pct (default 2%) free-cash floor. Always whole shares / integer futures contracts. Shorts use restricted collateral (default 102%), borrow fees and short dividends. Signal from close of day N executes at day N+1 close auction proxy; first return N+1→N+2. Weekly/monthly call on_rebalance only on period-start decision days; other days carry prior weights at zero turnover.",
      },
      {
        name: "Strategy safe builtins & imports",
        signature: "pd, np, ml (no save_model); trimmed builtins; restricted __import__",
        returns: "strategy namespace",
        notes:
          "Types: bool, dict, float, int, list, set, str, tuple, frozenset. Functional: abs, all, any, enumerate, filter, iter, len, map, max, min, next, range, reversed, round, sorted, sum, zip. Introspection: getattr, hasattr, isinstance, issubclass, type. IO/errors: print, Exception, ValueError, TypeError, KeyError, IndexError, AttributeError, ZeroDivisionError, RuntimeError, StopIteration, ArithmeticError. __import__ is a restricted shim allowing only module roots 'numpy' and 'pandas' (level 0) for lazy internal ops; use injected pd/np — other imports raise ImportError. No open/eval/exec/file/network.",
      },
      {
        name: "Module declarations",
        signature: "WARMUP_DAYS, REBALANCE_FREQUENCY, PARAMS, PARAM_GRID, RECOMMENDED_MARGIN_MODE, STRATEGY_SETTINGS",
        returns: "read at compile/run",
        notes:
          "WARMUP_DAYS: non-negative int calendar days (effective lookback = max(request lookback, WARMUP_DAYS, STRATEGY_SETTINGS warmup/lookback)); if data lacks warmup, effective start shifts to data_coverage_start + warmup_days (diagnostics.warmup reports start_adjusted). REBALANCE_FREQUENCY: 'daily' | 'weekly' | 'monthly'. PARAMS: dict read at call time inside on_rebalance. PARAM_GRID: non-empty dict of lists searched by /api/backtest/param-walk-forward only (not automatic in normal runs). RECOMMENDED_MARGIN_MODE: 'institutional' | 'reg_t' informational only. STRATEGY_SETTINGS: literal dict (ast.literal_eval) or matching uppercase constants; invalid/non-literal raises StrategySettingsError.",
      },
      {
        name: "STRATEGY_SETTINGS whitelist",
        signature: "literal dict of allowed EngineSettings fields + aliases + timing keys",
        returns: "per-run overrides",
        notes:
          "Allowed fields: base_currency, aum, rebalance_frequency, min_cash_pct, max_gross_leverage, max_participation_rate, adv_window, auction_spread_bps, slippage_bps, impact_bps, commission_per_share, min_commission, commission_bps, futures_commission_per_contract, min_price, min_adv_dollars, carry_residual, max_residual_calendar_days, cash_parking_spread, financing_spread, fx_spread_bps, allow_margin, auto_repay_margin, mer_annual, default_policy_rate, policy_rate_symbols, fx_symbols, delisting_grace_sessions, delisting_haircut_bps, norgate_max_workers, short_collateral_ratio, short_borrow_bps, cash_sweep_enabled, futures_contract_offset, futures_roll_days_before_expiry. Aliases: margin_spread→financing_spread, initial_capital/capital→aum, leverage/gross_leverage/max_leverage→max_gross_leverage, min_cash/cash_floor→min_cash_pct, frequency→rebalance_frequency. Timing keys: warmup/warmup_days, lookback_days. Tax/agent/secret/Reg-T internals are not overridable. Single-sleeve books apply full overrides; multi-sleeve books keep global book execution/cash settings and each sleeve controls its own cadence/warmup/lookback.",
      },
      {
        name: "PIT membership & continuous futures",
        signature: "universe_index or symbols; '&ES' alias in weights",
        returns: "ledger trades / rolls",
        notes:
          "With universe_index, snapshot.bars keys are that day's actual point-in-time constituents; in the accounting engine a departed name disappears from snapshot.bars (enforce_membership_eligibility=False; legacy API offers an optional True mode keeping held departed names visible for sell/cover-only). Continuous futures: use fixed symbols ['&ES'] and return {'&ES': weight}; accounting resolves the dated contract using futures_contract_offset (0=front, 1=next deferred) and futures_roll_days_before_expiry, auto-rolls with a futures_roll event, and reads point_value/tick_size/initial_margin from Norgate metadata. Continuous aliases are signal-only and not directly routable.",
      },
    ],
  },
  {
    id: "ml-api",
    title: "ML API — ml.* and model artifacts",
    accent: "var(--series-6)",
    blurb:
      "Pure NumPy/Pandas cross-sectional research framework. Notebooks get train + save + load; Strategy Console gets read-only load/list and inline model fitting helpers. Plain JSON artifacts only — no pickle.",
    entries: [
      {
        name: "ml.build_panel",
        signature:
          "ml.build_panel(bars_by_symbol, *, feature_windows=(5, 21, 63), label_horizon=21, include_volume=True) -> pd.DataFrame",
        returns: "MultiIndex(date, symbol) panel",
        notes:
          "Requires close column per frame; uses volume when present and include_volume=True. Exact columns: ret_1; for each sorted unique positive window w: mom_w = close/close.shift(w)−1 and vol_w = rolling std(ddof=0, min_periods=max(2,min(w,10)))*sqrt(252); ma_gap_21 (rolling 21, min_periods 10), ma_gap_63 (rolling 63, min_periods 20); volume_trend = log(mean_vol_5d/mean_vol_63d) when positive (min_periods 2/20); forward_return = close.shift(-label_horizon)/close−1; label_date = index.shift(-label_horizon). Rows with all features NaN dropped; inf→NaN. Returns an empty frame with only forward_return if no valid symbols. Raises ValueError for label_horizon < 1 or no positive windows.",
      },
      {
        name: "ml.feature_columns",
        signature:
          "ml.feature_columns(panel: pd.DataFrame, label_column: str = 'forward_return') -> list[str]",
        returns: "list[str]",
        notes:
          "Lists numeric feature columns excluding label_column; label_date is non-numeric and excluded naturally. Saved models store their ordered feature_columns_ spec.",
      },
      {
        name: "ml.CrossSectionalModel.fit",
        signature:
          "ml.CrossSectionalModel(model=None, *, label_column='forward_return', read_only=False).fit(panel, *, train_start=None, train_end=None, feature_columns=None) -> self",
        returns: "CrossSectionalModel",
        notes:
          "Fits only on rows inside inclusive [train_start, train_end] with finite labels and complete features. If train_end is given and panel has label_date, requires label_date <= train_end (no label leakage into Validation). feature columns default to provided arg, prior feature_columns_, or inferred numeric features. Raises RuntimeError if read_only (loaded artifacts), ValueError for invalid panel/label/rows.",
      },
      {
        name: "ml.CrossSectionalModel.predict_scores / weights",
        signature:
          "predict_scores(panel, *, as_of=None) -> pd.Series; weights(panel, *, as_of=None, top_n=10, long_short=False, dollar_neutral=False, gross=1.0) -> dict[str, float]",
        returns: "Series / weights dict",
        notes:
          "Scores the latest panel date <= as_of (or latest overall); Series indexed by symbol, name 'score'. Uses predict_proba as continuous scores for logistic models, else predict. weights() = weights_from_scores(predict_scores(...)); returns {} when no scores.",
      },
      {
        name: "ml.CrossSectionalModel.evaluate",
        signature: "evaluate(panel, *, start=None, end=None) -> dict",
        returns: "{n_dates, n_obs, ic, rank_ic, hit_rate}",
        notes:
          "Average daily Pearson IC, Spearman rank IC, sign-agreement hit_rate over usable cross-sections. Days with <3 usable rows or constant predictions/labels are skipped; fields are None if nothing scorable. end also filters label_date <= end when label_date exists. start/end are inclusive.",
      },
      {
        name: "ml.CrossSectionalModel.export_state / from_state",
        signature:
          "export_state() -> dict; CrossSectionalModel.from_state(state, *, read_only=True) -> CrossSectionalModel",
        returns: "JSON state / model",
        notes:
          "State contains label_column, feature_columns, model_type, params, scaler {mean, scale}, coef, intercept. from_state defaults read_only=True. Only fitted RidgeRegressor and LogisticClassifier are exportable.",
      },
      {
        name: "ml.RidgeRegressor",
        signature:
          "ml.RidgeRegressor(alpha: float = 10.0, fit_intercept: bool = True)",
        returns: ".fit(X, y) -> self; .predict(X)",
        notes:
          "Closed-form standardized ridge regression. Attributes coef_, intercept_, scaler_. Raises for alpha < 0, <2 finite observations, or predict before fit. Fit uses standardized internal StandardScaler.",
      },
      {
        name: "ml.LogisticClassifier",
        signature:
          "ml.LogisticClassifier(l2: float = 1.0, learning_rate: float = 0.25, epochs: int = 300, threshold: float = 0.5)",
        returns: ".fit(X, y); .predict_proba(X); .predict(X)",
        notes:
          "Standardized L2 logistic regression trained with deterministic full-batch gradient descent; labels converted to binary y > 0; predict uses threshold. Validates l2 >= 0, learning_rate > 0, epochs >= 1. In CrossSectionalModel, predict_proba is used as the continuous score.",
      },
      {
        name: "ml.StandardScaler",
        signature: "ml.StandardScaler(mean_=None, scale_=None)",
        returns: ".fit(X); .transform(X); .fit_transform(X)",
        notes:
          "Column standardization; transform replaces NaN/inf with 0.0 and uses scale 1.0 for non-finite/near-zero std. Must be fitted before transform.",
      },
      {
        name: "ml.weights_from_scores",
        signature:
          "ml.weights_from_scores(scores: Mapping | pd.Series, *, top_n: int = 10, long_short: bool = False, dollar_neutral: bool = False, gross: float = 1.0) -> dict[str, float]",
        returns: "dict[str, float]",
        notes:
          "Long-only: top_n by score, each gross/n. Long/short: triggered by either long_short=True or dollar_neutral=True; n=max(1, min(top_n, len(scores)//2)); longs top n, shorts bottom n, gross/2 per leg, ±(gross/2)/n each. Returns {} for empty/top_n<1/gross<=0 or <2 names for long/short.",
      },
      {
        name: "ml.save_model",
        signature:
          "ml.save_model(name: str, model: CrossSectionalModel, *, description: str = '', metrics: Mapping | None = None, overwrite: bool = False) -> dict",
        returns: "summary dict",
        notes:
          "Notebooks ONLY (strategy sandbox exposes no save_model). Requires fitted CrossSectionalModel wrapping RidgeRegressor or LogisticClassifier. Writes plain JSON to backend/data/ml_models.json (no pickle/code). Duplicate name raises ValueError unless overwrite=True. Summary keys: id, name, description, model_type, label_column, feature_columns, n_features, metrics, created_at, updated_at.",
      },
      {
        name: "ml.load_model / ml.list_models",
        signature:
          "ml.load_model(identifier: str) -> CrossSectionalModel; ml.list_models() -> list[dict]",
        returns: "read-only model / summaries",
        notes:
          "load_model accepts id or name; raises KeyError if missing; returned model has read_only=True so .fit(...) raises RuntimeError. Available in notebooks and Strategy Console/OOS/live code; list_models returns summary dicts (no coefficient arrays).",
      },
      {
        name: "ml.default_splits",
        signature:
          "ml.default_splits(start=None, end=None, ratios=(0.6, 0.2, 0.2)) -> DateSplits",
        returns: "DateSplits model",
        notes:
          "Alias of date_splits.default_date_splits; returns .train/.validation/.oos DateRange objects (.start, .end) and .as_dict(); defaults 2025-06-02 → 2026-12-15; requires at least 3 calendar days; ratios by inclusive calendar days.",
      },
      {
        name: "Model artifact endpoints",
        signature:
          "GET /api/ml-models; GET /api/ml-models/{id_or_name}; DELETE /api/ml-models/{id_or_name}",
        returns: "summaries / full record / {ok:true}",
        notes:
          "Full record includes the plain-JSON artifact state. MCP: list_ml_models, get_ml_model, resource heimdall://ml-models. Only RidgeRegressor and LogisticClassifier inside CrossSectionalModel are supported; no tree/boosted/MLP or pickle artifacts.",
      },
    ],
  },
  {
    id: "optimization",
    title: "Optimization & risk operations",
    accent: "var(--series-4)",
    blurb:
      "The Risk & Optimization page runs the ledger-backed accounting optimizer with one ex-ante target-TE objective. The legacy fast-engine /api/risk/* APIs expose additional optimizer modes, walk-forward and richer diagnostics.",
    entries: [
      {
        name: "Accounting optimizer (Risk & Optimization UI)",
        signature: "POST /api/accounting/optimize | /optimize/start; poll GET /api/accounting/jobs/{job_id}",
        returns: "AccountingBacktestResponse",
        notes:
          "Request (OptimizeRequest extends portfolio run): name?, sleeves [{name, code, symbols|universe_index, weight}], start, end, lookback_days, rebalance_frequency, project_id?, split_stage?, optimize_mode ('target_te' default or 'risk_aversion'), risk_aversion (5.0), target_tracking_error (0.10, >0 <=2), bounds {sleeve:[min,max]} default [0,1], allocation_rebalance_frequency ('monthly' default | daily | weekly). max_gross_leverage/min_cash_pct come from Settings. The UI sends target_te + target_tracking_error = pct/100. Frozen/deployed projects lock the Risk & Optimization page.",
      },
      {
        name: "Accounting optimize — walk-forward allocation",
        signature: "re-solves sleeve weights ex-ante at each decision day using only prior returns",
        returns: "diagnostics.optimization",
        notes:
          "First decision seeds from input sleeve weights clipped to bounds/gross cap; each decision uses sleeve returns strictly before decision_date; requires >=5 observations before solving else keeps prior weights; target weights execute T+1 close. Diagnostics include optimize_mode, solved_sleeve_weights (final), initial/average/final weights, rebalance_count, allocation_rebalance_frequency, dynamic_allocation, weight_history (decision_date, execution_date, weights, weight_changes, ex_ante_tracking_error, target_tracking_error, te_basis, expected_return_annualized, expected_volatility_annualized, estimation_start/end/observations, benchmark_symbol, reason), target/ex_ante latest/avg/max TE, te_basis, benchmark_symbol, estimation_start/end, ex_post_tracking_error, ex_post_benchmark_symbol and sleeve_metrics (returns/vol/Sharpe/IR/active return/active risk/weight latest/avg/min/max + fundamental-law diagnostics).",
      },
      {
        name: "Accounting optimize — target_te vs risk_aversion",
        signature: "optimize_mode='target_te' (default) | 'risk_aversion'",
        returns: "solved weights + re-simulated blend",
        notes:
          "target_te maximizes expected return subject to annualized forecasted ex-ante tracking error <= target_tracking_error using daily Ledoit-Wolf shrinkage covariance. When all sleeves share an index universe, joint covariance includes the index total-return benchmark and te_basis='benchmark_tracking_error' (benchmark_symbol set); otherwise it falls back to total-volatility budgeting with te_basis='portfolio_volatility'. risk_aversion uses mean_variance_weights(mu_hist annualized, sample covariance annualized, bounds, gross cap, risk_aversion). Final optimized weights are combined and re-simulated through the same ledger engine.",
      },
      {
        name: "Legacy risk optimizer modes",
        signature: "POST /api/risk/optimize | /optimize/start; GET /optimize/{job_id}",
        returns: "OptimizeResponse",
        notes:
          "Legacy fast engine. optimize_mode ∈ {'risk_aversion','risk_budget','volatility_target','min_variance','custom','treynor_black'}. risk_aversion: max mu·w − risk_aversion·w'Σw (sample cov). risk_budget: risk_budgeted_weights with Ledoit-Wolf ex-ante cov & target_tracking_error (total-vol budget vs cash, no benchmark name in solve_sleeve_weights). volatility_target: same with sample cov & target_volatility. min_variance: minimize variance with sum(w)==max_gross_leverage. custom: weighting_code script. treynor_black: factor-adjusted alpha vs benchmark + style proxies (default MTUM/VLUE/QUAL/USMV/IWM), residual covariance, active weights under TE budget, beta-layer weight from core_allocation = 1 − Σ w_k β_k (at most one beta sleeve; needs a non-beta sleeve). Request also supports cost_model, compare_benchmark_symbols, factor_proxies, run_resampling/n_resamples, parallel_sleeves, covariance_model ('shrinkage'|'pca_factor'), n_factors, min_cash_pct, whole_shares, tax_model.",
      },
      {
        name: "Custom weighting_code",
        signature: "compute_weights(mu, cov, sleeve_returns, bounds, max_gross_leverage) -> dict[str, float]",
        returns: "sleeve weight dict",
        notes:
          "Compiled with strategy-safe builtins plus injected pd, np, mean_variance_weights, min_variance_weights, risk_budgeted_weights, portfolio_stats (no import statements). mu is daily mean return by sleeve; cov is sleeve×sleeve; sleeve_returns is date×sleeve daily gross returns; bounds is {sleeve:(min,max)}. Raises StrategyRunError on syntax/exception/bad return; final weights also scaled by min_cash_pct and max_gross_leverage.",
      },
      {
        name: "Risk walk-forward",
        signature: "POST /api/risk/walk-forward",
        returns: "{segments, series, out_of_sample_metrics}",
        notes:
          "Request: sleeves, benchmark_symbol, start, end, max_gross_leverage=1.0, optimize_mode='risk_aversion', risk_aversion=3.0, target_tracking_error, target_volatility, weighting_code, train_window_days=126, test_window_days=21, parallel_sleeves=False. Re-solves weights on each train window and applies them fixed to the next unseen test window; segments expose weights + Sharpe/active return. treynor_black rejected; custom needs weighting_code. Windows are counts of trading-day rows.",
      },
      {
        name: "Parameter walk-forward",
        signature: "POST /api/backtest/param-walk-forward | /param-walk-forward/start; poll /param-walk-forward/{job_id}",
        returns: "{param_grid, segments, series, out_of_sample_metrics}",
        notes:
          "Searches one strategy's declared PARAM_GRID on rolling legacy-engine train/test windows (default train_window_days=126, test_window_days=21). Request adds benchmark_symbol, start, end to SleeveRunMixin (symbols|universe_index, code, lookback_days, enforce_membership_eligibility). Errors if PARAM_GRID absent. PARAMS must be read inside on_rebalance at call time; segments include chosen params, in_sample_sharpe, out_of_sample_sharpe, out_of_sample_active_return_annualized.",
      },
      {
        name: "Legacy response diagnostics",
        signature: "OptimizeResponse fields",
        returns: "risk + robustness analytics",
        notes:
          "weights, expected/vol annualized, ex_ante_tracking_error_annualized, ex_ante_var_95, covariance_model_used, pca_explained_variance_ratio, transfer_coefficient, sleeve_fundamental_law (IC, breadth, effective_breadth, implied IR), series, gross/net/exposure-scaled metrics, cost_totals, leverage/margin series, frontier, additional_benchmarks, stress_tests [{scenario, kind, magnitude, projected_loss_pct, detail}], resampled_weights [{sleeve, point_estimate, resampled_mean, resampled_std}], treynor_black + core weight, tax_summary/realized_gains/fills (whole_shares + tax_model).",
      },
      {
        name: "Analytics math helpers",
        signature:
          "mean_variance_weights, min_variance_weights, risk_budgeted_weights, active_tracking_error_annualized, portfolio_stats, efficient_frontier, resampled_frontier; shrinkage_covariance, forecast_tracking_error, forecast_var, forecast_cvar; fit_pca_factors, pca_factor_covariance; factor_adjusted_alpha, residual_covariance, optimal_active_weights, core_allocation; walk_forward_optimize; param_grid_walk_forward",
        returns: "Python helpers (backend)",
        notes:
          "optimizer.py solves constrained SLSQP allocations (risk_budgeted_weights supports optional benchmark_name for benchmark-relative TE when joint covariance includes it; efficient_frontier uses full-investment equality; resampled_frontier bootstraps mean-variance weights). ex_ante.py uses Ledoit-Wolf shrinkage covariance and normal parametric VaR/CVaR. factor_model requires n_factors < min(T,N). treynor_black composes regression alpha, residual covariance, active weights and core beta neutralization. walk_forward.py re-solves sleeve weights per window; param_walk_forward.py precomputes each grid combo once and slices train/test windows.",
      },
      {
        name: "Diagnostics & risk extras",
        signature:
          "fundamental_law.*, crowding.factor_correlations, stress_testing.run_stress_tests, liquidity.days_to_liquidate, attribution.brinson_fachler / sector_exposure_over_time, taxes.TaxModel / compute_tax_summary",
        returns: "diagnostics / extras",
        notes:
          "Built-in stress scenarios: Rate +100bp, Equity -20%, Equity -30%, Vol spike to 40% (parametric, not historical replay). Crowding defaults: MTUM Momentum, VLUE Value, QUAL Quality, USMV Low Volatility, IWM Size. breadth() counts active positions × 252 and overstates daily rebalancing; effective_breadth discounts serial correlation. Taxes are legacy-engine only and require whole_shares=True (US federal estimate, FIFO lots, wash-sale flag, no carryforward/state/AMT; not modeled by the accounting engine). Brinson-Fachler uses equal-weight PIT benchmark approximation; returns {} when classifications unavailable.",
      },
    ],
  },
  {
    id: "platform-api",
    title: "Accounting API, settings, exports & MCP",
    accent: "var(--series-5)",
    blurb:
      "Platform endpoints around the research sandboxes: ledger runs, result artifacts/exports, Settings defaults, project OOS gates and the MCP tool surface.",
    entries: [
      {
        name: "Accounting run endpoints",
        signature:
          "POST /api/accounting/backtest/run|start; /portfolio/run|start; /optimize|start; GET /api/accounting/jobs/{job_id}",
        returns: "AccountingBacktestResponse / job",
        notes:
          "Backtest/portfolio requests accept name?, code/sleeves, exactly one of symbols/universe_index (per sleeve), start, end, lookback_days (0–3650), rebalance_frequency, project_id?, split_stage? (train|validation|oos). Background start returns {job_id}; poll returns {status, completed, total, phase, result, error}. Same project split/OOS validation on sync and job paths.",
      },
      {
        name: "Result reads & exports",
        signature:
          "GET /api/accounting/runs/{run_id}[/holdings|/ledger|/events|/trades|/export?format=csv|excel|pdf&template=board_review|ic_pack|fact_sheet]",
        returns: "result / artifacts / file",
        notes:
          "holdings?date=YYYY-MM-DD; ledger?date_from=&date_to=&account=&page=&page_size=; exports: CSV zip bundle, Excel workbook, PDF templates board_review (10 pages, default), ic_pack (4 pages), fact_sheet (1 page). Only the latest run is stored; each new successful accounting run replaces previous artifacts. Capabilities/book endpoints: GET /api/accounting/capabilities, /books, /books/{id}/trial-balance.",
      },
      {
        name: "Settings defaults",
        signature: "GET/PUT /api/settings; GET /api/settings/risk-free-rate-status",
        returns: "EngineSettings",
        notes:
          "Persisted backend/data/settings.json. Defaults include base_currency 'CAD', aum 10,000,000, rebalance_frequency 'daily', min_cash_pct 0.02 (2% free-cash floor), max_gross_leverage 1.0, max_participation_rate 0.03, adv_window 30, auction_spread_bps 2.0, slippage_bps 5.0, impact_bps 5.0, commission_per_share 0.005, min_commission 1.0, futures_commission_per_contract 2.5, min_price 1.0, min_adv_dollars 1,000,000, carry_residual True, max_residual_calendar_days 5, financing_spread 0.01, fx_spread_bps 5.0, short_collateral_ratio 1.02, short_borrow_bps 30.0, mer_annual 0.01, risk_free_rate 0.0, futures_contract_offset 0, futures_roll_days_before_expiry 5, delisting_grace_sessions 5, delisting_haircut_bps 1000, norgate_max_workers 12. Leverage > 1x needs both margin and revolver enabled.",
      },
      {
        name: "MCP read tools — libraries, results & ML",
        signature:
          "list_strategies, get_strategy, list_portfolios, get_portfolio, list_projects, get_project, list_ml_models, get_ml_model, get_settings, get_data_coverage, list_universes, search_symbols, run_backtest, get_backtest_result, run_portfolio_backtest, run_saved_portfolio_backtest, get_portfolio_backtest_result, optimize_portfolio, get_optimize_result, run_strategy, get_tear_sheet, run_accounting_backtest, get_latest_accounting_run, get_accounting_holdings, get_accounting_ledger, get_accounting_events, export_accounting_fact_sheet",
        returns: "JSON / base64 / job ids",
        notes:
          "Always-on read/compute tools over stdio by default. Accounting: run_accounting_backtest(code, start, end, symbols=None, universe_index=None, lookback_days=0, rebalance_frequency=None, name=None, project_id=None, split_stage=None) persists latest run and enforces OOS rules; get_accounting_holdings(date=None); get_accounting_ledger(date_from=None, date_to=None, account=None, page=1, page_size=100); export_accounting_fact_sheet(format='pdf'|'csv'|'excel', template='board_review'|'ic_pack'|'fact_sheet'). Legacy compute tools (run_backtest, run_portfolio_backtest, optimize_portfolio, etc.) use job_id + poll pattern and the legacy engine. Resources: heimdall://strategies, heimdall://projects, heimdall://ml-models, heimdall://settings, heimdall://data-coverage. Prompt: summarize-strategy(code).",
      },
      {
        name: "MCP opt-in write & live tools",
        signature: "HEIMDALL_MCP_ENABLE_WRITE_TOOLS=true; HEIMDALL_MCP_ENABLE_LIVE_TOOLS=true",
        returns: "audited mutations / staged live action",
        notes:
          "Write tools (opt-in): save_strategy, update_strategy, delete_strategy, create_project, update_project, freeze_project, deploy_project, delete_project, update_settings — accepted mutations append to backend/data/mcp_audit.jsonl. Live tools (opt-in): get_live_account, get_live_ex_ante_risk, get_live_ex_post_performance, get_live_blotter, preview_rebalance (stages pending action ONLY; human confirms in /live or /assistant), list_pending_actions, remove-only audited cancel_all_orders. No tool can place or submit orders. HTTP transport at /mcp requires HEIMDALL_MCP_ENABLE=true + HEIMDALL_MCP_TOKEN.",
      },
      {
        name: "Project split / OOS gates",
        signature: "project_id + split_stage ('train' | 'validation' | 'oos')",
        returns: "validated split window",
        notes:
          "Dates are set at creation and immutable. With split_stage, request start/end must exactly equal the project split window. While building, any request ending on/after oos.start is rejected; notebooks/explorer are capped at Validation end while building and frozen-before-OOS-evaluation. After freeze, only the one-time OOS test on the linked saved layered portfolio via /accounting/portfolio/* is allowed; one successful run records oos_evaluated=true (no reset) and unlocks deploy. Strategy OOS and optimization OOS are rejected; an optimize OOS request also requires a recorded Validation optimization on the project.",
      },
    ],
  },
];

/* --------------------------------------------------------------------------------------------
 * Best practices data
 * ------------------------------------------------------------------------------------------ */

const BEST_PRACTICES: {
  title: string;
  tone: string;
  points: string[];
}[] = [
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
      "If data lacks requested pre-start history, the run shifts effective start to data_coverage_start + warmup_days (Warmup start adjusted banner / diagnostics.warmup) and errors if that lands on/after end.",
      "Returning {} is valid 100% cash / cash parking; if every day is empty unintentionally, check empty_weight_days and raise warmup or move start later.",
    ],
  },
  {
    title: "Match rebalance cadence to the signal",
    tone: "var(--series-3)",
    points: [
      "REBALANCE_FREQUENCY 'monthly' calls on_rebalance only on the first trading day of each month — roughly 21x fewer calls than daily over the same window.",
      "Slow signals (12-1 momentum, 200-day trend, monthly ML) belong on monthly; medium signals weekly; fast-decaying reversal/oscillators/daily-reset only on daily.",
      "Off days carry prior target weights with zero turnover/new cost; declaring cadence in code makes it travel with saved strategies and sleeves.",
    ],
  },
  {
    title: "Whole-share accounting & capacity",
    tone: "var(--series-4)",
    points: [
      "Target weights are intentions; accounting trades whole shares / integer futures contracts. Small positions and high-priced shares round.",
      "Settings filters apply to opening/increasing orders: PIT membership, min_price, min_adv_dollars, and max_participation_rate of trailing ADV. Excess clips to residuals until max_residual_calendar_days (or is dropped if carry is off).",
      "Targets are scaled to max_gross_leverage and reserve min_cash_pct (default 2%) free-cash floor; leverage >1x needs margin + revolver enabled.",
      "Shorts post restricted collateral (default 102% of short MV), accrue borrow fees and pay short dividends. Costs/spreads/slippage/MER/financing come from Settings, not from your weights.",
      "A flat or under-invested result on illiquid small caps often reflects capacity/rejections, not missing signal — inspect Rejections & Execution Exceptions and diagnostics.execution_capacity.",
    ],
  },
  {
    title: "PIT membership & data hygiene",
    tone: "var(--series-5)",
    points: [
      "Prefer point-in-time index universe over hardcoded tickers; snapshot.bars.keys() is that day's actual constituent set, avoiding survivorship bias.",
      "Accounting sets enforce_membership_eligibility=False so departed names vanish from snapshot.bars; legacy API can opt in to keep held names visible for sell/cover-only.",
      "Guard len(bars) and NaN/zero prices/volumes before dividing; skip names with missing/empty/stale data rather than crashing a day.",
      "Strategy snapshot has only EOD OHLCV/dividend/split/futures columns — no fundamentals, sectors, intraday quotes or daily index weights.",
      "Symbol conventions: Canadian equities .ca (RY.ca), delisted dates embedded (ACO.Y-202512.ca), continuous futures &ES, dated ES-2026H, FX CADUSD/USDCAD, rates %FFYE.",
      "Notebook data.bars(adjusted=False) is raw OHLC + adj_*; adjusted=True swaps OHLC to adjusted and adds close_raw. Strategy snapshot OHLC is already CAPITAL-adjusted for signals.",
    ],
  },
  {
    title: "ML discipline",
    tone: "var(--series-6)",
    points: [
      "Train in a notebook on Train, evaluate on Validation, freeze feature spec/scaler/coefficients with ml.save_model, and load read-only with ml.load_model in strategies.",
      "Loaded artifacts reject .fit(...) with RuntimeError; create a new CrossSectionalModel to retrain (save with overwrite=True or a new name).",
      "Keep feature_windows, label_horizon, include_volume and adjusted-bar conventions identical between notebook training and strategy panel building.",
      "Bound history before ml.build_panel (e.g. last 360 rows/symbol, >=130 rows) and use monthly cadence for expensive refits.",
      "Only RidgeRegressor and LogisticClassifier inside CrossSectionalModel can be saved; artifacts are plain JSON, no pickle/external model server.",
      "save_model exists only in notebooks; the strategy sandbox provides load_model/list_models read-only.",
    ],
  },
  {
    title: "Memory, runtime & limits",
    tone: "var(--status-critical)",
    points: [
      "Large universe + daily rebalance is worst case: bound lookbacks, use raw NumPy, and lower cadence if the signal allows; raise Norgate parallel fetch workers in Settings for large loads.",
      "Strategy deadline is wall-clock checked between rebalance days; background jobs are polled with a ceiling and global concurrency is capped (HEIMDALL_MAX_CONCURRENT_JOBS default 2).",
      "There is no hard kill of a single hung on_rebalance call — avoid unbounded loops and giant allocations.",
      "Notebook tables cap at 200 rows and stdout at 30,000 chars; fetches hit live Norgate per cell (no disk cache), so keep iteration ranges/symbol counts sensible.",
      "Each successful accounting run replaces the previous latest run artifacts; export reports you want to keep.",
    ],
  },
  {
    title: "Pick the right engine & surface",
    tone: "var(--text-secondary)",
    points: [
      "Strategy Console, Portfolio & Layers, Risk & Optimization, and /api/accounting/* use the authoritative ledger-backed whole-share accounting engine.",
      "/api/backtest/*, /api/portfolio/*, /api/risk/* (and MCP run_backtest/optimize_portfolio etc.) use the legacy vectorised engine — useful for extra optimizer modes, walk-forward/param walk-forward, crowding/stress/tax diagnostics.",
      "The Risk & Optimization UI currently offers target TE (ex-ante) only; legacy /api/risk/optimize exposes risk_aversion, risk_budget, volatility_target, min_variance, custom, treynor_black.",
      "tax_model is legacy-engine only and requires whole_shares=True; accounting results disclaim tax effects.",
      "Exports differ: accounting runs → CSV zip / Excel / PDF board_review, ic_pack, fact_sheet; legacy optimize → /api/risk/optimize/report/pdf|excel tear sheets.",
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
 * Worked examples data
 * ------------------------------------------------------------------------------------------ */

type ExampleCategory =
  | "Research"
  | "Strategy"
  | "ML"
  | "Futures"
  | "Parameters"
  | "Optimization";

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
  { id: "Strategy", label: "Strategy" },
  { id: "ML", label: "ML" },
  { id: "Futures", label: "Futures" },
  { id: "Parameters", label: "Parameters" },
  { id: "Optimization", label: "Optimization" },
];

const EXAMPLES: Example[] = [
  {
    id: "R1",
    title: "Explore a symbol, PIT index, columns and chart",
    category: "Research",
    environment: "Research Lab notebook",
    summary:
      "Search the live Norgate catalog, inspect instrument metadata, load adjusted bars, read point-in-time index members and membership changes, and render a chart.",
    code: String.raw`# Research Lab notebook — uses only injected data/plot and safe builtins.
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

members = data.index_members("S&P TSX 60", as_of=END)
print(len(members), members.head(5))

details = data.index_details("S&P TSX 60", as_of=END, start=START, end=END)
print("Roster:", details["roster_count"], "Members:", details["member_count"])
if details["changes"] is not None:
    ch = details["changes"]
    print("Added:", ch["added_count"], "Removed:", ch["removed_count"])
    print("Sample removals:", ch["removed"][:5])

plot(bars["adj_close"], title="RY.ca adjusted close")`,
    tips: [
      "No import statements in notebooks; data, plot, pd, np and ml are injected.",
      "Explicit dates beyond the project data cap raise PermissionError; omit end to auto-clamp to the cap.",
      "With adjusted=True, open/high/low/close become CAPITAL-adjusted and close_raw keeps the raw close.",
    ],
  },
  {
    id: "R2",
    title: "Load a bounded universe and summarize returns",
    category: "Research",
    environment: "Research Lab notebook",
    summary:
      "Build a bounded dict of adjusted bars from point-in-time index constituents, skipping symbols with no data in range.",
    code: String.raw`# Build a bounded universe dict from point-in-time index constituents.
START = "2025-06-02"
END = "2026-03-04"

details = data.index_details("S&P TSX 60", as_of=END)
symbols = [m["symbol"] for m in details["members"]][:15]
bars = {}
for s in symbols:
    try:
        bars[s] = data.bars(s, start=START, end=END, adjusted=True)
    except KeyError:
        pass

print("Loaded", len(bars), "symbols")
summary = {}
for s, df in bars.items():
    close = df["close"]
    summary[s] = float(close.iloc[-1] / close.iloc[0] - 1.0)
print(sorted(summary.items(), key=lambda kv: kv[1], reverse=True)[:5])
plot(bars[symbols[0]]["close"], title=f"{symbols[0]} close")`,
    tips: [
      "Try/except KeyError skips symbols with no Norgate history in the requested range.",
      "plot accepts a Series, a DataFrame (numeric columns only), or a dict.",
    ],
  },
  {
    id: "R3",
    title: "Train, evaluate and save a cross-sectional ML model",
    category: "ML",
    environment: "Research Lab notebook",
    summary:
      "Load adjusted bars through Validation end, build a leak-free feature panel, fit Ridge on Train, evaluate Train/Validation, print weights and save a JSON artifact.",
    code: String.raw`# Notebook cell: Train -> Validation research; OOS stays hidden until freeze/OOS evaluation.
UNIVERSE = "S&P TSX 60"
TRAIN_START, TRAIN_END = "2025-06-02", "2026-03-04"
VAL_START, VAL_END = "2026-03-05", "2026-07-21"

members = data.index_members(UNIVERSE, as_of=VAL_END)
symbols = [s for s in members["symbol"].tolist()][:20]

bars = {}
for s in symbols:
    try:
        bars[s] = data.bars(s, start=TRAIN_START, end=VAL_END, adjusted=True)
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
    "tsx_momentum_ridge",
    model,
    description="Ridge on 5/21/63 features fitted on Train window",
    metrics=val_metrics,
)
print(summary["id"], summary["model_type"], summary["n_features"])`,
    tips: [
      "model.fit(..., train_end=TRAIN_END) excludes labels whose label_date spills past the Train end.",
      "The ML template notebook has a separate guarded OOS cell that fails until OOS evaluation is allowed; do not tune on OOS.",
      "ml.save_model is notebook-only; duplicate names raise ValueError unless overwrite=True. Only Ridge/Logistic models can be saved.",
    ],
  },
  {
    id: "R4",
    title: "Load a saved model read-only and score a panel",
    category: "ML",
    environment: "Research Lab notebook",
    summary:
      "List saved model artifacts, load one by name, rebuild a matching panel and convert its read-only scores into target weights.",
    code: String.raw`# Notebook cell: list saved artifacts and load one read-only (by name or id).
saved = ml.list_models()
print([(m["name"], m["model_type"], m["n_features"]) for m in saved])

loaded = ml.load_model("tsx_momentum_ridge")
print("Model features:", loaded.feature_columns_)
print("Label column:", loaded.label_column)

END = "2026-07-21"
members = data.index_members("S&P TSX 60", as_of=END)
symbols = [s for s in members["symbol"].tolist()][:10]
bars = {}
for s in symbols:
    try:
        bars[s] = data.bars(s, start="2025-06-02", end=END, adjusted=True)
    except KeyError:
        pass
panel = ml.build_panel(bars, feature_windows=(5, 21, 63), label_horizon=21)
print(loaded.weights(panel, as_of=END, top_n=5, gross=1.0))

# loaded.fit(panel) raises RuntimeError: saved artifacts are read-only.
# To retrain, create a new ml.CrossSectionalModel(...) and save under a new name or overwrite=True.`,
    tips: [
      "load_model raises KeyError if the id/name does not exist.",
      "Match feature_windows, label_horizon, include_volume and bar adjustment conventions to how the artifact was trained.",
    ],
  },
  {
    id: "S1",
    title: "Equal-weight point-in-time index portfolio (monthly beta core)",
    category: "Strategy",
    environment: "Strategy Console / Portfolio & Layers",
    summary:
      "The minimal survivorship-bias-free strategy: equal-weight whatever names are in today's point-in-time index universe. Use as the project's single beta fund or a smoke test.",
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
      "Choose universe Point-in-time index universe (e.g. S&P TSX 60) and save as Beta fund when this is the passive core.",
      "Whole-share rounding, the 2% cash floor and ADV/liquidity filters can leave small residual cash/exposure differences.",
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
      "WARMUP_DAYS is calendar days; 150 gives comfortable buffer for ~64 trading days plus holidays.",
      "For a stricter academic 12-1 momentum, skip the most recent month (e.g. 252-day lookback, 21-day skip) and increase WARMUP_DAYS (~400).",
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
      "Weekly cadence reduces strategy calls ~5x vs daily while still reacting to a 5-day signal.",
      "Sorted ascending selects the biggest recent losers; for momentum select descending instead.",
    ],
  },
  {
    id: "S4",
    title: "Dollar-neutral long/short low volatility",
    category: "Strategy",
    environment: "Strategy Console",
    summary:
      "Long the lowest-volatility names and short the highest-volatility names with 50% gross per leg — exercises short collateral, borrow fees and whole-share constraints.",
    code: String.raw`# Long lowest-vol names, short highest-vol names (dollar-neutral, 50% gross per leg).
WARMUP_DAYS = 110
REBALANCE_FREQUENCY = "monthly"
RECOMMENDED_MARGIN_MODE = "reg_t"

LOOKBACK = 60
TOP_N = 5

def on_rebalance(snapshot):
    vols = {}
    for sym, bars in snapshot.bars.items():
        if len(bars) < LOOKBACK + 1:
            continue
        close = bars["close"].to_numpy(dtype=float)
        window = close[-(LOOKBACK + 1):]
        prev = window[:-1]
        if (prev <= 0).any():
            continue
        returns = window[1:] / prev - 1.0
        returns = returns[~np.isnan(returns)]
        if len(returns) < 2:
            continue
        vols[sym] = float(np.std(returns, ddof=1))

    ordered = sorted(vols, key=lambda s: vols[s])
    if len(ordered) < TOP_N * 2:
        return {}
    longs = ordered[:TOP_N]
    shorts = ordered[-TOP_N:]
    book = {}
    for s in longs:
        book[s] = 0.5 / TOP_N
    for s in shorts:
        book[s] = -0.5 / TOP_N
    return book`,
    tips: [
      "Shorts post restricted collateral (default 102% of short market value), accrue borrow fees and pay short dividends in the ledger.",
      "RECOMMENDED_MARGIN_MODE is informational only on legacy API runs; the accounting engine uses Settings for margin/collateral/borrow.",
      "np.std uses ddof=1 here to match pandas' default sample standard deviation.",
    ],
  },
  {
    id: "S5",
    title: "Load a saved ML model read-only in a strategy",
    category: "ML",
    environment: "Strategy Console",
    summary:
      "Use a notebook-trained artifact inside on_rebalance: build a bounded panel, load the frozen model by name and convert scores into target weights.",
    code: String.raw`# Strategy Console: score the current cross-section with a frozen notebook-trained model.
MODEL_NAME = "tsx_momentum_ridge"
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
      "The strategy sandbox exposes ml.load_model and ml.list_models read-only — there is no ml.save_model.",
      "Keep feature_windows / label_horizon / include_volume aligned with the saved model's feature_columns_.",
      "Loaded models reject .fit(...) with RuntimeError; retrain in Research Lab if the model is missing or stale.",
    ],
  },
  {
    id: "S6",
    title: "Continuous futures &ES trend with auto roll",
    category: "Futures",
    environment: "Strategy Console (Fixed symbols: &ES)",
    summary:
      "Trade the continuous S&P 500 futures alias &ES with a 200-day trend filter; the accounting engine selects the dated contract and rolls using Settings or per-strategy overrides.",
    code: String.raw`# Trade continuous &ES via a 200-day trend filter; engine picks/rolls the dated contract.
WARMUP_DAYS = 320
REBALANCE_FREQUENCY = "monthly"
STRATEGY_SETTINGS = {
    "futures_contract_offset": 0,          # 0 = front, 1 = next deferred, ...
    "futures_roll_days_before_expiry": 5,  # calendar days before expiry/first notice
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
      "In Strategy Console choose Fixed symbols (advanced / custom) and enter &ES as the universe.",
      "The continuous alias is signal-only: accounting resolves it to dated Norgate contracts, sizes with point_value, rolls with futures_roll events and per-contract margin; continuous_futures_not_tradable is rejected for direct routing.",
      "Set futures_contract_offset=1 to hold the next deferred contract for longer-dated exposure (see built-in ES Futures Trend + Auto Roll examples).",
    ],
  },
  {
    id: "S7",
    title: "Parameter grid + warmup + frequency for walk-forward",
    category: "Parameters",
    environment: "Strategy Console + /api/backtest/param-walk-forward",
    summary:
      "Declare tunable defaults in PARAMS read at call time and a PARAM_GRID candidate space; the param walk-forward endpoint searches the grid on rolling train/test windows.",
    code: String.raw`# Walk-forward-ready strategy: /api/backtest/param-walk-forward searches PARAM_GRID.
WARMUP_DAYS = 160
REBALANCE_FREQUENCY = "monthly"

PARAMS = {"FAST": 20, "SLOW": 60, "TOP_N": 10}
PARAM_GRID = {
    "FAST": [10, 20],
    "SLOW": [50, 60],
    "TOP_N": [5, 10],
}

def on_rebalance(snapshot):
    fast = PARAMS["FAST"]
    slow = PARAMS["SLOW"]
    top_n = PARAMS["TOP_N"]

    scores = {}
    for sym, bars in snapshot.bars.items():
        if len(bars) < slow + 1:
            continue
        close = bars["close"].to_numpy(dtype=float)
        slow_ma = float(close[-slow:].mean())
        if slow_ma <= 0:
            continue
        fast_ma = float(close[-fast:].mean())
        scores[sym] = fast_ma / slow_ma - 1.0

    picked = sorted(scores, key=lambda s: scores[s], reverse=True)[:top_n]
    if not picked:
        return {}
    weight = 1.0 / len(picked)
    return {sym: weight for sym in picked}`,
    tips: [
      "Read PARAMS[...] inside on_rebalance at call time; copying to a module constant breaks per-combination overrides.",
      "PARAM_GRID is only searched by /api/backtest/param-walk-forward (legacy engine) and is interpreted as a Cartesian product of the lists. A normal Strategy Console run uses PARAMS defaults.",
      "Endpoint windows train_window_days=126, test_window_days=21 count trading-day rows; widen dates if no full train+test window fits.",
    ],
  },
  {
    id: "S8",
    title: "Liquidity-filtered equal weight with STRATEGY_SETTINGS",
    category: "Strategy",
    environment: "Strategy Console",
    summary:
      "Screen out low-price/low-ADV names in code and demonstrate literal per-run Settings overrides without touching global Settings.",
    code: String.raw`# Monthly equal weight skipping low-price / low-ADV names; optional per-run Settings overrides.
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
        if len(bars) < 30:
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
      "STRATEGY_SETTINGS must be a literal dict (parsed without executing code) and only allowed fields/aliases are accepted; unknown keys raise StrategySettingsError.",
      "In multi-sleeve books, global book-level execution/cash settings stay global; each sleeve still controls its own REBALANCE_FREQUENCY and warmup/lookback declared in code.",
      "Settings-level min price/ADV filters and ADV caps also apply to opening orders in the accounting engine; inspect rejections if names are being clipped.",
    ],
  },
  {
    id: "O1",
    title: "Custom weighting_code script (legacy /api/risk/optimize)",
    category: "Optimization",
    environment: "API — optimize_mode='custom'",
    summary:
      "Blend a risk-budgeted allocation with a min-variance allocation inside the sandboxed weighting script namespace and return sleeve weights.",
    code: String.raw`# weighting_code for POST /api/risk/optimize with optimize_mode="custom"
# Namespace: strategy-safe builtins + pd, np, mean_variance_weights,
# min_variance_weights, risk_budgeted_weights, portfolio_stats. No import statements.
def compute_weights(mu, cov, sleeve_returns, bounds, max_gross_leverage):
    w_rb = risk_budgeted_weights(
        mu, cov, bounds, max_gross_leverage, 0.05
    )
    w_mv = min_variance_weights(cov, bounds, max_gross_leverage)
    out = {}
    for name in mu.index:
        out[str(name)] = float(0.5 * float(w_rb[name]) + 0.5 * float(w_mv[name]))
    return out`,
    tips: [
      "mu is daily mean return per sleeve (Series), cov is sleeve×sleeve covariance, sleeve_returns is date×sleeve gross returns, bounds is {sleeve: (min, max)}.",
      "Return a plain dict[str, float]; final weights are still scaled by min_cash_pct and max_gross_leverage after solving.",
      "A weighting script error/syntax issue surfaces as StrategyRunError in the response error.",
    ],
  },
  {
    id: "O2",
    title: "Accounting Validation optimization request & interpretation",
    category: "Optimization",
    environment: "API — Risk & Optimization UI path",
    summary:
      "Current UI path calls /api/accounting/optimize/start with target_te and a walk-forward allocation schedule. Read diagnostics.optimization to compare target, ex-ante and realized ex-post TE.",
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
  "optimize_mode": "target_te",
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
      "Replace the placeholder code strings; bounds keys must match sleeve names. max_gross_leverage and min_cash_pct come from Settings.",
      "Read diagnostics.optimization: target_tracking_error, ex_ante_tracking_error (latest/avg/max), te_basis ('benchmark_tracking_error' when a common index total-return benchmark is used, else 'portfolio_volatility'), ex_post_tracking_error / ex_post_benchmark_symbol, weight_history (reason solved vs initial_weights vs fallback_previous_weights), and sleeve_metrics.",
      "Allocations are re-solved walk-forward at allocation_rebalance_frequency using only sleeve returns strictly before each decision date (minimum 5 observations before solving) and execute T+1 close; the final blend is re-simulated through the ledger engine.",
      "Frozen/deployed projects lock the Risk & Optimization page; a frozen optimize OOS request also requires a recorded Validation optimization on the project. Use Portfolio & Layers for the fixed-layers one-time OOS.",
    ],
  },
  {
    id: "O3",
    title: "Legacy risk-budget optimizer with resampling & stress tests",
    category: "Optimization",
    environment: "API — /api/risk/optimize",
    summary:
      "Call the legacy fast-engine optimizer in risk_budget mode, request Michaud resampling, compare an extra benchmark and read stress tests/fundamental-law diagnostics.",
    code: String.raw`POST /api/risk/optimize
Content-Type: application/json

{
  "sleeves": [
    {
      "name": "Alpha Momentum",
      "code": "def on_rebalance(snapshot):\n    ...",
      "symbols": null,
      "universe_index": "S&P TSX 60",
      "min_weight": 0.0,
      "max_weight": 1.0,
      "layer_type": "alpha"
    },
    {
      "name": "Beta Core",
      "code": "def on_rebalance(snapshot):\n    ...",
      "symbols": null,
      "universe_index": "S&P TSX 60",
      "min_weight": 0.0,
      "max_weight": 1.0,
      "layer_type": "beta"
    }
  ],
  "benchmark_symbol": "SPY",
  "start": "2025-06-02",
  "end": "2026-03-04",
  "max_gross_leverage": 1.0,
  "optimize_mode": "risk_budget",
  "target_tracking_error": 0.05,
  "covariance_model": "shrinkage",
  "run_resampling": true,
  "n_resamples": 200,
  "compare_benchmark_symbols": ["QQQ"]
}`,
    tips: [
      "Legacy modes: risk_aversion, risk_budget, volatility_target, min_variance, custom, treynor_black. Risk & Optimization UI currently uses only accounting target_te.",
      "Response fields include weights, ex_ante_tracking_error_annualized, ex_ante_var_95, frontier, sleeve_fundamental_law, transfer_coefficient, stress_tests, resampled_weights, treynor_black diagnostics, additional_benchmarks and gross/net metrics.",
      "Legacy tax_model only works with whole_shares=true; accounting results do not model taxes. Legacy reports: POST /api/risk/optimize/report/pdf|excel.",
    ],
  },
];

/* --------------------------------------------------------------------------------------------
 * Gotchas & reference links
 * ------------------------------------------------------------------------------------------ */

const GOTCHAS: { symptom: string; cause: string; fix: string }[] = [
  {
    symptom: "NameError: name 'data' is not defined in Strategy Console",
    cause: "data/search/bars/index helpers exist only in Research Lab notebooks; strategies receive snapshot.bars only.",
    fix: "Do data research in Research Lab; use snapshot.bars inside on_rebalance.",
  },
  {
    symptom: "ImportError: imports are not allowed … / KeyError: '__import__'",
    cause: "Arbitrary imports are blocked; strategy __import__ only permits numpy/pandas module roots; notebook safe builtins have no __import__.",
    fix: "Use injected pd, np, data, ml, plot; no requests/os/math/import statements.",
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
    fix: "Use the project's exact split dates from GET /api/projects/{id}, or omit split_stage for custom dates that end before OOS start while building.",
  },
  {
    symptom: "Backtest starts later than requested / Warmup start adjusted",
    cause: "WARMUP_DAYS asks for more pre-start history than the data source covers; effective start shifts to data_coverage_start + warmup.",
    fix: "Lower WARMUP_DAYS, choose a later start or wider end, and check diagnostics.warmup.",
  },
  {
    symptom: "Run errors: not enough price history for warmup",
    cause: "After warmup resolution the effective start is on/after the requested end.",
    fix: "Widen the date range, move the start later, or reduce WARMUP_DAYS/lookback_days.",
  },
  {
    symptom: "Flat / low-exposure result with a Liquidity / capacity limited banner",
    cause: "Whole-share rounding, ADV participation cap, residual expiry, min price/ADV filters, or illiquid small caps at large AUM.",
    fix: "Check Rejections & Execution Exceptions and execution_capacity; adjust AUM, filters, universe or residual carry.",
  },
  {
    symptom: "on_rebalance returns a Series/list and the run fails",
    cause: "Contract requires a plain dict[str, float].",
    fix: "Return weights.to_dict() or construct a dict instead.",
  },
  {
    symptom: "RuntimeError: Loaded ML model artifacts are read-only; create a new CrossSectionalModel to retrain.",
    cause: "Calling .fit() on a model returned by ml.load_model.",
    fix: "Train a new ml.CrossSectionalModel in Research Lab; use loaded artifacts only for predict_scores/weights/evaluate.",
  },
  {
    symptom: "Strategy code has no PARAM_GRID declared",
    cause: "Called /api/backtest/param-walk-forward on code without PARAM_GRID/PARAMS, or copied PARAMS into module constants instead of reading at call time.",
    fix: "Declare PARAM_GRID and read PARAMS['NAME'] inside on_rebalance.",
  },
  {
    symptom: "Notebook df['close'] differs from strategy snapshot.bars[sym]['close']",
    cause: "data.bars(adjusted=False) returns raw OHLC plus adj_*; strategy sees CAPITAL-adjusted OHLC as open/high/low/close.",
    fix: "Use adjusted=True in notebooks (or adj_close) when matching strategy signal prices.",
  },
  {
    symptom: "Continuous &ES errors / continuous_futures_not_tradable",
    cause: "Missing futures contract list/entitlement, alias typo, or using a continuous alias where only dated contracts are routable.",
    fix: "Use fixed symbols ['&ES'] in the strategy's universe, ensure futures entitlement, configure futures_contract_offset/roll days; accounting resolves rolls.",
  },
  {
    symptom: "Accounting result differs from legacy /api/backtest or /api/risk",
    cause: "Accounting is whole-share ledger execution with Settings cash/leverage/costs/short/futures; legacy is a vectorised approximation unless whole_shares=True.",
    fix: "Use Strategy Console / Portfolio & Layers / Risk UI or /api/accounting/* for authoritative ledger results; legacy APIs add research-only modes/diagnostics.",
  },
  {
    symptom: "Taxes missing from accounting results",
    cause: "tax_model is wired only into the legacy engine and requires whole_shares=True; accounting results disclaim taxes.",
    fix: "Use legacy /api/backtest, /api/portfolio or /api/risk with whole_shares=True and tax_model.enabled=True if a federal estimate is needed.",
  },
  {
    symptom: "OOS optimization rejected: run a Validation optimization first",
    cause: "A frozen optimize OOS request requires a recorded Validation optimization on the project.",
    fix: "Run optimize on the Validation window while building with project_id + split_stage='validation', or use fixed-layers one-time OOS in Portfolio & Layers.",
  },
  {
    symptom: "Project dates return 409 / no unfreeze",
    cause: "Dates are immutable at creation; freeze/deploy are irreversible; there is no OOS reset.",
    fix: "Choose dates carefully at creation; create a new project if different splits are needed.",
  },
];

const REFERENCES: { path: string; blurb: string }[] = [
  { path: "docs/FUNCTIONS_EXAMPLES.md", blurb: "This page as Markdown: full function reference, best practices, examples, gotchas." },
  { path: "docs/WRITING_STRATEGIES.md", blurb: "How to write and optimize on_rebalance code, timing contract and patterns." },
  { path: "docs/ML_FRAMEWORK.md", blurb: "ml helper API, cross-sectional models, plain-JSON model artifacts." },
  { path: "docs/ACCOUNTING.md", blurb: "Ledger engine, whole-share execution, cash/shorts/futures, Norgate data." },
  { path: "docs/API.md", blurb: "REST endpoint reference including accounting/risk/legacy routes." },
  { path: "docs/USER_GUIDE.md", blurb: "Full human operator guide and FAQ." },
];

/* --------------------------------------------------------------------------------------------
 * UI components
 * ------------------------------------------------------------------------------------------ */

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
    <section id={id} className="panel p-4" style={{ scrollMarginTop: 12 }}>
      <div className="mb-3">
        <div className="panel-label">{eyebrow}</div>
        <h2 className="mt-0.5 text-[14px] font-semibold tracking-tight">{title}</h2>
        {description && (
          <p className="mt-1 max-w-4xl text-[11.5px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
            {description}
          </p>
        )}
      </div>
      {children}
    </section>
  );
}

function Card({
  title,
  tone = "var(--series-1)",
  children,
}: {
  title: string;
  tone?: string;
  children: ReactNode;
}) {
  return (
    <div
      className="rounded border p-3"
      style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
    >
      <div className="mb-1.5 text-[11.5px] font-semibold" style={{ color: tone }}>
        {title}
      </div>
      {children}
    </div>
  );
}

function CodeBlock({ code, label }: { code: string; label?: string }) {
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    try {
      if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(code);
      } else if (typeof document !== "undefined") {
        const area = document.createElement("textarea");
        area.value = code;
        area.setAttribute("readonly", "");
        area.style.position = "fixed";
        area.style.opacity = "0";
        document.body.appendChild(area);
        area.select();
        document.execCommand("copy");
        document.body.removeChild(area);
      }
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="overflow-hidden rounded border" style={{ borderColor: "var(--border)", background: "var(--plane)" }}>
      <div
        className="flex items-center justify-between gap-2 border-b px-2.5 py-1.5"
        style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
      >
        <span className="truncate text-[10px] font-medium uppercase tracking-wide" style={{ color: "var(--text-muted)" }}>
          {label ?? "Code"}
        </span>
        <button
          type="button"
          onClick={() => void copy()}
          className="rounded px-2 py-0.5 text-[10.5px] transition-colors"
          style={{
            background: copied ? "rgba(12, 163, 12, 0.16)" : "var(--panel)",
            color: copied ? "var(--status-good)" : "var(--series-1)",
            border: "1px solid var(--border)",
          }}
        >
          {copied ? "Copied ✓" : "Copy"}
        </button>
      </div>
      <pre className="tabular overflow-x-auto p-3 text-[10.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
        <code>{code}</code>
      </pre>
    </div>
  );
}

function FunctionEntryCard({ entry }: { entry: FnEntry }) {
  return (
    <div
      className="rounded border p-3"
      style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <code className="tabular text-[11.5px] font-semibold" style={{ color: "var(--series-1)" }}>
          {entry.name}
        </code>
        {entry.returns && (
          <span
            className="rounded px-1.5 py-0.5 text-[10px]"
            style={{ background: "var(--panel)", color: "var(--text-secondary)" }}
          >
            {entry.returns}
          </span>
        )}
      </div>
      <pre
        className="tabular mt-1.5 overflow-x-auto rounded px-2 py-1.5 text-[10.5px]"
        style={{ background: "var(--plane)", color: "var(--text-secondary)" }}
      >
        <code>{entry.signature}</code>
      </pre>
      <p className="mt-2 text-[11px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
        {entry.notes}
      </p>
    </div>
  );
}

/* --------------------------------------------------------------------------------------------
 * Page
 * ------------------------------------------------------------------------------------------ */

export default function GuideExamplesPage() {
  const [activeToc, setActiveToc] = useState<string>("functions");
  const [query, setQuery] = useState("");
  const [fnCategory, setFnCategory] = useState<string>("all");
  const [exampleCategory, setExampleCategory] = useState<"all" | ExampleCategory>("all");

  const normalizedQuery = query.trim().toLowerCase();

  const visibleCategories = useMemo(
    () =>
      FN_CATEGORIES.filter((cat) => fnCategory === "all" || cat.id === fnCategory)
        .map((cat) => ({
          ...cat,
          entries: cat.entries.filter((entry) => {
            if (!normalizedQuery) return true;
            const hay = `${entry.name} ${entry.signature} ${entry.returns ?? ""} ${entry.notes}`.toLowerCase();
            return hay.includes(normalizedQuery);
          }),
        }))
        .filter((cat) => cat.entries.length > 0),
    [fnCategory, normalizedQuery]
  );

  const functionMatchCount = useMemo(
    () => visibleCategories.reduce((total, cat) => total + cat.entries.length, 0),
    [visibleCategories]
  );

  const visibleExamples = useMemo(
    () =>
      EXAMPLES.filter((ex) => {
        if (exampleCategory !== "all" && ex.category !== exampleCategory) return false;
        if (!normalizedQuery) return true;
        const hay = `${ex.id} ${ex.title} ${ex.category} ${ex.environment} ${ex.summary} ${ex.code} ${ex.tips.join(" ")}`.toLowerCase();
        return hay.includes(normalizedQuery);
      }),
    [exampleCategory, normalizedQuery]
  );

  const exampleCountFor = (id: "all" | ExampleCategory) =>
    id === "all" ? EXAMPLES.length : EXAMPLES.filter((ex) => ex.category === id).length;

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-4">
      {/* Breadcrumb + tabs */}
      <div className="panel flex flex-wrap items-center justify-between gap-2 p-2">
        <div className="flex flex-wrap items-center gap-1.5 text-[11.5px]">
          <Link
            href="/guides"
            className="rounded px-2 py-1 transition-colors"
            style={{ background: "var(--panel-raised)", color: "var(--series-1)" }}
          >
            ← Guides overview
          </Link>
          <Link
            href="/guides/examples"
            aria-current="page"
            className="rounded px-2.5 py-1 font-medium"
            style={{ background: "var(--series-1)", color: "var(--plane)" }}
          >
            Functions &amp; examples
          </Link>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {QUICK_LINKS.filter((l) => l.href !== "/guides").map((l) => (
            <Link
              key={l.href}
              href={l.href}
              className="rounded px-2 py-1 text-[10.5px] transition-colors"
              style={{ background: "var(--panel-raised)", color: "var(--text-secondary)" }}
            >
              {l.label}
            </Link>
          ))}
        </div>
      </div>

      {/* Hero */}
      <section className="panel overflow-hidden">
        <div
          className="border-b p-5"
          style={{
            borderColor: "var(--border)",
            background:
              "radial-gradient(1100px 320px at 0% 0%, rgba(57, 135, 229, 0.14), transparent 62%), radial-gradient(700px 220px at 100% 0%, rgba(25, 158, 112, 0.10), transparent 65%)",
          }}
        >
          <div className="flex flex-wrap items-start justify-between gap-5">
            <div className="min-w-0 max-w-2xl">
              <div className="panel-label mb-1.5">Guide · Functions &amp; examples</div>
              <h1 className="text-xl font-semibold tracking-tight">
                Available functions, sandboxes and worked examples
              </h1>
              <p className="mt-2 text-[12.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                Exact signatures, columns and limits for Research Lab notebooks and the Strategy
                Console runtime, plus the optimization modes actually exposed by the current UI
                and APIs. Every worked example is copyable and uses only injected objects and
                safe builtins. Markdown version:{" "}
                <code className="tabular">docs/FUNCTIONS_EXAMPLES.md</code>.
              </p>
            </div>
            <div className="w-full max-w-xs rounded border p-3 text-[11px]" style={{ borderColor: "var(--border)", background: "var(--panel)" }}>
              <div className="panel-label mb-2">At a glance</div>
              <div className="flex flex-col gap-2" style={{ color: "var(--text-secondary)" }}>
                <div>
                  <b style={{ color: "var(--series-1)" }}>Research notebook:</b> pd, np, ml, data, plot
                  — no imports; persistent session kernel; tables cap at 200 rows.
                </div>
                <div>
                  <b style={{ color: "var(--series-2)" }}>Strategy runtime:</b> pd, np, ml (no save_model)
                  + snapshot.as_of / snapshot.bars; signal N executes N+1 close.
                </div>
                <div>
                  <b style={{ color: "var(--series-4)" }}>Optimization:</b> UI runs ledger accounting
                  target TE (ex-ante, walk-forward monthly); legacy /api/risk/optimize exposes 6 modes.
                </div>
                <div>
                  <b style={{ color: "var(--status-warning)" }}>OOS gate:</b> OOS data hidden while building
                  and before one-time OOS evaluation; dates immutable; no reset.
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[210px_minmax(0,1fr)]">
        {/* Desktop TOC */}
        <aside className="hidden xl:block">
          <div className="panel sticky top-0 p-2">
            <div className="panel-label px-2 pb-1.5 pt-1">On this page</div>
            <nav className="flex flex-col">
              {TOC.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => jumpTo(item.id, setActiveToc)}
                  className="block px-2 py-1 text-left text-[11.5px] transition-colors"
                  style={{
                    color: activeToc === item.id ? "var(--text-primary)" : "var(--text-muted)",
                    background: activeToc === item.id ? "var(--panel-raised)" : "transparent",
                    borderLeft:
                      activeToc === item.id ? "2px solid var(--series-1)" : "2px solid transparent",
                  }}
                >
                  {item.label}
                </button>
              ))}
            </nav>
            <div
              className="mt-2 border-t px-2 pt-2 text-[10px] leading-snug"
              style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
            >
              Single-operator research sandboxes, not a hard security boundary. Simulated results —
              not investment advice. Live Paper is IBKR paper-only.
            </div>
          </div>
        </aside>

        {/* Content */}
        <div className="flex min-w-0 flex-col gap-4">
          {/* Mobile TOC */}
          <div className="panel flex flex-wrap gap-1.5 p-2 xl:hidden">
            {TOC.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => jumpTo(item.id, setActiveToc)}
                className="rounded px-2 py-1 text-[10.5px]"
                style={{
                  background: activeToc === item.id ? "var(--series-1)" : "var(--panel-raised)",
                  color: activeToc === item.id ? "var(--plane)" : "var(--text-secondary)",
                }}
              >
                {item.label}
              </button>
            ))}
          </div>

          <Section
            id="functions"
            eyebrow="01 · Reference"
            title="Searchable functions & APIs"
            description="Filter by category or type to search signatures, columns, return shapes and rules across Research DataAPI, notebook runtime, Strategy Console, ML, optimization and platform endpoints. The search box filters worked examples below too."
          >
            {/* Search + category chips */}
            <div
              className="rounded border p-3"
              style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
            >
              <div className="flex flex-wrap items-center gap-2">
                <input
                  className="input flex-1"
                  style={{ minWidth: 220 }}
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Search functions, signatures, columns, modes… e.g. data.bars, label_date, target_te"
                  aria-label="Search functions and examples"
                />
                {query && (
                  <button
                    type="button"
                    onClick={() => setQuery("")}
                    className="rounded px-2.5 py-1.5 text-[11px]"
                    style={{ background: "var(--panel)", color: "var(--text-secondary)", border: "1px solid var(--border)" }}
                  >
                    Clear
                  </button>
                )}
              </div>
              <div className="mt-2.5 flex flex-wrap gap-1.5">
                <button
                  type="button"
                  onClick={() => setFnCategory("all")}
                  className="rounded px-2 py-1 text-[10.5px]"
                  style={{
                    background: fnCategory === "all" ? "var(--series-1)" : "var(--panel)",
                    color: fnCategory === "all" ? "var(--plane)" : "var(--text-secondary)",
                    border: "1px solid var(--border)",
                  }}
                >
                  All ({FN_CATEGORIES.reduce((n, cat) => n + cat.entries.length, 0)})
                </button>
                {FN_CATEGORIES.map((cat) => (
                  <button
                    key={cat.id}
                    type="button"
                    onClick={() => setFnCategory(cat.id)}
                    className="rounded px-2 py-1 text-[10.5px]"
                    style={{
                      background: fnCategory === cat.id ? cat.accent : "var(--panel)",
                      color: fnCategory === cat.id ? "var(--plane)" : "var(--text-secondary)",
                      border: "1px solid var(--border)",
                    }}
                  >
                    {cat.title.split(" — ")[0]} ({cat.entries.length})
                  </button>
                ))}
              </div>
              <div className="mt-2 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                Showing <b style={{ color: "var(--text-primary)" }}>{functionMatchCount}</b> matching{" "}
                {functionMatchCount === 1 ? "entry" : "entries"}
                {normalizedQuery ? ` for “${query.trim()}”` : ""}.
              </div>
            </div>

            {/* Categories */}
            <div className="mt-3 flex flex-col gap-4">
              {visibleCategories.length === 0 && (
                <div className="rounded border p-4 text-[12px]" style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}>
                  No functions match that search/filter. Try clearing the search or selecting All.
                </div>
              )}
              {visibleCategories.map((cat) => (
                <div key={cat.id} id={`fn-${cat.id}`}>
                  <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="h-2 w-2 rounded-full" style={{ background: cat.accent }} />
                        <h3 className="text-[12.5px] font-semibold" style={{ color: cat.accent }}>
                          {cat.title}
                        </h3>
                      </div>
                      <p className="mt-1 max-w-4xl text-[11px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
                        {cat.blurb}
                      </p>
                    </div>
                    <span className="tabular text-[10px]" style={{ color: "var(--text-muted)" }}>
                      {cat.entries.length} {cat.entries.length === 1 ? "entry" : "entries"}
                    </span>
                  </div>
                  <div className="grid grid-cols-1 gap-2 xl:grid-cols-2">
                    {cat.entries.map((entry) => (
                      <FunctionEntryCard key={`${cat.id}-${entry.name}`} entry={entry} />
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </Section>

          <Section
            id="best-practices"
            eyebrow="02 · Performance & correctness"
            title="Best practices for optimized code"
            description="Correctness gates first (no lookahead, warmup, PIT membership, OOS), then speed and realism. The biggest strategy runtime lever is always how you slice and score inside on_rebalance."
          >
            <div className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
              {BEST_PRACTICES.map((bp) => (
                <Card key={bp.title} title={bp.title} tone={bp.tone}>
                  <ul className="flex list-disc flex-col gap-1 pl-4 text-[11px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                    {bp.points.map((p) => (
                      <li key={p}>{p}</li>
                    ))}
                  </ul>
                </Card>
              ))}
            </div>
            <div className="mt-3 grid grid-cols-1 gap-3 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,0.75fr)]">
              <CodeBlock code={HOT_LOOP_SNIPPET} label="Fast bounded NumPy pattern" />
              <div className="rounded border p-3" style={{ borderColor: "var(--border)" }}>
                <div className="panel-label mb-2 text-[10px]">Rule of thumb</div>
                <ul className="flex flex-col gap-2 text-[11px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                  <li><b>Slow:</b> chained pandas over full history per symbol per day (often 15–45× slower).</li>
                  <li><b>Fast:</b> slice last N rows, convert once to NumPy, use scalar/vector ops; pass ddof=1 explicitly.</li>
                  <li><b>Cheapest:</b> declare the natural REBALANCE_FREQUENCY — monthly is ~21× fewer on_rebalance calls than daily.</li>
                  <li><b>Realism:</b> whole-share rounding, ADV caps, price/ADV filters and the 2% cash floor can shape results as much as the signal.</li>
                </ul>
              </div>
            </div>
          </Section>

          <Section
            id="examples"
            eyebrow="03 · Copy & adapt"
            title="Worked examples library"
            description="Copy-pasteable examples for Research Lab notebooks and Strategy Console (plus API examples for the optimizer). Each block shows where it runs and which API surface it targets."
          >
            <div className="flex flex-wrap items-center gap-1.5">
              {EXAMPLE_CATEGORIES.map((cat) => (
                <button
                  key={cat.id}
                  type="button"
                  onClick={() => setExampleCategory(cat.id)}
                  className="rounded px-2 py-1 text-[10.5px]"
                  style={{
                    background: exampleCategory === cat.id ? "var(--series-1)" : "var(--panel-raised)",
                    color: exampleCategory === cat.id ? "var(--plane)" : "var(--text-secondary)",
                    border: "1px solid var(--border)",
                  }}
                >
                  {cat.label} ({exampleCountFor(cat.id)})
                </button>
              ))}
              <span className="ml-auto text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                Showing {visibleExamples.length} of {EXAMPLES.length}
                {normalizedQuery ? " (search active)" : ""}
              </span>
            </div>

            <div className="mt-3 flex flex-col gap-3">
              {visibleExamples.length === 0 && (
                <div className="rounded border p-4 text-[12px]" style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}>
                  No examples match that filter/search. Clear the search or pick All.
                </div>
              )}
              {visibleExamples.map((ex) => (
                <article
                  key={ex.id}
                  className="rounded border p-3"
                  style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className="tabular rounded px-1.5 py-0.5 text-[10px] font-semibold"
                          style={{ background: "var(--panel)", color: "var(--series-1)" }}
                        >
                          {ex.id}
                        </span>
                        <span
                          className="rounded px-1.5 py-0.5 text-[10px]"
                          style={{
                            background: "var(--panel)",
                            color:
                              ex.category === "Futures"
                                ? "var(--series-2)"
                                : ex.category === "ML"
                                  ? "var(--series-6)"
                                  : ex.category === "Optimization"
                                    ? "var(--series-4)"
                                    : ex.category === "Research"
                                      ? "var(--series-3)"
                                      : "var(--series-1)",
                          }}
                        >
                          {ex.category}
                        </span>
                        <span className="text-[10px] uppercase tracking-wide" style={{ color: "var(--text-muted)" }}>
                          {ex.environment}
                        </span>
                      </div>
                      <h3 className="mt-1.5 text-[12.5px] font-semibold">{ex.title}</h3>
                      <p className="mt-1 max-w-4xl text-[11.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                        {ex.summary}
                      </p>
                    </div>
                  </div>
                  <div className="mt-2.5">
                    <CodeBlock code={ex.code} label={ex.environment} />
                  </div>
                  {ex.tips.length > 0 && (
                    <ul className="mt-2.5 flex list-disc flex-col gap-1 pl-5 text-[10.5px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
                      {ex.tips.map((tip) => (
                        <li key={tip}>{tip}</li>
                      ))}
                    </ul>
                  )}
                </article>
              ))}
            </div>
          </Section>

          <Section
            id="gotchas"
            eyebrow="04 · Limits & traps"
            title="Common gotchas and unsupported assumptions"
            description="Known sandbox limits, engine differences and failure modes — check here before assuming a library, import, column or endpoint exists."
          >
            <div className="overflow-x-auto rounded border" style={{ borderColor: "var(--border)" }}>
              <table className="w-full min-w-[860px] text-[11px]">
                <thead>
                  <tr style={{ color: "var(--text-muted)", background: "var(--panel-raised)" }}>
                    <th className="px-3 py-2 text-left font-semibold">Symptom / assumption</th>
                    <th className="px-3 py-2 text-left font-semibold">Cause / reality</th>
                    <th className="px-3 py-2 text-left font-semibold">Fix</th>
                  </tr>
                </thead>
                <tbody>
                  {GOTCHAS.map((g, idx) => (
                    <tr key={g.symptom} style={{ borderTop: "1px solid var(--border)", background: idx % 2 === 0 ? "transparent" : "var(--panel-raised)" }}>
                      <td className="px-3 py-2 align-top" style={{ color: "var(--text-primary)" }}>{g.symptom}</td>
                      <td className="px-3 py-2 align-top" style={{ color: "var(--text-secondary)" }}>{g.cause}</td>
                      <td className="px-3 py-2 align-top" style={{ color: "var(--text-muted)" }}>{g.fix}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Section>

          {/* Reference library */}
          <section className="panel p-4">
            <div className="panel-label mb-1">Reference library</div>
            <h2 className="mb-3 text-[14px] font-semibold tracking-tight">Repository documentation</h2>
            <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
              {REFERENCES.map((d) => (
                <div key={d.path} className="rounded border px-3 py-2" style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}>
                  <code className="tabular text-[11px]" style={{ color: "var(--series-1)" }}>{d.path}</code>
                  <div className="mt-0.5 text-[10.5px]" style={{ color: "var(--text-muted)" }}>{d.blurb}</div>
                </div>
              ))}
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
