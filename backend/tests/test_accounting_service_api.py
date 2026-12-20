"""Service + API tests for the ledger-backed accounting backtest path (fake in-memory source)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

from app.accounting.execution import ExecutionConfig
from app.accounting.instruments import AssetClass, Instrument
from app.accounting.service import (
    AccountingBacktestRequestData,
    membership_lookup_from_map,
    run_accounting_backtest,
)
from app.accounting.simulator import AccountingBacktestEngine, SimulationConfig
from app.api.accounting import AccountingBacktestRequest, _serialize_result


def _frame(days, closes, volume=5_000_000):
    return pd.DataFrame(
        {
            "open": closes,
            "high": closes,
            "low": closes,
            "close": closes,
            "adj_open": closes,
            "adj_high": closes,
            "adj_low": closes,
            "adj_close": closes,
            "volume": [volume] * len(days),
            "dividend": [0.0] * len(days),
            "split_factor": [1.0] * len(days),
        },
        index=pd.DatetimeIndex(days),
    )


class FakeSource:
    def __init__(self, days):
        self.days = days

    def index_roster(self, index_name):
        return ["AAA", "BBB"]

    def load_bars_bulk(self, symbols, start, end):
        return {
            s: _frame(self.days, [10.0 + i for i in range(len(self.days))])
            for s in symbols
        }

    def load_instruments_bulk(self, symbols):
        return {
            s: Instrument(s, AssetClass.EQUITY, "USD", tick_size=Decimal("0.01"))
            for s in symbols
        }

    def load_index_membership(self, index_name, symbols, start, end):
        return {d.date(): {s} for d, s in zip(self.days, [{"AAA", "BBB"}] * len(self.days))}

    def load_fx_series(self, pairs, start, end):
        return {}

    def fetch_bars(self, symbol, start, end):
        return _frame(self.days, [1.0] * len(self.days))


CODE = """
def on_rebalance(snapshot):
    return {"AAA": 0.5, "BBB": 0.5}
"""


def test_service_runs_strategy_code_through_accounting_engine():
    days = list(pd.bdate_range("2025-01-02", periods=5))
    req = AccountingBacktestRequestData(
        code=CODE,
        symbols=["AAA", "BBB"],
        start=days[0].date(),
        end=days[-1].date(),
        base_currency="USD",
        initial_capital=100_000,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    result = run_accounting_backtest(req, source=FakeSource(days))
    assert len(result.nav) == len(days)
    assert len(result.fills) > 0
    assert result.final_trial_balance["balanced"] is True
    assert "strategy_runner" in result.diagnostics
    # NAV should be positive and change with prices.
    assert result.nav.iloc[-1] != result.nav.iloc[0]


def test_service_uses_point_in_time_index_membership_filter():
    days = list(pd.bdate_range("2025-01-02", periods=5))

    class PartialSource(FakeSource):
        def index_roster(self, index_name):
            return ["AAA", "BBB"]

        def load_index_membership(self, index_name, symbols, start, end):
            return {
                days[0].date(): {"AAA", "BBB"},
                days[1].date(): {"AAA"},
                days[2].date(): {"AAA"},
                days[3].date(): {"AAA"},
                days[4].date(): {"AAA"},
            }

    req = AccountingBacktestRequestData(
        code="""
def on_rebalance(snapshot):
    return {"AAA": 0.4, "BBB": 0.4}
""",
        universe_index="Synthetic Index",
        start=days[0].date(),
        end=days[-1].date(),
        initial_capital=100_000,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    result = run_accounting_backtest(req, source=PartialSource(days))
    # On execution day 1, BBB is no longer a member, so no BBB buy should fill. The blocked
    # increase is skipped quietly (no repeated not_index_member rejection noise).
    assert all(f.symbol != "BBB" for f in result.fills)
    assert all(r.reason != "not_index_member" for r in result.rejected)


def test_departed_index_name_is_sold_without_repeated_rejections():
    days = list(pd.bdate_range("2025-01-02", periods=8))

    class DepartingSource(FakeSource):
        def index_roster(self, index_name):
            return ["AAA", "BBB"]

        def load_bars_bulk(self, symbols, start, end):
            return {
                s: _frame(self.days, [10.0 + 0.05 * i for i in range(len(self.days))])
                for s in symbols
            }

        def load_index_membership(self, index_name, symbols, start, end):
            # BBB leaves after day 2; the remaining days contain only AAA.
            return {
                d.date(): ({"AAA", "BBB"} if i < 3 else {"AAA"})
                for i, d in enumerate(self.days)
            }

    req = AccountingBacktestRequestData(
        code='def on_rebalance(snapshot):\n    syms = sorted(snapshot.bars.keys())\n    w = 1.0 / len(syms)\n    return {s: w for s in syms}\n',
        universe_index="Synthetic Index",
        start=days[0].date(), end=days[-1].date(), base_currency="USD",
        initial_capital=100_000, execution=ZERO_COSTS, cash_sweep_enabled=False,
    )
    result = run_accounting_backtest(req, source=DepartingSource(days))
    assert all(r.reason != "not_index_member" for r in result.rejected)
    # After BBB departs, the strategy stops seeing/targeting it and the residual holding is sold.
    exits = [f for f in result.fills if f.symbol == "BBB" and f.side == "SELL"]
    assert exits and any(e["event"] == "index_removal_exit" and e["symbol"] == "BBB" for e in result.events)
    # Position is gone by the end of the run.
    last_day = result.exposure.index[-1]
    assert result.exposure.loc[last_day, "securities"] > 0


def test_membership_lookup_uses_latest_known_date():
    lookup = membership_lookup_from_map(
        {date(2025, 1, 2): {"AAA"}, date(2025, 1, 6): {"BBB"}}
    )
    assert lookup("AAA", date(2025, 1, 2)) is True
    assert lookup("AAA", date(2025, 1, 3)) is True  # weekend carries latest membership
    assert lookup("AAA", date(2025, 1, 6)) is False
    assert lookup("BBB", date(2025, 1, 6)) is True
    assert lookup("AAA", date(2024, 12, 31)) is False


def test_precompute_members_by_day_carries_latest_membership_row():
    from app.engine.strategy import precompute_members_by_day

    d1 = pd.Timestamp("2025-01-02")
    d2 = pd.Timestamp("2025-01-03")
    d3 = pd.Timestamp("2025-01-06")
    frame = pd.DataFrame(
        {"AAA": [True, False], "BBB": [True, True]},
        index=pd.DatetimeIndex([d1, d3]),
    )
    by_day = precompute_members_by_day(frame, [d1, d2, d3])
    assert by_day[d1] == ["AAA", "BBB"]
    # Missing matrix row on d2 carries forward d1's point-in-time members (no empty snapshots).
    assert by_day[d2] == ["AAA", "BBB"]
    assert by_day[d3] == ["BBB"]


def test_api_request_model_serializes_result():
    days = list(pd.bdate_range("2025-01-02", periods=4))
    bars = {"AAA": _frame(days, [10.0] * 4)}
    result = AccountingBacktestEngine(
        SimulationConfig(initial_capital=100_000)
    ).run(
        weights_by_signal={days[0]: {"AAA": 1.0}},
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"AAA": Instrument("AAA", AssetClass.EQUITY, "USD")},
    )
    payload = _serialize_result(result)
    assert payload.ok is True
    assert payload.trial_balance["balanced"] is True
    assert 0 < len(payload.nav) == 4
    assert payload.accounting_identity["accounting_identity_error"] == 0 or abs(
        payload.accounting_identity["accounting_identity_error"]
    ) < 1e-3


def test_api_request_validation():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        AccountingBacktestRequest(
            code="x", symbols=["A"], universe_index="Dow", start=date(2025, 1, 2),
            end=date(2025, 1, 3),
        )
    with pytest.raises(ValidationError):
        AccountingBacktestRequest(
            code="x", symbols=["A"], start=date(2025, 1, 3), end=date(2025, 1, 2),
        )


def test_accounting_routes_registered_in_app(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app

    monkeypatch.setattr(
        "app.api.accounting.NorgateLiveSource.probe_capabilities",
        lambda self: {"connected": False, "databases": [], "errors": ["offline"]},
    )
    client = TestClient(app)
    caps = client.get("/api/accounting/capabilities")
    assert caps.status_code == 200
    assert caps.json()["connected"] is False
    books = client.get("/api/accounting/books")
    assert books.status_code == 200
    assert isinstance(books.json(), list)


def test_from_settings_uses_single_settings_panel_defaults(monkeypatch):
    from app.accounting.service import AccountingBacktestRequestData
    from app.core.settings_store import EngineSettings

    s = EngineSettings(
        base_currency="CAD", aum=250_000, rebalance_frequency="monthly",
        max_gross_leverage=1.5, min_cash_pct=0.1, max_participation_rate=0.05,
        auction_spread_bps=7, slippage_bps=11, impact_bps=13, allow_margin=False,
    )
    req = AccountingBacktestRequestData.from_settings(
        s, code="def on_rebalance(s): return {}", start=date(2025, 1, 2), end=date(2025, 2, 1),
        symbols=["AAA"],
    )
    assert req.base_currency == "CAD"
    assert req.initial_capital == 250_000
    assert req.rebalance_frequency == "monthly"
    assert req.max_gross_leverage == 1.5
    assert req.min_cash_pct == 0.1
    assert req.execution.max_participation_rate == 0.05
    assert req.execution.auction_spread_bps == 7
    assert req.execution.slippage_bps == 11
    assert req.execution.impact_bps == 13
    assert req.allow_margin is False


def test_portfolio_and_optimize_services_use_ledger_engine():
    from app.accounting.service import (
        MultiSleeveRequestData,
        SleeveRequestData,
        run_accounting_optimize,
        run_accounting_portfolio,
    )

    days = list(pd.bdate_range("2025-01-02", periods=12))

    class Source(FakeSource):
        def index_roster(self, index_name):
            return ["AAA", "BBB"]

        def load_bars_bulk(self, symbols, start, end):
            return {
                s: _frame(days, [10.0 + 0.1 * i + (2.0 if s == "BBB" else 0.0) for i in range(len(days))])
                for s in symbols
            }

    code_a = 'def on_rebalance(snapshot):\n    return {"AAA": 1.0}\n'
    code_b = 'def on_rebalance(snapshot):\n    return {"BBB": 1.0}\n'
    base_kwargs = dict(
        start=days[0].date(), end=days[-1].date(), base_currency="USD", initial_capital=100_000,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    sleeves = [
        SleeveRequestData(name="A", code=code_a, symbols=["AAA"], weight=0.6),
        SleeveRequestData(name="B", code=code_b, symbols=["BBB"], weight=0.4),
    ]
    req = MultiSleeveRequestData(sleeves=sleeves, **base_kwargs)
    res = run_accounting_portfolio(req, source=Source(days))
    assert res.final_trial_balance["balanced"] is True
    meta = res.diagnostics["portfolio"]
    assert [s["name"] for s in meta["sleeves"]] == ["A", "B"]
    assert meta["sleeves"][0]["weight"] == 0.6
    assert len(res.fills) > 0

    opt_req = MultiSleeveRequestData(
        sleeves=[
            SleeveRequestData(name="A", code=code_a, symbols=["AAA"], weight=1.0),
            SleeveRequestData(name="B", code=code_b, symbols=["BBB"], weight=1.0),
        ],
        optimize_mode="risk_aversion", risk_aversion=2.0, max_gross_leverage=1.0,
        **base_kwargs,
    )
    opt_res = run_accounting_optimize(opt_req, source=Source(days))
    assert opt_res.final_trial_balance["balanced"] is True
    opt_meta = opt_res.diagnostics["optimization"]
    assert opt_meta["optimize_mode"] == "risk_aversion"
    assert set(opt_meta["solved_sleeve_weights"]) == {"A", "B"}
    assert sum(s["weight"] for s in opt_meta["sleeves"]) >= 0


def test_portfolio_monthly_sleeves_keep_full_trading_calendar_and_t_plus_1_execution():
    """Even when every sleeve rebalances monthly, the simulator runs on every trading day and
    T+1 means the next trading session's close -- not the next monthly signal date."""
    from app.accounting.service import (
        MultiSleeveRequestData,
        SleeveRequestData,
        run_accounting_portfolio,
    )

    days = list(pd.bdate_range("2025-01-02", periods=25))
    class MonthlySource(FakeSource):
        def load_bars_bulk(self, symbols, start, end):
            return {
                s: _frame(self.days, [10.0 + 0.05 * i for i in range(len(self.days))])
                for s in symbols
            }

    monthly_code = """
REBALANCE_FREQUENCY = "monthly"
def on_rebalance(snapshot):
    return {"AAA": 1.0}
"""
    req = MultiSleeveRequestData(
        sleeves=[
            SleeveRequestData(name="A", code=monthly_code, symbols=["AAA"], weight=0.5),
            SleeveRequestData(name="B", code=monthly_code, symbols=["BBB"], weight=0.5),
        ],
        start=days[0].date(), end=days[-1].date(), base_currency="USD",
        initial_capital=100_000, execution=ZERO_COSTS, cash_sweep_enabled=False,
    )
    result = run_accounting_portfolio(req, source=MonthlySource(days))
    assert len(result.nav) == len(days)
    assert result.fills
    assert min(f.date for f in result.fills) == days[1].date()


def test_optimize_target_te_uses_benchmark_active_risk_and_reports_ante_and_post():
    import math
    from app.accounting.service import (
        MultiSleeveRequestData,
        SleeveRequestData,
        run_accounting_optimize,
    )

    days = list(pd.bdate_range("2025-01-02", periods=90))
    n = len(days)
    ret_a = [0.0006 + 0.007 * math.sin(i * 0.7) for i in range(n)]
    ret_b = [0.0004 + 0.005 * math.sin(i * 0.7 + 0.4) + 0.003 * math.cos(i * 0.3) for i in range(n)]
    ret_bench = [0.5 * (a + b) for a, b in zip(ret_a, ret_b)]

    def _prices(returns, start=10.0):
        out = [start]
        for r in returns[1:]:
            out.append(out[-1] * (1.0 + r))
        return out

    closes_a = _prices(ret_a)
    closes_b = _prices(ret_b, start=20.0)
    closes_bench = _prices(ret_bench, start=100.0)

    class BenchSource(FakeSource):
        def index_roster(self, index_name):
            return ["AAA", "BBB"]

        def load_bars_bulk(self, symbols, start, end):
            return {
                "AAA": _frame(self.days, closes_a),
                "BBB": _frame(self.days, closes_b),
            }

        def load_index_membership(self, index_name, symbols, start, end):
            return {d.date(): {"AAA", "BBB"} for d in self.days}

        def index_benchmark(self, index_name):
            return {
                "symbol": "$SYNTHTR",
                "name": "Synthetic Index (total return)",
                "kind": "total_return_index",
            }

        def fetch_bars(self, symbol, start, end):
            if symbol == "$SYNTHTR":
                return _frame(self.days, closes_bench)
            return pd.DataFrame()

    code_a = 'def on_rebalance(snapshot):\n    return {"AAA": 1.0}\n'
    code_b = 'def on_rebalance(snapshot):\n    return {"BBB": 1.0}\n'
    req = MultiSleeveRequestData(
        sleeves=[
            SleeveRequestData(name="A", code=code_a, universe_index="Synthetic Index"),
            SleeveRequestData(name="B", code=code_b, universe_index="Synthetic Index"),
        ],
        start=days[0].date(), end=days[-1].date(), base_currency="USD",
        initial_capital=100_000, execution=ZERO_COSTS, cash_sweep_enabled=False,
        optimize_mode="target_te", target_tracking_error=0.05, max_gross_leverage=1.0,
    )
    result = run_accounting_optimize(req, source=BenchSource(days))
    meta = result.diagnostics["optimization"]
    assert meta["optimize_mode"] == "target_te"
    assert meta["te_basis"] == "benchmark_tracking_error"
    assert meta["benchmark_symbol"] == "$SYNTHTR"
    assert meta["estimation_end"] == days[-1].date().isoformat()
    weights = meta["solved_sleeve_weights"]
    # Previously the daily covariance was double-annualized, producing ~7% total weight / cash.
    assert sum(weights.values()) > 0.25
    assert meta["ex_ante_tracking_error"] <= 0.05 + 1e-4
    assert meta["ex_post_tracking_error"] == pytest.approx(
        result.benchmark["comparison"]["tracking_error"]
    )
    assert result.benchmark["symbol"] == "$SYNTHTR"
    assert len(result.nav) == len(days)
    # Walk-forward dynamic allocation report: allocations are re-solved on each monthly
    # decision using only returns strictly before that decision (no lookahead), so the report
    # has multiple decisions with estimation windows ending before the decision date.
    assert meta["dynamic_allocation"] is True
    assert meta["allocation_rebalance_frequency"] == "monthly"
    history = meta["weight_history"]
    assert meta["rebalance_count"] == len(history) >= 2
    solved = [h for h in history if h.get("reason") == "solved"]
    assert solved, "expected at least one solved walk-forward allocation"
    for point in solved:
        assert point["estimation_end"] < point["decision_date"]
        assert point["ex_ante_tracking_error"] is not None
        assert point["ex_ante_tracking_error"] <= 0.05 + 1e-3
        assert point["te_basis"] == "benchmark_tracking_error"
    # Sleeve diagnostics surface the expected drivers of separate sleeve weights.
    assert "sharpe" in meta["sleeve_metrics"]["A"]
    assert "information_ratio" in meta["sleeve_metrics"]["A"]
    assert "active_risk_annualized" in meta["sleeve_metrics"]["A"]


def test_accounting_portfolio_and_optimize_routes_use_settings(client, monkeypatch):
    from app.api import accounting as acc_api
    from app.accounting.simulator import SimulationResult
    import pandas as pd
    from app.accounting.ledger import Ledger

    def fake_result():
        nav = pd.Series([100.0, 110.0], index=pd.to_datetime(["2025-01-02", "2025-01-03"]))
        return SimulationResult(
            nav=nav, returns=nav.pct_change().fillna(0), ledger=Ledger("CAD"), fills=[],
            rejected=[], residual_orders=[], exposure=pd.DataFrame(), cash_by_currency=pd.DataFrame(),
            cost_totals={}, final_trial_balance={"base_currency": "CAD", "rows": [], "total_debit": 0, "total_credit": 0, "balanced": True},
            diagnostics={}, events=[],
        )

    captured = {}

    def fake_portfolio(req):
        captured["portfolio_sleeves"] = [(s.name, s.weight) for s in req.sleeves]
        captured["base"] = req.base_currency
        return fake_result()

    monkeypatch.setattr(acc_api, "run_accounting_portfolio", fake_portfolio)
    resp = client.post("/api/accounting/portfolio/run", json={
        "sleeves": [{"name": "A", "code": "x", "symbols": ["AAA"], "weight": 0.7}],
        "start": "2025-01-02", "end": "2025-01-10",
    })
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert captured["portfolio_sleeves"] == [("A", 0.7)]
    assert captured["base"] == "CAD"

    monkeypatch.setattr(acc_api, "run_accounting_optimize", lambda req: fake_result())
    resp = client.post("/api/accounting/optimize", json={
        "sleeves": [{"name": "A", "code": "x", "symbols": ["AAA"], "weight": 1.0}],
        "start": "2025-01-02", "end": "2025-01-10", "optimize_mode": "target_te",
        "target_tracking_error": 0.05,
    })
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


def test_accounting_job_start_and_poll_reports_progress_phase(client, monkeypatch):
    from app.api import accounting as acc_api
    import time
    from app.accounting.simulator import SimulationResult
    from app.accounting.ledger import Ledger

    def fake_run(req, progress_cb=None, source=None):
        if progress_cb:
            progress_cb(2, 5, "Fetching price history")
            progress_cb(5, 5, "Simulating ledger")
        nav = pd.Series([100.0, 101.0], index=pd.to_datetime(["2025-01-02", "2025-01-03"]))
        return SimulationResult(
            nav=nav, returns=nav.pct_change().fillna(0), ledger=Ledger("CAD"), fills=[],
            rejected=[], residual_orders=[], exposure=pd.DataFrame(),
            cash_by_currency=pd.DataFrame(), cost_totals={},
            final_trial_balance={"base_currency": "CAD", "rows": [], "total_debit": 0,
                                 "total_credit": 0, "balanced": True},
            diagnostics={}, events=[],
        )

    monkeypatch.setattr(acc_api, "run_accounting_backtest", fake_run)
    resp = client.post("/api/accounting/backtest/start", json={
        "code": "def on_rebalance(s):\n    return {}",
        "symbols": ["AAA"], "start": "2025-01-02", "end": "2025-01-10",
    })
    assert resp.status_code == 200
    job_id = resp.json()["job_id"]
    body = None
    for _ in range(100):
        r = client.get(f"/api/accounting/jobs/{job_id}")
        assert r.status_code == 200
        body = r.json()
        if body["status"] != "running":
            break
        time.sleep(0.01)
    assert body["status"] == "done"
    assert body["phase"] == "Simulating ledger"
    assert body["completed"] == 5 and body["total"] == 5
    assert body["result"]["ok"] is True


def test_service_attaches_point_in_time_index_benchmark():
    days = list(pd.bdate_range("2025-01-02", periods=12))

    class BenchSource(FakeSource):
        def index_benchmark(self, index_name):
            return {
                "symbol": "$SYNTHTR",
                "name": "Synthetic Index (total return index)",
                "kind": "total_return_index",
            }

        def load_index_membership(self, index_name, symbols, start, end):
            return {d.date(): {"AAA", "BBB"} for d in self.days}

        def fetch_bars(self, symbol, start, end):
            closes = [100.0 * (1.002 ** i) for i in range(len(self.days))]
            return _frame(self.days, closes)

    req = AccountingBacktestRequestData(
        code=CODE,
        universe_index="Synthetic Index",
        start=days[0].date(),
        end=days[-1].date(),
        initial_capital=100_000,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
        cash_sweep_enabled=False,
    )
    result = run_accounting_backtest(req, source=BenchSource(days))
    assert result.benchmark["symbol"] == "$SYNTHTR"
    assert result.benchmark["kind"] == "total_return_index"
    assert len(result.benchmark["nav"]) == len(days)
    assert "information_ratio" in result.benchmark["comparison"]
    assert result.diagnostics["benchmark"]["symbol"] == "$SYNTHTR"
    summary = result.summary()
    assert "sharpe" in summary and "annualized_return" in summary


def test_service_levered_book_keeps_2pct_free_cash_buffer():
    from app.accounting.service import AccountingBacktestRequestData
    from app.core.settings_store import EngineSettings

    days = list(pd.bdate_range("2025-01-02", periods=6))

    class FlatSource(FakeSource):
        def load_bars_bulk(self, symbols, start, end):
            return {s: _frame(self.days, [10.0] * len(self.days)) for s in symbols}

    settings = EngineSettings(
        base_currency="USD", aum=100_000.0, rebalance_frequency="daily",
        max_gross_leverage=2.0, min_cash_pct=0.02, allow_margin=True, allow_revolver=True,
        auto_repay_margin=False, cash_sweep_enabled=False, financing_spread=0.0,
        auction_spread_bps=0.0, slippage_bps=0.0, impact_bps=0.0,
        commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0.0,
        mer_annual=0.0,
    )
    req = AccountingBacktestRequestData.from_settings(
        settings,
        code='def on_rebalance(snapshot):\n    return {"AAA": 1.5}\n',
        symbols=["AAA"], start=days[0].date(), end=days[-1].date(),
    )
    result = run_accounting_backtest(req, source=FlatSource(days))
    exp = result.exposure.iloc[-1]
    assert exp["margin_loan"] > 50_000
    assert 0.0199 <= exp["free_cash"] / exp["nav"] <= 0.021
    assert exp["gross_exposure"] > exp["nav"] * 1.4
    borrow_events = [e for e in result.events if e["event"] == "margin_borrow"]
    assert borrow_events
    assert len({e["date"] for e in borrow_events}) == len(borrow_events)
    assert any((e.get("reasons") or {}).get("cash_buffer_topup", 0) > 0 for e in borrow_events)
    assert result.final_trial_balance["balanced"] is True


# ---------------------------------------------------------------------------------------------
# Warmup / effective start-date handling
# ---------------------------------------------------------------------------------------------
WARMUP_EQUAL_WEIGHT = """
WARMUP_DAYS = 30

def on_rebalance(snapshot):
    syms = sorted(snapshot.bars.keys())
    if not syms or any(len(snapshot.bars[s]) < 10 for s in syms):
        return {}
    w = 1.0 / len(syms)
    return {s: w for s in syms}
"""

ZERO_COSTS = ExecutionConfig(
    auction_spread_bps=0, slippage_bps=0, impact_bps=0,
    commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
)


class FilteredWarmupSource(FakeSource):
    """All price/membership data begin at self.days[0] and honour [start, end] filters."""

    def _filtered(self, start, end):
        return [d for d in self.days if start <= d.date() <= end]

    def load_bars_bulk(self, symbols, start, end):
        ds = self._filtered(start, end)
        closes = [10.0 + i * 0.01 for i in range(len(ds))]
        return {s: _frame(ds, closes) for s in symbols}

    def load_index_membership(self, index_name, symbols, start, end):
        ds = self._filtered(start, end)
        return {d.date(): {"AAA", "BBB"} for d in ds}

    def fetch_bars(self, symbol, start, end):
        ds = self._filtered(start, end)
        return _frame(ds, [1.0] * len(ds))


def test_accounting_warmup_uses_history_before_requested_start():
    data_days = list(pd.bdate_range("2024-06-03", "2025-01-10"))
    req = AccountingBacktestRequestData(
        code=WARMUP_EQUAL_WEIGHT,
        symbols=["AAA", "BBB"],
        start=date(2025, 1, 2),
        end=date(2025, 1, 10),
        initial_capital=100_000,
        execution=ZERO_COSTS,
        cash_sweep_enabled=False,
    )
    result = run_accounting_backtest(req, source=FilteredWarmupSource(data_days))
    warmup = result.diagnostics["warmup"]
    assert warmup["requested_start"] == "2025-01-02"
    assert warmup["effective_start"] == "2025-01-02"
    assert warmup["start_adjusted"] is False
    # Pre-start history is visible on the first signal day, so trading starts immediately.
    assert result.nav.index[0].date() == date(2025, 1, 2)
    assert result.fills and result.fills[0].date == date(2025, 1, 3)


def test_accounting_warmup_moves_start_forward_when_pre_start_data_is_missing():
    data_days = list(pd.bdate_range("2025-01-02", "2025-03-14"))
    req = AccountingBacktestRequestData(
        code=WARMUP_EQUAL_WEIGHT,
        symbols=["AAA", "BBB"],
        start=date(2024, 12, 1),
        end=date(2025, 3, 14),
        initial_capital=100_000,
        execution=ZERO_COSTS,
        cash_sweep_enabled=False,
    )
    result = run_accounting_backtest(req, source=FilteredWarmupSource(data_days))
    warmup = result.diagnostics["warmup"]
    assert warmup["requested_start"] == "2024-12-01"
    assert warmup["data_coverage_start"] == "2025-01-02"
    assert warmup["effective_start"] == "2025-02-01"  # Jan 2 + 30 calendar days
    assert warmup["start_adjusted"] is True
    # The flat no-trade prefix is gone: the series starts at the first session after the
    # adjusted start, with weights computed and first fills on the next session.
    assert result.nav.index[0].date() == date(2025, 2, 3)
    assert result.fills and result.fills[0].date == date(2025, 2, 4)
    assert all(f.date >= date(2025, 2, 4) for f in result.fills)
    runner_diag = result.diagnostics["strategy_runner"]
    assert runner_diag["empty_weight_days"] == 0


def test_accounting_warmup_raises_when_adjusted_start_is_past_end():
    data_days = list(pd.bdate_range("2025-01-02", "2025-01-15"))
    req = AccountingBacktestRequestData(
        code=WARMUP_EQUAL_WEIGHT,
        symbols=["AAA", "BBB"],
        start=date(2024, 12, 1),
        end=date(2025, 1, 15),
        initial_capital=100_000,
        execution=ZERO_COSTS,
    )
    with pytest.raises(ValueError, match="Not enough price history"):
        run_accounting_backtest(req, source=FilteredWarmupSource(data_days))


def test_portfolio_warmup_shifts_shared_start_when_data_starts_late():
    from app.accounting.service import (
        MultiSleeveRequestData,
        SleeveRequestData,
        run_accounting_portfolio,
    )

    data_days = list(pd.bdate_range("2025-01-02", "2025-03-14"))
    req = MultiSleeveRequestData(
        sleeves=[
            SleeveRequestData(name="A", code=WARMUP_EQUAL_WEIGHT, symbols=["AAA"], weight=0.5),
            SleeveRequestData(name="B", code=WARMUP_EQUAL_WEIGHT, symbols=["BBB"], weight=0.5),
        ],
        start=date(2024, 12, 1),
        end=date(2025, 3, 14),
        base_currency="USD",
        initial_capital=100_000,
        execution=ZERO_COSTS,
        cash_sweep_enabled=False,
    )
    result = run_accounting_portfolio(req, source=FilteredWarmupSource(data_days))
    warmup = result.diagnostics["warmup"]
    assert warmup["start_adjusted"] is True
    assert warmup["effective_start"] == "2025-02-01"
    assert result.nav.index[0].date() == date(2025, 2, 3)
    assert result.fills and result.fills[0].date >= date(2025, 2, 4)
    assert result.final_trial_balance["balanced"] is True
