import { apiGet, apiPost } from "@/lib/api";

export type AccountingFill = {
  date: string;
  symbol: string;
  side: string;
  quantity: number;
  close_price: number;
  fill_price: number;
  notional_local: number;
  commission_local: number;
  currency: string;
  participation: number;
  total_bps: number;
  asset_class: string;
};

export type AccountingReject = {
  date: string | null;
  symbol: string;
  side: string;
  requested_quantity: number;
  reason: string;
  target_weight: number;
};

export type WeightHistoryPoint = {
  decision_date: string;
  execution_date: string | null;
  weights: Record<string, number>;
  weight_changes?: Record<string, number>;
  ex_ante_tracking_error: number | null;
  target_tracking_error?: number | null;
  te_basis?: string | null;
  expected_return_annualized: number | null;
  expected_volatility_annualized: number | null;
  estimation_start: string | null;
  estimation_end: string | null;
  estimation_observations: number;
  benchmark_symbol?: string | null;
  reason?: string;
};

export type SleeveMetric = {
  final_nav: number;
  total_return: number;
  annualized_return: number;
  annualized_vol: number;
  sharpe?: number | null;
  information_ratio?: number | null;
  active_return_annualized?: number | null;
  active_risk_annualized?: number | null;
  weight_latest?: number;
  weight_average?: number;
  weight_min?: number;
  weight_max?: number;
  information_coefficient?: number | null;
  breadth?: number | null;
  effective_breadth?: number | null;
  implied_information_ratio?: number | null;
};

export type PortfolioMeta = {
  sleeves?: { name: string; weight: number; rebalance_days: number; trading_days: number; empty_weight_days: number }[];
  optimize_mode?: string;
  solved_sleeve_weights?: Record<string, number>;
  initial_sleeve_weights?: Record<string, number>;
  final_sleeve_weights?: Record<string, number>;
  average_sleeve_weights?: Record<string, number>;
  sleeve_metrics?: Record<string, SleeveMetric>;
  target_tracking_error?: number | null;
  ex_ante_tracking_error?: number | null;
  ex_ante_tracking_error_avg?: number | null;
  ex_ante_tracking_error_max?: number | null;
  ex_post_tracking_error?: number | null;
  te_basis?: string;
  benchmark_symbol?: string | null;
  ex_post_benchmark_symbol?: string | null;
  estimation_start?: string;
  estimation_end?: string;
  allocation_rebalance_frequency?: string;
  dynamic_allocation?: boolean;
  rebalance_count?: number;
  weight_history?: WeightHistoryPoint[];
  execution_timing?: string;
};

export type PnlAttributionComponent = {
  key: string;
  label: string;
  kind: "income" | "expense";
  amount: number;
  pct_avg_nav: number | null;
};
export type PnlAttributionLine = {
  key: string;
  label: string;
  amount: number;
};
export type PnlAttributionLiability = PnlAttributionLine;
export type PnlAttributionAsset = PnlAttributionLine;
export type PnlAttribution = {
  base_currency?: string;
  components: PnlAttributionComponent[];
  income_subtotal: number;
  expenses_subtotal: number;
  net_pnl: number;
  retained_earnings?: number;
  reconciliation: {
    opening_capital: number;
    net_pnl: number;
    ending_nav: number;
    difference: number;
    ledger_identity_error?: number;
  };
  assets: PnlAttributionAsset[];
  total_assets: number;
  liabilities: PnlAttributionLiability[];
  total_liabilities: number;
  net_assets: number;
  equity: {
    contributed_capital: number;
    retained_earnings: number;
    total_equity: number;
  };
  balance_sheet_check: number;
  avg_nav?: number | null;
};

export type AccountingResult = {
  ok: boolean;
  error: string | null;
  run_id?: string | null;
  nav: { date: string; nav: number }[];
  returns: { date: string; return: number }[];
  cost_totals: Record<string, number>;
  pnl_attribution?: PnlAttribution;
  summary: {
    initial_capital?: number;
    final_nav?: number;
    total_return?: number;
    annualized_return?: number | null;
    annualized_vol?: number | null;
    sharpe?: number | null;
    sortino?: number | null;
    calmar?: number | null;
    omega?: number | null;
    max_drawdown?: number | null;
    max_drawdown_duration_days?: number;
    ulcer_index?: number | null;
    historical_var_95?: number | null;
    historical_cvar_95?: number | null;
    skewness?: number | null;
    kurtosis?: number | null;
    positive_day_rate?: number | null;
    best_day?: number | null;
    worst_day?: number | null;
    trading_days?: number;
    fills?: number;
    rejected?: number;
    rejected_by_reason?: Record<string, number>;
    residuals?: number;
  };
  benchmark?: {
    symbol: string;
    name: string;
    kind: string;
    nav: { date: string; nav: number }[];
    returns: { date: string; return: number }[];
    metrics: Record<string, number | null>;
    comparison: Record<string, number | null>;
  } | null;
  fills: AccountingFill[];
  rejected: AccountingReject[];
  events: Record<string, unknown>[];
  exposure: {
    date: string;
    nav: number;
    cash: number;
    operating_cash?: number;
    parked_cash?: number;
    restricted_cash?: number;
    free_cash?: number;
    securities: number;
    short_securities?: number;
    futures_notional: number;
    futures_margin_deposit: number;
    margin_loan: number;
    short_borrow_payable?: number;
    gross_exposure?: number;
  }[];
  cash_by_currency: Record<string, string | number>[];
  trial_balance: {
    base_currency?: string;
    balanced?: boolean;
    total_debit?: number;
    total_credit?: number;
    rows?: { account: string; account_type: string; debit: number; credit: number }[];
  };
  accounting_identity: Record<string, number>;
  diagnostics: {
    wall_seconds?: number;
    cpu_seconds?: number;
    peak_rss_mb?: number | null;
    stages?: { name: string; calls: number; seconds: number; max_seconds: number }[];
    portfolio?: PortfolioMeta;
    optimization?: PortfolioMeta;
    policy_rate_symbols_used?: Record<string, string>;
    fx_symbols_used?: Record<string, string>;
    [key: string]: unknown;
  };
};

export const EMPTY_ACCOUNTING_RESULT = (error: string): AccountingResult => ({
  ok: false,
  error,
  nav: [],
  returns: [],
  cost_totals: {},
  summary: {},
  fills: [],
  rejected: [],
  events: [],
  exposure: [],
  cash_by_currency: [],
  trial_balance: {},
  accounting_identity: {},
  diagnostics: {},
});


export type JobProgress = { completed: number; total: number; phase: string };

type AccountingJobStatus = {
  status: "running" | "done" | "error";
  completed: number;
  total: number;
  phase: string;
  result: AccountingResult | null;
  error: string | null;
};

/** Start a background accounting job and poll it, surfacing phase + progress bar updates. */
export async function runAccountingJob(
  startPath: string,
  body: unknown,
  onProgress: (p: JobProgress) => void,
): Promise<AccountingResult> {
  try {
    const { job_id } = await apiPost<{ job_id: string }>(startPath, body);
    for (;;) {
      const status = await apiGet<AccountingJobStatus>(`/accounting/jobs/${job_id}`);
      onProgress({ completed: status.completed, total: status.total, phase: status.phase });
      if (status.status === "running") {
        await new Promise((resolve) => setTimeout(resolve, 300));
        continue;
      }
      if (status.status === "done" && status.result) return status.result;
      return EMPTY_ACCOUNTING_RESULT(status.error ?? "Accounting job failed.");
    }
  } catch (e) {
    return EMPTY_ACCOUNTING_RESULT(String(e));
  }
}


export type HoldingPosition = {
  symbol: string;
  asset_class: string;
  side: string;
  quantity: number;
  currency: string;
  price_local: number;
  fx_rate: number;
  market_value_local: number;
  market_value_base: number;
  weight: number;
  carrying_base: number;
};
export type CashRow = {
  currency: string;
  operating_cash: number;
  parked_cash: number;
  restricted_cash: number;
  free_cash: number;
  total_cash: number;
  unrestricted_operating_cash: number;
  futures_margin_cash?: number;
  fx_rate: number;
  total_base: number;
  total_cash_base: number;
};
export type CashSubaccount = {
  kind: "short_collateral" | "futures_margin";
  symbol: string;
  account: string;
  currency: string;
  balance_local: number;
  balance_base: number;
};
export type HoldingsResponse = {
  dates: string[];
  date: string | null;
  positions: HoldingPosition[];
  cash: CashRow[];
  cash_subaccounts?: CashSubaccount[];
  margin: Record<string, number>;
};
export type LedgerPosting = {
  account: string;
  amount: number;
  currency: string;
  base_amount: number;
  fx_rate: number;
};
export type LedgerEntry = {
  entry_id: number;
  date: string;
  description: string;
  reference: string | null;
  metadata: Record<string, unknown>;
  postings: LedgerPosting[];
};
export type LedgerResponse = {
  entries: LedgerEntry[];
  total: number;
  page: number;
  page_size: number;
  accounts?: string[];
};
