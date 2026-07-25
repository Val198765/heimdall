"""Core backtest loop.

Timing model: a strategy computes target weights using data up to and including the close of
day N (`snapshot.as_of == N`). Execution happens at the close/MOC auction of day N+1 — the
position resulting from a day-N signal is therefore only "live" starting day N+1's close, and
its first realized return is the move from day N+1's close to day N+2's close. This two-day
gap (decide on N, trade on N+1, earn return starting N+1->N+2) is a property of EOD-only data,
enforced here so no strategy can accidentally trade on the same bar it just saw.

Cost model: when a `CostModel` is supplied, the engine walks NAV forward day by day, charging
turnover-based trading costs (commission + slippage), financing interest on any gross exposure
beyond 1.0x NAV (collateralized at `collateral_haircut`, drawn from a modeled revolver), and a
daily-accrued management fee (MER). `cost_model=None` (the default) reproduces the exact
pre-cost-model behavior — see `app/analytics/costs.py` for the model itself and the research
behind its defaults.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import pandas as pd

from app.analytics.costs import CostModel
from app.data.feed import DataFeed
from app.engine.strategy import MarketSnapshot, Strategy


@dataclass
class Fill:
    trade_date: date
    symbol: str
    weight: float
    price: float


@dataclass
class BacktestResult:
    weights_history: pd.DataFrame  # index: signal date, columns: symbols
    portfolio_returns: pd.Series  # gross daily returns of the strategy (alpha layer)
    benchmark_returns: pd.Series  # daily returns of the beta layer
    fills: list[Fill] = field(default_factory=list)
    # Populated only when a CostModel is supplied; otherwise empty/NaN placeholders.
    net_returns: pd.Series = field(default_factory=pd.Series)
    nav: pd.Series = field(default_factory=pd.Series)
    leverage_ratio: pd.Series = field(default_factory=pd.Series)
    revolver_draw: pd.Series = field(default_factory=pd.Series)
    turnover: pd.Series = field(default_factory=pd.Series)
    cost_totals: dict | None = None


class BacktestEngine:
    def __init__(self, feed: DataFeed) -> None:
        self.feed = feed

    def run(
        self,
        strategy: Strategy,
        universe: list[str] | None = None,
        benchmark_symbol: str = "",
        start: date | None = None,
        end: date | None = None,
        *,
        universe_index: str | None = None,
        cost_model: CostModel | None = None,
    ) -> BacktestResult:
        """Runs `strategy` over [start, end] with daily rebalancing.

        Provide exactly one of `universe` (a fixed symbol list) or `universe_index` (a Norgate
        watchlist/index name — the engine loads the full historical roster once, then restricts
        each day's snapshot to that day's actual point-in-time constituents, so the strategy
        never sees a survivorship-biased "today's constituents" list).

        For each trading day N (except the last two, which have no N+2 to realize a return on):
          1. Build a MarketSnapshot from data up to and including close of N.
          2. Ask the strategy for target weights.
          3. Those weights are treated as executed at the close of N+1, so they earn the
             return from N+1's close to N+2's close.
        """
        if (universe is None) == (universe_index is None):
            raise ValueError("Provide exactly one of `universe` or `universe_index`.")

        if universe_index is not None:
            roster = self.feed.get_universe_symbols(universe_index)
        else:
            roster = universe
        bars_by_symbol = {s: self.feed.get_eod_bars(s, start, end) for s in roster}
        benchmark_bars = self.feed.get_eod_bars(benchmark_symbol, start, end)

        trading_days = sorted(benchmark_bars.index)
        if len(trading_days) < 3:
            raise ValueError("Not enough trading days in range to run a backtest.")

        weights_rows: dict[pd.Timestamp, dict[str, float]] = {}
        gross_returns: dict[pd.Timestamp, float] = {}
        turnover_by_day: dict[pd.Timestamp, float] = {}
        leverage_by_day: dict[pd.Timestamp, float] = {}

        prev_weights: dict[str, float] = {}
        for i, signal_day in enumerate(trading_days[:-2]):
            execute_day = trading_days[i + 1]
            realize_day = trading_days[i + 2]

            if universe_index is not None:
                active_symbols = self.feed.get_index_constituents(universe_index, signal_day.date())
                snapshot_bars = {
                    s: bars_by_symbol[s].loc[:signal_day]
                    for s in active_symbols
                    if s in bars_by_symbol
                }
            else:
                snapshot_bars = {s: df.loc[:signal_day] for s, df in bars_by_symbol.items()}

            snapshot = MarketSnapshot(as_of=signal_day.date(), bars=snapshot_bars)
            weights = strategy.on_rebalance(snapshot)
            weights_rows[signal_day] = weights

            all_symbols = set(weights) | set(prev_weights)
            turnover_by_day[realize_day] = sum(
                abs(weights.get(s, 0.0) - prev_weights.get(s, 0.0)) for s in all_symbols
            )
            leverage_by_day[realize_day] = sum(abs(w) for w in weights.values())
            prev_weights = weights

            day_return = 0.0
            for symbol, weight in weights.items():
                prices = bars_by_symbol.get(symbol)
                if prices is None or execute_day not in prices.index or realize_day not in prices.index:
                    continue
                symbol_return = prices.loc[realize_day, "close"] / prices.loc[execute_day, "close"] - 1
                day_return += weight * symbol_return

            gross_returns[realize_day] = day_return

        gross_series = pd.Series(gross_returns).sort_index()
        turnover_series = pd.Series(turnover_by_day).sort_index()
        leverage_series = pd.Series(leverage_by_day).sort_index()
        benchmark_returns = benchmark_bars["close"].pct_change().reindex(gross_series.index).sort_index()

        if cost_model is None:
            return BacktestResult(
                weights_history=pd.DataFrame(weights_rows).T,
                portfolio_returns=gross_series,
                benchmark_returns=benchmark_returns,
                turnover=turnover_series,
                leverage_ratio=leverage_series,
            )

        net_returns, nav, revolver_draw, cost_totals = apply_cost_model(
            gross_series, turnover_series, leverage_series, cost_model
        )

        return BacktestResult(
            weights_history=pd.DataFrame(weights_rows).T,
            portfolio_returns=gross_series,
            benchmark_returns=benchmark_returns,
            net_returns=net_returns,
            nav=nav,
            leverage_ratio=leverage_series,
            revolver_draw=revolver_draw,
            turnover=turnover_series,
            cost_totals=cost_totals,
        )


def apply_cost_model(
    gross_returns: pd.Series,
    turnover: pd.Series,
    leverage: pd.Series,
    cm: CostModel,
) -> tuple[pd.Series, pd.Series, pd.Series, dict]:
    """Walks NAV forward day by day, charging trading costs, financing interest on any
    leverage beyond 1.0x (collateralized at `collateral_haircut`), and a daily MER accrual.

    Public (not engine-private) because the portfolio-blend and optimizer endpoints apply
    this same NAV walk to a *blended* multi-sleeve return/turnover/leverage series, not just
    a single BacktestEngine.run() result — see app/engine/sleeves.py."""

    dates = gross_returns.index
    net_returns = pd.Series(index=dates, dtype=float)
    nav = pd.Series(index=dates, dtype=float)
    revolver_draw = pd.Series(index=dates, dtype=float)
    commission = pd.Series(index=dates, dtype=float)
    slippage = pd.Series(index=dates, dtype=float)
    financing = pd.Series(index=dates, dtype=float)
    mer = pd.Series(index=dates, dtype=float)

    prev_nav = cm.aum
    for d in dates:
        turnover_t = turnover.loc[d]
        leverage_t = leverage.loc[d]
        excess_t = max(0.0, leverage_t - 1.0)

        commission_d = turnover_t * prev_nav * (cm.commission_bps / 10_000)
        slippage_d = turnover_t * prev_nav * (cm.slippage_bps / 10_000)
        draw_d = excess_t * prev_nav * cm.collateral_haircut
        financing_d = draw_d * cm.financing_annual_rate / 252
        mer_d = prev_nav * cm.mer_annual / 252

        total_cost = commission_d + slippage_d + financing_d + mer_d
        net_r = gross_returns.loc[d] - total_cost / prev_nav
        new_nav = prev_nav * (1 + net_r)

        net_returns.loc[d] = net_r
        nav.loc[d] = new_nav
        revolver_draw.loc[d] = draw_d
        commission.loc[d] = commission_d
        slippage.loc[d] = slippage_d
        financing.loc[d] = financing_d
        mer.loc[d] = mer_d

        prev_nav = new_nav

    n_years = max(len(dates) / 252, 1e-9)
    avg_nav = nav.mean() if len(nav) else cm.aum

    total_commission = float(commission.sum())
    total_slippage = float(slippage.sum())
    total_financing = float(financing.sum())
    total_mer = float(mer.sum())

    trading_expense_ratio = (total_commission + total_slippage) / avg_nav / n_years
    financing_expense_ratio = total_financing / avg_nav / n_years
    mer_realized_annualized = total_mer / avg_nav / n_years

    cost_totals = {
        "total_commission": total_commission,
        "total_slippage": total_slippage,
        "total_financing": total_financing,
        "total_mer": total_mer,
        "trading_expense_ratio_annualized": trading_expense_ratio,
        "financing_expense_ratio_annualized": financing_expense_ratio,
        "mer_realized_annualized": mer_realized_annualized,
        "total_expense_ratio_annualized": (
            trading_expense_ratio + financing_expense_ratio + mer_realized_annualized
        ),
    }

    return net_returns, nav, revolver_draw, cost_totals
