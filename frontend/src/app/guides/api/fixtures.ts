/* Reusable example objects shared by the API reference catalog, runbook and Markdown guide. */

export const MOMENTUM_CODE = `def on_rebalance(snapshot):
    scored = []
    for sym in sorted(snapshot.bars.keys()):
        df = snapshot.bars.get(sym)
        if df is None or len(df) < 120:
            continue
        close = df["close"].dropna()
        if len(close) < 120:
            continue
        scored.append((float(close.iloc[-1] / close.iloc[-120] - 1.0), sym))
    scored.sort(reverse=True)
    top = [sym for _, sym in scored[:15]]
    if not top:
        return {}
    w = 1.0 / len(top)
    return {s: w for s in top}`;

export const EQUAL_WEIGHT_CODE = `def on_rebalance(snapshot):
    symbols = sorted(snapshot.bars.keys())
    if not symbols:
        return {}
    w = 1.0 / len(symbols)
    return {s: w for s in symbols}`;

export const PROJECT_ID = "a1b2c3d4e5f6";
export const STRATEGY_ID = "st_7c1d2e3f4a5b";
export const BETA_STRATEGY_ID = "st_2b3c4d5e6f7a";
export const PORTFOLIO_ID = "pf_9a8b7c6d5e4f";
export const NOTEBOOK_ID = "nb_4e5f6a7b8c9d";
export const RUN_ID = "9f8e7d6c5b4a";
export const JOB_ID = "3c2b1a0f9e8d";
export const PENDING_ACTION_ID = "pa_5d6e7f8a9b0c";

export const SPLITS = {
  train: { start: "2025-06-02", end: "2026-03-04" },
  validation: { start: "2026-03-05", end: "2026-07-21" },
  oos: { start: "2026-07-22", end: "2026-12-15" },
};

export const PROJECT_CREATE_BODY = {
  name: "TSX Momentum Study",
  description: "Research momentum effects in the S&P/TSX 60.",
  universe_index: "S&P TSX 60",
  benchmark_symbol: "$SPTSX60TR.ca",
  start: "2025-06-02",
  end: "2026-12-15",
  splits: SPLITS,
  notes: "",
};

export const PROJECT_EXAMPLE = {
  id: PROJECT_ID,
  name: "TSX Momentum Study",
  description: "Research momentum effects in the S&P/TSX 60.",
  current_step: "research",
  start: "2025-06-02",
  end: "2026-12-15",
  splits: SPLITS,
  universe_index: "S&P TSX 60",
  benchmark_symbol: "$SPTSX60TR.ca",
  notebook_ids: [] as string[],
  strategy_ids: [] as string[],
  portfolio_ids: [] as string[],
  notes: "",
  status: "building",
  frozen_at: null as string | null,
  deployed_at: null as string | null,
  deployment: {} as Record<string, unknown>,
  oos_evaluated: false,
  oos_evaluated_at: null as string | null,
  oos_evaluation_run_id: null as string | null,
  oos_evaluation_kind: null as string | null,
  oos_evaluation_name: null as string | null,
  oos_evaluation_summary: {} as Record<string, unknown>,
  oos_framework: null as string | null,
  validation_optimization_run_id: null as string | null,
  validation_optimization_at: null as string | null,
  validation_optimization_name: null as string | null,
  validation_optimization_summary: {} as Record<string, unknown>,
  validation_optimization_mode: null as string | null,
  validation_optimization_target_tracking_error: null as number | null,
  validation_optimization_allocation_rebalance_frequency: null as string | null,
  created_at: "2026-12-19T14:02:11.482913+00:00",
  updated_at: "2026-12-19T14:02:11.482913+00:00",
};

export const STRATEGY_EXAMPLE = {
  id: STRATEGY_ID,
  name: "TSX Momentum (Alpha)",
  code: MOMENTUM_CODE,
  symbols: null,
  universe_index: "S&P TSX 60",
  layer_type: "alpha",
};

export const BETA_STRATEGY_EXAMPLE = {
  id: BETA_STRATEGY_ID,
  name: "TSX Equal-Weight Core (Beta)",
  code: EQUAL_WEIGHT_CODE,
  symbols: null,
  universe_index: "S&P TSX 60",
  layer_type: "beta",
};

export const PORTFOLIO_EXAMPLE = {
  id: PORTFOLIO_ID,
  name: "TSX 70/30 Layered Book",
  benchmark_symbol: "$SPTSX60TR.ca",
  compare_benchmark_symbols: [] as string[],
  sleeves: [
    {
      name: "TSX Momentum",
      code: MOMENTUM_CODE,
      symbols: null,
      universe_index: "S&P TSX 60",
      weight: 0.7,
      enforce_membership_eligibility: false,
      layer_type: "alpha",
    },
    {
      name: "TSX Core Beta",
      code: EQUAL_WEIGHT_CODE,
      symbols: null,
      universe_index: "S&P TSX 60",
      weight: 0.3,
      enforce_membership_eligibility: false,
      layer_type: "beta",
    },
  ],
};

export const ACCOUNTING_SLEEVES = [
  {
    name: "TSX Momentum",
    code: MOMENTUM_CODE,
    symbols: null,
    universe_index: "S&P TSX 60",
    weight: 0.7,
  },
  {
    name: "TSX Core Beta",
    code: EQUAL_WEIGHT_CODE,
    symbols: null,
    universe_index: "S&P TSX 60",
    weight: 0.3,
  },
];

export const COST_TOTALS_EXAMPLE = {
  commissions: 1284.5,
  interest_income: 0.0,
  interest_expense: 0.0,
  fx_pnl: 0.0,
  dividends: 186420.25,
  realized_gain: 51230.75,
  unrealized_gain: 640000.0,
  futures_mtm: 0.0,
  mer: 100000.0,
  short_borrow_expense: 0.0,
  dividend_expense: 0.0,
};

export const WARMUP_DIAGNOSTIC_EXAMPLE = {
  requested_start: "2025-06-02",
  effective_start: "2025-06-02",
  data_coverage_start: "2024-01-02",
  warmup_days: 0,
  start_adjusted: false,
};

export const EXECUTION_CAPACITY_EXAMPLE = {
  avg_gross_exposure_pct_nav: 0.958,
  max_gross_exposure_pct_nav: 0.998,
  avg_cash_pct_nav: 0.042,
  orders_capped: 2,
  residual_orders_expired: 2,
  below_min_adv_rejections: 0,
  capacity_limited: false,
};

export const DIAGNOSTICS_EXAMPLE = {
  strategy_runner: {
    elapsed_seconds: 1.42,
    total_rebalance_days: 196,
    empty_weight_days: 0,
    effective_lookback_days: 0,
  },
  warmup: WARMUP_DIAGNOSTIC_EXAMPLE,
  policy_rate_symbols_used: { CAD: "%CACRT" },
  policy_rate_symbols_missing: [],
  fx_symbols_used: {},
  execution_capacity: EXECUTION_CAPACITY_EXAMPLE,
  benchmark: {
    symbol: "$SPTSX60TR.ca",
    name: "S&P/TSX 60 Total Return",
    kind: "index",
  },
  research_window: { project_id: PROJECT_ID, split_stage: "train" },
};

export const SUMMARY_METRICS_EXAMPLE = {
  annualized_return: 0.113742,
  annualized_vol: 0.142986,
  sharpe: 0.7954,
  sortino: 1.0812,
  calmar: 0.9127,
  omega: 1.3341,
  max_drawdown: -0.124635,
  max_drawdown_duration_days: 47,
  ulcer_index: 0.0412,
  historical_var_95: -0.0124,
  historical_cvar_95: -0.0181,
  skewness: -0.21,
  kurtosis: 3.42,
  positive_day_rate: 0.532,
  best_day: 0.0312,
  worst_day: -0.0278,
  trading_days: 196,
};

export const SUMMARY_EXAMPLE = {
  initial_capital: 10000000.0,
  final_nav: 10641850.5,
  total_return: 0.064185,
  ...SUMMARY_METRICS_EXAMPLE,
  fills: 214,
  rejected: 6,
  rejected_by_reason: { residual_expired: 4, below_min_price: 2 },
  residuals: 2,
  cost_totals: COST_TOTALS_EXAMPLE,
  diagnostics: DIAGNOSTICS_EXAMPLE,
};

export const BENCHMARK_EXAMPLE = {
  symbol: "$SPTSX60TR.ca",
  name: "S&P/TSX 60 Total Return",
  kind: "index",
  nav: [
    { date: "2025-06-02", nav: 10000000.0 },
    { date: "2026-03-04", nav: 10482000.0 },
  ],
  returns: [
    { date: "2025-06-02", return: 0.0 },
    { date: "2025-06-03", return: 0.0024 },
  ],
  metrics: {
    total_return: 0.0482,
    annualized_return: 0.0451,
    annualized_vol: 0.1102,
    sharpe: 0.4093,
    sortino: 0.5612,
    calmar: 0.612,
    omega: 1.142,
    max_drawdown: -0.0737,
    max_drawdown_duration_days: 38,
    ulcer_index: 0.021,
    historical_var_95: -0.0102,
    historical_cvar_95: -0.0148,
    skewness: -0.3,
    kurtosis: 3.6,
    positive_day_rate: 0.515,
    best_day: 0.0241,
    worst_day: -0.0222,
    trading_days: 196,
  },
  comparison: {
    information_ratio: 0.4921,
    tracking_error: 0.0321,
    active_return_annualized: 0.0158,
    hit_rate: 0.524,
    max_drawdown: -0.124635,
    max_drawdown_duration_days: 47,
    ulcer_index: 0.0412,
    sharpe: 0.7954,
    benchmark_sharpe: 0.4093,
    sortino: 1.0812,
    calmar: 0.9127,
    omega: 1.3341,
    skewness: -0.21,
    kurtosis: 3.42,
    historical_var_95: -0.0124,
    historical_cvar_95: -0.0181,
    jensens_alpha: 0.0187,
    beta: 0.8112,
    up_capture: 0.9021,
    down_capture: 0.7734,
    appraisal_ratio: 0.4921,
    correlation: 0.8612,
    r_squared: 0.7417,
    treynor_ratio: 0.0121,
    m2_absolute: 0.0761,
    m2_alpha: 0.0284,
  },
};

export const ACCOUNTING_RESULT_EXAMPLE = {
  ok: true,
  error: null,
  run_id: RUN_ID,
  nav: [
    { date: "2025-06-02", nav: 10000000.0 },
    { date: "2026-03-04", nav: 10641850.5 },
  ],
  returns: [
    { date: "2025-06-02", return: 0.0 },
    { date: "2025-06-03", return: 0.0031 },
  ],
  cost_totals: COST_TOTALS_EXAMPLE,
  summary: SUMMARY_EXAMPLE,
  fills: [
    {
      date: "2025-06-03",
      symbol: "RY.ca",
      side: "BUY",
      quantity: 900.0,
      close_price: 168.42,
      fill_price: 168.52,
      notional_local: 151668.0,
      commission_local: 4.6,
      currency: "CAD",
      participation: 0.0021,
      total_bps: 6.24,
      asset_class: "equity",
    },
  ],
  rejected: [
    {
      date: "2025-06-04",
      symbol: "SHOP.TO",
      side: "BUY",
      requested_quantity: 120.0,
      reason: "residual_expired",
      target_weight: 0.041,
    },
  ],
  events: [
    {
      date: "2025-06-16",
      event: "dividend",
      symbol: "RY.ca",
      amount_per_share: 1.42,
      quantity: 900.0,
      cash_local: 1278.0,
      currency: "CAD",
    },
  ],
  exposure: [
    {
      date: "2026-03-04",
      nav: 10641850.5,
      cash: 254300.0,
      operating_cash: 254300.0,
      parked_cash: 0.0,
      restricted_cash: 0.0,
      free_cash: 254300.0,
      securities: 10387550.5,
      short_securities: 0.0,
      futures_notional: 0.0,
      futures_margin_deposit: 0.0,
      margin_loan: 0.0,
      short_borrow_payable: 0.0,
      gross_exposure: 10387550.5,
    },
  ],
  cash_by_currency: [
    {
      date: "2026-03-04",
      CAD: 254300.0,
      CAD__operating: 254300.0,
      CAD__parked: 0.0,
      CAD__restricted: 0.0,
      CAD__futures_margin: 0.0,
      CAD__free: 254300.0,
      CAD__total: 254300.0,
    },
  ],
  trial_balance: {
    base_currency: "CAD",
    total_debit: 128450000.0,
    total_credit: 128450000.0,
    balanced: true,
    rows: [
      { account: "asset:cash", account_type: "asset", debit: 124500.0, credit: 0.0 },
      { account: "income:dividend_income", account_type: "income", debit: 0.0, credit: 186420.25 },
      { account: "expense:mer_expense", account_type: "expense", debit: 100000.0, credit: 0.0 },
      { account: "equity:contributed_capital", account_type: "equity", debit: 0.0, credit: 10000000.0 },
    ],
  },
  accounting_identity: {
    contributed_capital: 10000000.0,
    retained_earnings: 641850.5,
    net_assets: 10641850.5,
    accounting_identity_error: 0.0,
  },
  pnl_attribution: {
    base_currency: "CAD",
    components: [
      { key: "dividends", label: "Dividends", kind: "income", amount: 186420.25, pct_avg_nav: 0.0182 },
      { key: "commissions", label: "Commissions", kind: "expense", amount: -1284.5, pct_avg_nav: -0.0001 },
      { key: "mer", label: "Management expense", kind: "expense", amount: -100000.0, pct_avg_nav: -0.0098 },
    ],
    income_subtotal: 186420.25,
    expenses_subtotal: -101284.5,
    net_pnl: 641850.5,
    retained_earnings: 641850.5,
    reconciliation: {
      opening_capital: 10000000.0,
      net_pnl: 641850.5,
      ending_nav: 10641850.5,
      difference: 0.0,
      ledger_identity_error: 0.0,
    },
    assets: [{ account: "asset:cash", amount: 254300.0 }],
    total_assets: 10641850.5,
    liabilities: [{ account: "liability:margin_loan", amount: 0.0 }],
    total_liabilities: 0.0,
    net_assets: 10641850.5,
    equity: {
      contributed_capital: 10000000.0,
      retained_earnings: 641850.5,
      total_equity: 10641850.5,
    },
    balance_sheet_check: 0.0,
    avg_nav: 10250000.0,
  },
  diagnostics: DIAGNOSTICS_EXAMPLE,
  benchmark: BENCHMARK_EXAMPLE,
};

export const OPTIMIZATION_DIAGNOSTICS_EXAMPLE = {
  optimize_mode: "target_te",
  solved_sleeve_weights: { "TSX Momentum": 0.7426, "TSX Core Beta": 1.0 },
  execution_timing: "signal day T close -> T+1 close",
  target_tracking_error: 0.1,
  ex_ante_tracking_error: 0.1,
  ex_ante_tracking_error_avg: 0.0997,
  ex_ante_tracking_error_max: 0.1002,
  te_basis: "benchmark_tracking_error",
  benchmark_symbol: "$SPTSX60TR.ca",
  allocation_rebalance_frequency: "monthly",
  dynamic_allocation: true,
  initial_sleeve_weights: { "TSX Momentum": 0.7, "TSX Core Beta": 0.3 },
  average_sleeve_weights: { "TSX Momentum": 0.7194, "TSX Core Beta": 0.8802 },
  final_sleeve_weights: { "TSX Momentum": 0.7426, "TSX Core Beta": 1.0 },
  rebalance_count: 4,
  estimation_start: "2026-03-05",
  estimation_end: "2026-07-21",
  ex_post_tracking_error: 0.1037,
  ex_post_benchmark_symbol: "$SPTSX60TR.ca",
  weight_history: [
    {
      decision_date: "2026-03-05",
      execution_date: "2026-03-06",
      weights: { "TSX Momentum": 0.7, "TSX Core Beta": 0.3 },
      weight_changes: { "TSX Momentum": 0.0, "TSX Core Beta": 0.0 },
      ex_ante_tracking_error: null,
      target_tracking_error: 0.1,
      te_basis: "portfolio_volatility",
      expected_return_annualized: null,
      expected_volatility_annualized: null,
      estimation_start: null,
      estimation_end: null,
      estimation_observations: 0,
      benchmark_symbol: null,
      reason: "initial_weights",
    },
    {
      decision_date: "2026-04-01",
      execution_date: "2026-04-02",
      weights: { "TSX Momentum": 0.7426, "TSX Core Beta": 1.0 },
      weight_changes: { "TSX Momentum": 0.0426, "TSX Core Beta": 0.7 },
      ex_ante_tracking_error: 0.0994,
      target_tracking_error: 0.1,
      te_basis: "benchmark_tracking_error",
      expected_return_annualized: 0.1184,
      expected_volatility_annualized: 0.1631,
      estimation_start: "2026-03-05",
      estimation_end: "2026-03-31",
      estimation_observations: 19,
      benchmark_symbol: "$SPTSX60TR.ca",
      reason: "solved",
    },
  ],
  sleeve_metrics: {
    "TSX Momentum": {
      final_nav: 10492010.25,
      total_return: 0.0492,
      annualized_return: 0.0912,
      annualized_vol: 0.1812,
      sharpe: 0.5033,
      information_ratio: 0.412,
      active_return_annualized: 0.0321,
      active_risk_annualized: 0.0779,
      weight_latest: 0.7426,
      weight_average: 0.7194,
      weight_min: 0.7,
      weight_max: 0.7426,
      information_coefficient: 0.031,
      breadth: 21.0,
      effective_breadth: 6.4,
      implied_information_ratio: 0.486,
    },
    "TSX Core Beta": {
      final_nav: 10312040.75,
      total_return: 0.0312,
      annualized_return: 0.0578,
      annualized_vol: 0.1122,
      sharpe: 0.5151,
      information_ratio: 0.102,
      active_return_annualized: 0.0081,
      active_risk_annualized: 0.0794,
      weight_latest: 1.0,
      weight_average: 0.8802,
      weight_min: 0.3,
      weight_max: 1.0,
      information_coefficient: null,
      breadth: 1.0,
      effective_breadth: 1.0,
      implied_information_ratio: null,
    },
  },
};

export const SETTINGS_EXAMPLE = {
  rebalance_frequency: "daily",
  base_currency: "CAD",
  min_cash_pct: 0.02,
  max_gross_leverage: 1.0,
  max_participation_rate: 0.03,
  adv_window: 30,
  auction_spread_bps: 2.0,
  impact_bps: 5.0,
  commission_per_share: 0.005,
  min_commission: 1.0,
  futures_commission_per_contract: 2.5,
  min_price: 1.0,
  min_adv_dollars: 1000000.0,
  carry_residual: true,
  max_residual_calendar_days: 5,
  cash_parking_spread: 0.0,
  fx_spread_bps: 5.0,
  allow_margin: true,
  auto_repay_margin: true,
  default_policy_rate: 0.0,
  policy_rate_symbols: {},
  fx_symbols: {},
  delisting_grace_sessions: 5,
  delisting_haircut_bps: 1000.0,
  short_collateral_ratio: 1.02,
  cash_sweep_enabled: true,
  futures_contract_offset: 0,
  futures_roll_days_before_expiry: 5,
  norgate_max_workers: 12,
  risk_free_rate: 0.0,
  aum: 10000000.0,
  commission_bps: 1.0,
  slippage_bps: 5.0,
  mer_annual: 0.01,
  financing_spread: 0.01,
  collateral_haircut: 1.02,
  short_borrow_bps: 30.0,
  margin_mode: "institutional",
  allow_revolver: true,
  tax_enabled: false,
  agent_base_url: "",
  agent_model: "",
};
