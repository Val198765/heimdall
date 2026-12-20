"""Phase 1 accounting kernel tests: ledger, execution model and ledger-backed simulator."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

from app.accounting.execution import (
    ExecutionConfig,
    OrderRequest,
    compute_adv,
    execute_orders,
    plan_target_orders,
)
from app.accounting.instruments import AssetClass, Instrument, InstrumentMaster
from app.accounting.ledger import (
    CASH,
    CAPITAL,
    FX_LOSS,
    JournalEntry,
    Ledger,
    Posting,
    d,
)
from app.accounting.simulator import AccountingBacktestEngine, InsufficientCashError, SimulationConfig
from app.accounting.store import LedgerStore
from app.core.telemetry import ResourceMonitor


def _days(n: int = 6) -> list[pd.Timestamp]:
    return list(pd.bdate_range("2025-01-02", periods=n))


def _bars(days, closes, volume=10_000_000, dividends=None, splits=None):
    df = pd.DataFrame(
        {
            "open": closes,
            "high": closes,
            "low": closes,
            "close": closes,
            "volume": [volume] * len(days),
            "dividend": dividends if dividends is not None else [0.0] * len(days),
            "split_factor": splits if splits is not None else [1.0] * len(days),
        },
        index=pd.DatetimeIndex(days),
    )
    return df


def _equity(symbol="AAA", currency="USD"):
    return Instrument(symbol=symbol, asset_class=AssetClass.EQUITY, currency=currency,
                      tick_size=Decimal("0.01"))


# ---------------------------------------------------------------------------------------
# Ledger
# ---------------------------------------------------------------------------------------
def test_ledger_rejects_unbalanced_entry():
    with pytest.raises(ValueError, match="does not balance"):
        JournalEntry(
            date=date(2025, 1, 2),
            description="bad",
            postings=[
                Posting.base(CASH, 100, "USD"),
                Posting.base(CAPITAL, -90, "USD"),
            ],
        )


def test_ledger_multi_currency_fx_and_reports():
    ledger = Ledger("USD")
    ledger.post(
        date(2025, 1, 2),
        "Capital",
        [Posting.base(CASH, 1000, "USD"), Posting.base(CAPITAL, -1000, "USD")],
    )
    # Buy CAD 1000 at 0.75 USD/CAD: CAD cash debit base 750, USD cash credit 750.
    ledger.post(
        date(2025, 1, 2),
        "FX conversion",
        [
            Posting.local(CASH, 1000, "CAD", "0.75"),
            Posting.local(CASH, -750, "USD", "1"),
        ],
    )
    assert ledger.local_balance(CASH, "CAD") == Decimal("1000")
    assert ledger.local_balance(CASH, "USD") == Decimal("250")
    tb = ledger.trial_balance()
    assert tb["balanced"] is True
    assert tb["total_debit"] == tb["total_credit"]
    assert ledger.net_assets() == Decimal("1000")
    ident = ledger.equity_and_earnings()
    assert abs(ident["accounting_identity_error"]) <= Decimal("0.000001")

    # FX conversion with a spread books the difference to FX expense.
    ledger.post(
        date(2025, 1, 3),
        "FX with spread",
        [
            Posting.local(CASH, 100, "CAD", "0.74"),
            Posting.local(CASH, -75, "USD", "1"),
            Posting.local(FX_LOSS, Decimal("1.00"), "USD", "1"),
        ],
    )
    assert ledger.income_statement()["expense:fx_loss"] == Decimal("1.00")
    assert ledger.trial_balance()["balanced"] is True


def test_ledger_store_round_trip(tmp_path):
    store = LedgerStore(tmp_path / "book.sqlite")
    ledger = Ledger("USD")
    ledger.post(
        date(2025, 1, 2), "Capital",
        [Posting.base(CASH, 500, "USD"), Posting.base(CAPITAL, -500, "USD")],
    )
    ledger.post(
        date(2025, 1, 3), "Gain",
        [Posting.base(CASH, 10, "USD"), Posting.base("income:other", -10, "USD")],
    )
    store.save_ledger("book-1", ledger)
    store.save_ledger("book-1", ledger)  # idempotent
    assert store.entry_count("book-1") == 2
    loaded = store.load_ledger("book-1")
    assert loaded.base_currency == "USD"
    assert loaded.net_assets() == Decimal("510")
    assert loaded.trial_balance()["balanced"] is True
    assert store.list_books()[0]["book_id"] == "book-1"
    store.close()


# ---------------------------------------------------------------------------------------
# Execution model
# ---------------------------------------------------------------------------------------
def test_adv_is_point_in_time():
    days = _days(4)
    bars = _bars(days, [10, 10, 10, 100], volume=1_000_000)
    adv_before = compute_adv(bars, days[1].date(), window=30)
    assert adv_before.shares == Decimal("1000000")
    assert adv_before.dollars == Decimal("10000000")
    adv_after = compute_adv(bars, days[3].date(), window=2)
    # last 2 rows: 10 and 100 -> mean shares 1m, mean dollars (10m + 100m)/2 = 55m
    assert adv_after.dollars == Decimal("55000000")


def test_execution_filters_index_membership_price_and_adv():
    day = date(2025, 1, 6)
    instruments = {
        "BIG": _equity("BIG"),
        "NONMEMBER": _equity("NONMEMBER"),
        "PENNY": _equity("PENNY"),
        "THIN": _equity("THIN"),
        "EXIT": _equity("EXIT"),
    }
    bars = {
        "BIG": pd.DataFrame({"close": [10.0], "volume": [1_000_000]}, index=[pd.Timestamp(day)]),
        "NONMEMBER": pd.DataFrame({"close": [10.0], "volume": [1_000_000]}, index=[pd.Timestamp(day)]),
        "PENNY": pd.DataFrame({"close": [0.5], "volume": [100_000_000]}, index=[pd.Timestamp(day)]),
        "THIN": pd.DataFrame({"close": [10.0], "volume": [1000]}, index=[pd.Timestamp(day)]),
        "EXIT": pd.DataFrame({"close": [0.5], "volume": [1000]}, index=[pd.Timestamp(day)]),
    }
    cfg = ExecutionConfig(
        auction_spread_bps=5, slippage_bps=5, impact_bps=0, min_price=1.0,
        min_adv_dollars=1_000_000, commission_per_share=0.005, min_commission=1.0,
    )
    orders = [
        OrderRequest(s, "BUY", d(100), current_quantity=d(0), target_quantity=d(100))
        for s in ("BIG", "NONMEMBER", "PENNY", "THIN")
    ]
    # A held non-member that has lost eligibility must still be allowed to exit.
    orders.append(
        OrderRequest("EXIT", "SELL", d(100), current_quantity=d(100), target_quantity=d(0))
    )
    outcome = execute_orders(
        day, orders, bars, instruments, cfg, index_membership={"BIG", "PENNY", "THIN"},
        held_symbols={"EXIT"},
    )
    filled = {f.symbol for f in outcome.fills}
    rejected = {r.symbol: r.reason for r in outcome.rejected}
    assert filled == {"BIG", "EXIT"}
    assert rejected == {
        "NONMEMBER": "not_index_member",
        "PENNY": "below_min_price",
        "THIN": "below_min_adv_dollars",
    }
    buy = next(f for f in outcome.fills if f.symbol == "BIG")
    assert buy.fill_price == Decimal("10.01")  # 10 bps adverse, rounded to tick
    assert buy.commission_local == Decimal("1.0")
    sell = next(f for f in outcome.fills if f.symbol == "EXIT")
    assert sell.fill_price < sell.close_price  # sells receive less than the official close


def test_volume_cap_clips_and_carries_residual():
    day = date(2025, 1, 6)
    instruments = {"AAA": _equity("AAA")}
    bars = {"AAA": pd.DataFrame({"close": [10.0], "volume": [100_000]}, index=[pd.Timestamp(day)])}
    cfg = ExecutionConfig(
        max_participation_rate=0.03, auction_spread_bps=0, slippage_bps=0, impact_bps=0,
        commission_per_share=0.0, min_commission=0.0,
    )
    order = OrderRequest("AAA", "BUY", d(10_000), current_quantity=d(0), target_quantity=d(10_000))
    out = execute_orders(day, [order], bars, instruments, cfg)
    # 3% of 100,000 = 3,000 shares max on the day; 7,000 carried.
    assert out.fills[0].quantity == Decimal("3000")
    assert out.residual_orders[0].quantity == Decimal("7000")
    assert out.fills[0].participation == Decimal("0.03")


def test_plan_target_orders_whole_shares_and_short_equity_orders():
    instruments = InstrumentMaster({"AAA": _equity("AAA"), "SHORT": _equity("SHORT")})
    orders, rejected = plan_target_orders(
        {"AAA": 0.5, "SHORT": -0.2},
        {},
        100_000,
        {"AAA": 33.0, "SHORT": 10.0},
        {"USD": 1.0},
        instruments,
        day=date(2025, 1, 6),
    )
    by_symbol = {o.symbol: o for o in orders}
    assert by_symbol["AAA"].side == "BUY" and by_symbol["AAA"].quantity == Decimal("1515")
    assert by_symbol["SHORT"].side == "SELL" and by_symbol["SHORT"].quantity == Decimal("2000")
    assert by_symbol["SHORT"].target_quantity == Decimal("-2000")
    assert rejected == []


# ---------------------------------------------------------------------------------------
# Ledger-backed simulator
# ---------------------------------------------------------------------------------------
def test_simulator_single_equity_buy_and_hold_accounting():
    days = _days(4)
    bars = {"AAA": _bars(days, [10.0, 10.0, 10.5, 10.5])}
    cfg = SimulationConfig(
        base_currency="USD",
        initial_capital=100_000,
        execution=ExecutionConfig(
            auction_spread_bps=5, slippage_bps=5, impact_bps=0,
            commission_per_share=0.005, min_commission=1.0,
        ),
        auto_repay_margin=False,
        margin_spread=0.0,
    )
    engine = AccountingBacktestEngine(cfg)
    result = engine.run(
        weights_by_signal={days[0]: {"AAA": 1.0}},
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"AAA": _equity("AAA")},
    )
    # day0: no trade, NAV = capital. day1 executes at close 10.00 + 10bps = 10.01.
    assert result.nav.iloc[0] == pytest.approx(100_000)
    assert len(result.fills) == 1
    fill = result.fills[0]
    assert fill.quantity == Decimal("10000")
    assert fill.fill_price == Decimal("10.01")
    assert fill.commission_local == Decimal("50.00")
    # Cash: 100k - (100,100 + 50) -> borrowed 150; NAV after trade at close 10 = 100k - 100 spread - 50 comm = 99,850
    assert result.nav.iloc[1] == pytest.approx(99_850)
    # day2 close 10.5: securities 105,000, loan 150 -> NAV 104,850.
    assert result.nav.iloc[2] == pytest.approx(104_850)
    assert result.nav.iloc[3] == pytest.approx(104_850)

    assert result.cost_totals["commissions"] == pytest.approx(50.0)
    assert result.cost_totals["unrealized_gain"] == pytest.approx(4900.0)
    tb = result.final_trial_balance
    assert tb["balanced"] is True
    ident = result.ledger.equity_and_earnings()
    assert abs(ident["accounting_identity_error"]) <= Decimal("0.0001")
    assert result.exposure.iloc[-1]["margin_loan"] == pytest.approx(150.0)
    assert result.exposure.iloc[-1]["securities"] == pytest.approx(105_000.0)
    # Diagnostics populated by ResourceMonitor.
    assert "stages" in result.diagnostics
    assert result.diagnostics["wall_seconds"] >= 0


def test_simulator_rejects_untradeable_names_records_reasons():
    days = _days(3)
    bars = {
        "GOOD": _bars(days, [10.0, 10.0, 10.0]),
        "NANO": _bars(days, [10.0, 10.0, 10.0], volume=1000),  # $10k ADV < $1m
    }
    cfg = SimulationConfig(
        initial_capital=100_000,
        execution=ExecutionConfig(min_adv_dollars=1_000_000, impact_bps=0),
    )
    result = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"GOOD": 0.5, "NANO": 0.5}},
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"GOOD": _equity("GOOD"), "NANO": _equity("NANO")},
        index_membership={"GOOD"},
    )
    assert [f.symbol for f in result.fills] == ["GOOD"]
    reasons = {r.symbol: r.reason for r in result.rejected}
    assert reasons["NANO"] in ("not_index_member", "below_min_adv_dollars")
    summary = result.summary()
    assert summary["rejected"] == len(result.rejected)
    assert summary["rejected_by_reason"][reasons["NANO"]] >= 1


def test_simulator_volume_cap_carries_residual_to_following_day():
    days = _days(4)
    # ADV = 100,000 shares -> 3% = 3,000/day cap. Target 7,500 shares needs 3 days.
    bars = {"AAA": _bars(days, [10.0, 10.0, 10.0, 10.0], volume=100_000)}
    cfg = SimulationConfig(
        initial_capital=100_000,
        auto_repay_margin=False,
        execution=ExecutionConfig(
            max_participation_rate=0.03, auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
            max_residual_calendar_days=10,
        ),
    )
    result = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"AAA": 0.75}},  # 7,500 shares
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"AAA": _equity("AAA")},
    )
    qtys = [int(f.quantity) for f in result.fills]
    assert qtys == [3000, 3000, 1500]
    assert all(f.participation <= Decimal("0.03") for f in result.fills)
    assert len(result.residual_orders) == 0


def test_simulator_multi_currency_cad_with_fx_conversion_dividend_and_revaluation():
    days = _days(4)
    # CAD stock; base USD. 1 CAD = 0.75 USD, then 0.74 (CAD weakens).
    bars = {
        "CNR": _bars(days, [100.0, 100.0, 100.0, 100.0],
                     dividends=[0, 0, 0, 0.5])
    }
    fx = pd.Series([0.75, 0.75, 0.74, 0.74], index=days)
    cfg = SimulationConfig(
        base_currency="USD",
        initial_capital=100_000,
        fx_spread_bps=10,
        auto_repay_margin=False,
        margin_spread=0.0,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    result = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"CNR": 0.75}},  # $75k USD / 0.75 = CAD 100,000 -> 1000 sh
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"CNR": _equity("CNR", "CAD")},
        fx_rates={"CAD": fx},
    )
    assert len(result.fills) == 1
    fill = result.fills[0]
    assert fill.quantity == Decimal("1000")
    assert fill.currency == "CAD"
    # Need CAD 100,000; USD paid = 100,000 * 0.75 * 1.001 = 75,075 -> FX loss 75 USD.
    assert result.cost_totals["fx_pnl"] == pytest.approx(-75.0, abs=0.01)
    # Day 3 dividend CAD 0.5 * 1000 = CAD 500 = USD 370 (received at 0.74).
    assert result.cost_totals["dividends"] == pytest.approx(370.0, abs=0.01)
    assert result.cash_by_currency["CAD"].iloc[-1] == pytest.approx(500.0)
    assert result.final_trial_balance["balanced"] is True
    assert abs(result.ledger.equity_and_earnings()["accounting_identity_error"]) <= Decimal("0.0001")


def test_simulator_refuses_to_backfill_leading_fx_gap_from_future():
    days = _days(4)
    bars = {"CNR": _bars(days, [100.0] * 4)}
    # FX observation starts one day AFTER the run start -> must not bfill future rate.
    fx = pd.Series([0.75, 0.74, 0.74], index=days[1:])
    cfg = SimulationConfig(
        base_currency="USD",
        initial_capital=100_000,
        auto_repay_margin=False,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    with pytest.raises(ValueError, match="future rate"):
        AccountingBacktestEngine(cfg).run(
            weights_by_signal={days[0]: {"CNR": 0.75}},
            trading_days=days,
            bars_by_symbol=bars,
            instruments={"CNR": _equity("CNR", "CAD")},
            fx_rates={"CAD": fx},
        )


def test_simulator_cash_parking_and_margin_interest():
    days = _days(4)
    bars = {"AAA": _bars(days, [10.0, 10.0, 10.0, 10.0])}
    rates = pd.Series([0.05, 0.05, 0.05, 0.05], index=days)

    # 1) Partially invested -> positive cash earns SOFR-like policy rate.
    cfg_cash = SimulationConfig(
        initial_capital=100_000,
        auto_repay_margin=False,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    result_cash = AccountingBacktestEngine(cfg_cash).run(
        weights_by_signal={days[0]: {"AAA": 0.5}},
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"AAA": _equity("AAA")},
        policy_rates={"USD": rates},
    )
    assert result_cash.cost_totals["interest_income"] > 0
    # Day 0 earns on the full 100k, then days 1-3 on ~50k cash, at 5%/360.
    expected = 100_000 * 0.05 / 360 + 50_000 * 0.05 / 360 * 3
    assert result_cash.cost_totals["interest_income"] == pytest.approx(expected, rel=0.02)

    # 2) >100% weight forces margin borrowing -> interest expense + loan stays outstanding.
    result_margin = AccountingBacktestEngine(cfg_cash).run(
        weights_by_signal={days[0]: {"AAA": 1.1}},
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"AAA": _equity("AAA")},
        policy_rates={"USD": rates},
    )
    assert result_margin.cost_totals["interest_expense"] > 0
    assert result_margin.exposure.iloc[-1]["margin_loan"] > 10_000
    assert result_margin.final_trial_balance["balanced"] is True


def test_simulator_no_margin_raises_insufficient_cash():
    days = _days(3)
    bars = {"AAA": _bars(days, [10.0, 10.0, 10.0])}
    cfg = SimulationConfig(
        initial_capital=100_000,
        allow_margin=False,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    with pytest.raises(InsufficientCashError):
        AccountingBacktestEngine(cfg).run(
            weights_by_signal={days[0]: {"AAA": 1.1}},
            trading_days=days,
            bars_by_symbol=bars,
            instruments={"AAA": _equity("AAA")},
        )


def test_simulator_dividend_and_split_raw_price_accounting():
    days = _days(5)
    # Day 2: 2-for-1 split -> raw close halves from 10 to 5, split_factor=2.
    # Day 3: dividend 0.5/share on post-split 200 shares -> 100 cash.
    bars = {
        "AAA": _bars(
            days,
            [10.0, 10.0, 5.0, 5.0, 5.0],
            dividends=[0, 0, 0, 0.5, 0],
            splits=[1, 1, 2, 1, 1],
        )
    }
    cfg = SimulationConfig(
        initial_capital=100_000,
        auto_repay_margin=False,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    result = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"AAA": 1.0}},
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"AAA": _equity("AAA")},
    )
    # 10,000 shares bought at 10; split doubles to 20,000 at 5 -> NAV unchanged by split.
    split_events = [e for e in result.events if e["event"] == "split"]
    assert split_events and split_events[0]["factor"] == 2.0
    assert result.nav.iloc[2] == pytest.approx(result.nav.iloc[1], abs=0.01)
    # Dividend: 20,000 * 0.5 = 10,000 cash, NAV rises by 10,000 on day 3.
    assert result.cost_totals["dividends"] == pytest.approx(10_000.0)
    assert result.exposure.iloc[-1]["securities"] == pytest.approx(100_000.0)
    assert result.exposure.iloc[-1]["cash"] == pytest.approx(10_000.0)
    assert result.nav.iloc[-1] == pytest.approx(110_000.0)
    assert result.final_trial_balance["balanced"] is True


def test_simulator_split_scales_residual_orders_and_short_positions():
    from app.accounting.attribution import build_pnl_attribution_from_ledger

    days = _days(4)
    # Day1: partial fill capped by ADV -> residual order. Day2: 2-for-1 split; the residual
    # order must also double so the strategy buys the intended post-split share count.
    bars = {
        "AAA": _bars(
            days,
            [10.0, 10.0, 5.0, 5.0],
            volume=1_000_000,
            splits=[1.0, 1.0, 2.0, 1.0],
        )
    }
    # Use raw volumes that set a tight day-1 cap (500 shares) then a deep day-2 market.
    bars["AAA"]["volume"] = [500.0, 500.0, 5_000_000.0, 5_000_000.0]
    cfg = SimulationConfig(
        initial_capital=10_000,
        auto_repay_margin=False,
        short_borrow_bps=0.0,
        execution=ExecutionConfig(
            max_participation_rate=1.0,
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    result = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"AAA": 1.0}},
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"AAA": _equity("AAA")},
    )
    assert [f.quantity for f in result.fills] == [Decimal("500"), Decimal("1000")]
    assert any(
        e["event"] == "split" and e["symbol"] == "AAA" and e["factor"] == 2.0
        and e["old_quantity"] == 500.0 and e["new_quantity"] == 1000.0
        for e in result.events
    )
    final_pos = result.holdings_history.sort_values("date").iloc[-1]
    assert final_pos["quantity"] == 2000.0
    assert result.nav.iloc[-1] == pytest.approx(10_000.0, abs=0.01)
    assert result.final_trial_balance["balanced"] is True

    # Short positions scale by the split factor too (quantity -500 -> -1000, residual -> 1000).
    short_result = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"AAA": -1.0}},
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"AAA": _equity("AAA")},
    )
    assert [f.quantity for f in short_result.fills] == [Decimal("500"), Decimal("1000")]
    assert any(
        e["event"] == "split" and e["old_quantity"] == -500.0 and e["new_quantity"] == -1000.0
        for e in short_result.events
    )
    final_short = short_result.holdings_history.sort_values("date").iloc[-1]
    assert final_short["quantity"] == -2000.0
    assert short_result.nav.iloc[-1] == pytest.approx(10_000.0, abs=0.01)
    assert short_result.final_trial_balance["balanced"] is True

    # `split_ratio` alias is accepted as split factor by the simulator's bar preparation.
    alias_bars = {"AAA": _bars(days, [10.0, 10.0, 5.0, 5.0]).drop(columns=["split_factor"])}
    alias_bars["AAA"]["split_ratio"] = [1.0, 1.0, 2.0, 1.0]
    alias_result = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"AAA": 1.0}},
        trading_days=days,
        bars_by_symbol=alias_bars,
        instruments={"AAA": _equity("AAA")},
    )
    assert any(
        e["event"] == "split" and e["factor"] == 2.0 and e["new_quantity"] == 2000.0
        for e in alias_result.events
    )

    pnl = build_pnl_attribution_from_ledger(
        alias_result.ledger, avg_nav=float(alias_result.nav.mean()), base_currency="USD"
    )
    assert sum(c["amount"] for c in pnl["components"]) == pytest.approx(pnl["net_pnl"], abs=0.01)
    assert pnl["net_pnl"] == pytest.approx(pnl["retained_earnings"], abs=0.01)
    assert pnl["reconciliation"]["difference"] == pytest.approx(0.0, abs=0.01)


def test_simulator_pnl_attribution_includes_unrealized_costs_and_liabilities():
    from app.accounting.attribution import (
        build_pnl_attribution_from_ledger,
        build_pnl_attribution_from_serialized,
    )
    from app.api.accounting import _serialize_result

    days = _days(4)
    bars = {"AAA": _bars(days, [10.0, 10.0, 10.5, 10.5], dividends=[0, 0, 0.25, 0])}
    rates = pd.Series([0.05] * 4, index=days)
    cfg = SimulationConfig(
        initial_capital=100_000,
        auto_repay_margin=False,
        cash_sweep_enabled=False,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.01, min_commission=1.0, min_adv_dollars=0,
        ),
    )
    result = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"AAA": 1.1}},
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"AAA": _equity("AAA")},
        policy_rates={"USD": rates},
    )
    pnl = build_pnl_attribution_from_ledger(
        result.ledger, avg_nav=float(result.nav.mean()), base_currency="USD"
    )
    by_key = {c["key"]: c for c in pnl["components"]}
    assert by_key["unrealized_gain"]["amount"] > 0
    assert by_key["dividends"]["amount"] > 0
    assert by_key["commissions"]["amount"] < 0
    assert by_key["interest_expense"]["amount"] < 0
    assert sum(c["amount"] for c in pnl["components"]) == pytest.approx(pnl["net_pnl"], abs=0.01)
    assert pnl["net_pnl"] == pytest.approx(pnl["retained_earnings"], abs=0.01)
    recon = pnl["reconciliation"]
    assert recon["opening_capital"] + recon["net_pnl"] == pytest.approx(recon["ending_nav"], abs=0.01)
    assert recon["difference"] == pytest.approx(0.0, abs=0.01)
    liabilities = {item["key"]: item["amount"] for item in pnl["liabilities"]}
    assert liabilities["margin_loan"] > 0
    assert pnl["total_liabilities"] == pytest.approx(sum(liabilities.values()), abs=0.01)
    assets = {item["key"]: item["amount"] for item in pnl["assets"]}
    assert assets["securities_long"] > 0
    assert pnl["total_assets"] == pytest.approx(sum(assets.values()), abs=0.01)
    assert pnl["total_assets"] == pytest.approx(
        pnl["total_liabilities"] + pnl["net_assets"], abs=0.01
    )
    assert pnl["net_assets"] == pytest.approx(recon["ending_nav"], abs=0.01)
    equity = pnl["equity"]
    assert equity["contributed_capital"] + equity["retained_earnings"] == pytest.approx(
        equity["total_equity"], abs=0.01
    )
    assert equity["total_equity"] == pytest.approx(pnl["net_assets"], abs=0.01)
    assert pnl["balance_sheet_check"] == pytest.approx(0.0, abs=0.01)

    serialized = _serialize_result(result).model_dump()
    rebuilt = build_pnl_attribution_from_serialized(serialized, avg_nav=float(result.nav.mean()))
    assert rebuilt["net_pnl"] == pytest.approx(pnl["net_pnl"], abs=0.01)
    assert rebuilt["total_assets"] == pytest.approx(pnl["total_assets"], abs=0.01)
    assert rebuilt["total_liabilities"] == pytest.approx(pnl["total_liabilities"], abs=0.01)
    assert rebuilt["balance_sheet_check"] == pytest.approx(0.0, abs=0.01)
    assert rebuilt["reconciliation"]["difference"] == pytest.approx(0.0, abs=0.01)


def test_simulator_futures_margin_variation_and_close():
    days = _days(5)
    bars = {
        "ES": pd.DataFrame(
            {
                "close": [100.0, 100.0, 110.0, 110.0, 110.0],
                "volume": [1_000_000] * 5,
                "dividend": [0.0] * 5,
                "split_factor": [1.0] * 5,
            },
            index=pd.DatetimeIndex(days),
        )
    }
    fut = Instrument(
        symbol="ES", asset_class=AssetClass.FUTURE, currency="USD",
        point_value=Decimal("50"), tick_size=Decimal("0.25"),
        initial_margin=Decimal("10000"), maintenance_margin=Decimal("9000"),
    )
    cfg = SimulationConfig(
        initial_capital=100_000,
        auto_repay_margin=False,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            futures_commission_per_contract=2.0, min_adv_dollars=0,
        ),
    )
    # Signal day0: 20% notional -> 0.2*100k / (100*50)=4 contracts; signal day2: flat -> close at day3.
    result = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"ES": 0.2}, days[2]: {}},
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"ES": fut},
    )
    # Opened 4 contracts on day1, closed on day3 (signal day2 executes day3).
    assert [f.side for f in result.fills] == ["BUY", "SELL"]
    assert result.fills[0].quantity == Decimal("4")
    # Day2 price 100->110: variation = 4*50*10 = 2,000 to cash.
    assert result.cost_totals["futures_mtm"] == pytest.approx(2000.0 - 0.0)
    # Commissions: 4*2 + 4*2 = 16.
    assert result.cost_totals["commissions"] == pytest.approx(16.0)
    # Margin deposit posted then released fully on close.
    assert result.exposure.iloc[1]["futures_margin_deposit"] == pytest.approx(40_000.0)
    assert result.exposure.iloc[-1]["futures_margin_deposit"] == pytest.approx(0.0)
    assert result.nav.iloc[-1] == pytest.approx(100_000 + 2000 - 16, abs=0.01)
    assert result.final_trial_balance["balanced"] is True
    assert abs(result.ledger.equity_and_earnings()["accounting_identity_error"]) <= Decimal("0.0001")


def test_telemetry_monitor_snapshot():
    m = ResourceMonitor("unit")
    with m.stage("a"):
        pass
    with m.stage("a"):
        pass
    snap = m.snapshot()
    assert snap["name"] == "unit"
    assert snap["stages"][0]["name"] == "a"
    assert snap["stages"][0]["calls"] == 2
    assert snap["wall_seconds"] >= 0


def test_simulator_delisting_liquidation_after_grace_period():
    days = _days(9)
    # AAA trades days 0-2, then stops (delisted); days 3-5 are missing = grace 3 triggers sale.
    all_bars = _bars(days, [10.0] * len(days))
    bars = {"AAA": all_bars.iloc[:3]}
    cfg = SimulationConfig(
        initial_capital=100_000,
        auto_repay_margin=False,
        margin_spread=0.0,
        delisting_grace_sessions=3,
        delisting_haircut_bps=1000.0,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    result = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"AAA": 1.0}},
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"AAA": _equity("AAA")},
    )
    events = [e for e in result.events if e["event"] == "delisting_liquidation"]
    assert len(events) == 1
    assert events[0]["date"] == days[5].date().isoformat()
    assert events[0]["liquidation_price"] == pytest.approx(9.0)
    sells = [f for f in result.fills if f.side == "SELL"]
    assert len(sells) == 1
    assert sells[0].order_reason == "delisting_liquidation"
    assert sells[0].fill_price == Decimal("9.00")
    # 10,000 shares bought at 10, liquidated at 9 -> 10k loss, no position afterwards.
    assert result.nav.iloc[-1] == pytest.approx(90_000.0, abs=0.01)
    assert result.exposure.iloc[-1]["securities"] == pytest.approx(0.0)
    assert result.exposure.iloc[-1]["cash"] == pytest.approx(90_000.0, abs=0.01)
    assert result.final_trial_balance["balanced"] is True


def test_plan_target_orders_missing_price_does_not_raise_decimal_type_error():
    instruments = InstrumentMaster({"AAA": _equity("AAA")})
    # Weight on a symbol with no price available on the day: must record a clean rejection
    # (this used to raise TypeError: unsupported operand float * Decimal).
    orders, rejected = plan_target_orders(
        {"AAA": 0.5}, {}, 100_000, {}, {"USD": 1.0}, instruments, day=date(2025, 1, 6)
    )
    assert orders == []
    assert any(r.symbol == "AAA" and r.reason == "no_price" for r in rejected)


def test_simulator_short_equity_collateral_102_rule_and_cover():
    days = _days(4)
    bars = {"AAA": _bars(days, [10.0, 10.0, 12.0, 8.0])}
    cfg = SimulationConfig(
        initial_capital=100_000,
        auto_repay_margin=False,
        margin_spread=0.0,
        short_borrow_bps=0.0,
        short_collateral_ratio=1.02,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    result = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"AAA": -0.5}, days[2]: {}},
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"AAA": _equity("AAA")},
    )
    # Day1 opens a 5,000 share short at 10 -> 50,000 proceeds, 51,000 restricted collateral.
    exp1 = result.exposure.iloc[1]
    assert exp1["short_securities"] == pytest.approx(50_000.0)
    assert exp1["restricted_cash"] == pytest.approx(51_000.0)
    assert exp1["cash"] == pytest.approx(150_000.0)
    assert exp1["free_cash"] == pytest.approx(99_000.0)
    assert result.nav.iloc[1] == pytest.approx(100_000.0)
    # Day2 price 12: liability 60,000, collateral requirement 61,200, NAV 90,000.
    exp2 = result.exposure.iloc[2]
    assert exp2["short_securities"] == pytest.approx(60_000.0)
    assert exp2["restricted_cash"] == pytest.approx(61_200.0)
    assert result.nav.iloc[2] == pytest.approx(90_000.0)
    # Day3 cover at 8 -> gain 10,000 overall; no short left, collateral released.
    assert result.exposure.iloc[3]["short_securities"] == pytest.approx(0.0)
    assert result.exposure.iloc[3]["restricted_cash"] == pytest.approx(0.0)
    assert result.nav.iloc[3] == pytest.approx(110_000.0)
    assert result.cost_totals["unrealized_gain"] == pytest.approx(10_000.0)
    assert result.final_trial_balance["balanced"] is True
    assert any(e["event"] == "short_sale" for e in result.events)
    assert any(e["event"] == "short_cover" for e in result.events)
    identity = result.ledger.equity_and_earnings()
    assert abs(identity["accounting_identity_error"]) <= Decimal("0.0001")
    # Daily holdings/cash history captured.
    assert set(result.holdings_history["side"]) == {"short"}
    day1_cash = result.cash_history[result.cash_history["date"] == days[1].date().isoformat()].iloc[0]
    assert day1_cash["restricted_cash"] == pytest.approx(51_000.0)
    assert day1_cash["free_cash"] == pytest.approx(99_000.0)


def test_simulator_short_dividend_and_borrow_accrual():
    days = _days(4)
    bars = {"AAA": _bars(days, [10.0] * 4, dividends=[0, 0, 1.0, 0])}
    rates = pd.Series([0.05] * 4, index=days)
    cfg = SimulationConfig(
        initial_capital=100_000,
        auto_repay_margin=False,
        margin_spread=0.0,
        short_borrow_bps=365.0,  # 1%/yr -> easy to assert
        short_collateral_ratio=1.02,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    result = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"AAA": -0.5}},
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"AAA": _equity("AAA")},
        policy_rates={"USD": rates},
    )
    # Short dividend: shorted shares x 1.0 expense paid in cash.
    short_qty = abs(result.fills[0].quantity)
    assert result.cost_totals["dividend_expense"] == pytest.approx(float(short_qty))
    assert any(e["event"] == "short_dividend_paid" for e in result.events)
    assert result.cost_totals["short_borrow_expense"] > 0
    assert result.final_trial_balance["balanced"] is True


def test_simulator_cash_sweep_parks_idle_cash_and_disinvests_for_purchase():
    days = _days(4)
    bars = {"AAA": _bars(days, [10.0, 10.0, 10.0, 10.0])}
    rates = pd.Series([0.05] * 4, index=days)
    cfg = SimulationConfig(
        initial_capital=100_000,
        auto_repay_margin=False,
        cash_sweep_enabled=True,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    result = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"AAA": 0.5}},
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"AAA": _equity("AAA")},
        policy_rates={"USD": rates},
    )
    # Day0: all 100k parked. Day1: 50k disinvested to buy stock, remaining parked earns interest.
    assert result.exposure.iloc[0]["parked_cash"] > 100_000.0
    assert result.exposure.iloc[1]["parked_cash"] == pytest.approx(50_000.0, rel=0.01)
    assert result.exposure.iloc[1]["operating_cash"] == pytest.approx(0.0, abs=0.01)
    assert result.cost_totals["interest_income"] > 0
    # Ledger has both sweep and disinvest entries.
    descriptions = [e.description for e in result.ledger.entries]
    assert any("Sweep operating cash" in d for d in descriptions)
    assert any("Disinvest parked cash" in d for d in descriptions)
    assert result.final_trial_balance["balanced"] is True


def test_simulator_short_collateral_lives_in_per_short_ledger_subaccounts():
    days = _days(4)
    bars = {
        "AAA": _bars(days, [10.0, 10.0, 12.0, 12.0]),
        "BBB": _bars(days, [20.0, 20.0, 18.0, 18.0]),
    }
    cfg = SimulationConfig(
        initial_capital=100_000,
        auto_repay_margin=False,
        margin_spread=0.0,
        short_borrow_bps=0.0,
        short_collateral_ratio=1.02,
        cash_sweep_enabled=False,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    result = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"AAA": -0.3, "BBB": -0.2}, days[2]: {}},
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"AAA": _equity("AAA"), "BBB": _equity("BBB")},
    )
    day1 = days[1].date()
    aaa_account = result.ledger.local_balance("asset:short_collateral:AAA", "USD", as_of=day1)
    bbb_account = result.ledger.local_balance("asset:short_collateral:BBB", "USD", as_of=day1)
    assert aaa_account > 0 and bbb_account > 0
    # Day1: AAA short at 10 -> 30,000 MV -> 30,600 collateral; BBB at 20 -> 20,000 -> 20,400.
    assert aaa_account == Decimal("30600.00000000")
    assert bbb_account == Decimal("20400.00000000")
    exp1 = result.exposure.iloc[1]
    assert exp1["restricted_cash"] == pytest.approx(51_000.0)
    assert exp1["free_cash"] == pytest.approx(exp1["operating_cash"] + exp1["parked_cash"])
    assert exp1["cash"] == pytest.approx(exp1["operating_cash"] + exp1["parked_cash"] + exp1["restricted_cash"])
    # After full cover on day3 collateral subaccounts are zero and trial balance stays exact.
    assert abs(result.ledger.local_balance("asset:short_collateral:AAA", "USD") or 0) <= Decimal("0.0001")
    assert abs(result.ledger.local_balance("asset:short_collateral:BBB", "USD") or 0) <= Decimal("0.0001")
    assert result.final_trial_balance["balanced"] is True
    assert abs(result.ledger.equity_and_earnings()["accounting_identity_error"]) <= Decimal("0.0001")
    assert any(e["event"] == "short_collateral_pledge" for e in result.events)
    assert any(e["event"] == "short_collateral_release" for e in result.events)


def test_simulator_cash_sweeps_even_at_zero_policy_rate():
    days = _days(3)
    cfg = SimulationConfig(
        initial_capital=100_000,
        default_policy_rate=0.0,
        cash_sweep_enabled=True,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    result = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"AAA": 0.5}},
        trading_days=days,
        bars_by_symbol={"AAA": _bars(days, [10.0] * 3)},
        instruments={"AAA": _equity("AAA")},
    )
    assert result.exposure.iloc[-1]["parked_cash"] > 0
    assert result.exposure.iloc[-1]["free_cash"] == pytest.approx(result.exposure.iloc[-1]["parked_cash"], abs=1.0)
    assert result.cost_totals["interest_income"] == 0.0
    assert result.final_trial_balance["balanced"] is True


def test_simulator_leverage_keeps_cash_buffer_borrows_and_accrues_interest():
    days = _days(4)
    rates = pd.Series([0.05] * 4, index=days)
    cfg = SimulationConfig(
        initial_capital=100_000,
        auto_repay_margin=False,
        allow_margin=True,
        allow_revolver=True,
        min_cash_pct=0.02,
        margin_spread=0.0,
        cash_sweep_enabled=False,
        short_collateral_ratio=1.02,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    result = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"AAA": 1.5}},
        trading_days=days,
        bars_by_symbol={"AAA": _bars(days, [10.0] * 4)},
        instruments={"AAA": _equity("AAA")},
        policy_rates={"USD": rates},
    )
    exp = result.exposure.iloc[-1]
    assert exp["margin_loan"] > 50_000
    assert exp["free_cash"] / exp["nav"] == pytest.approx(0.02, rel=1e-3)
    assert result.cost_totals["interest_expense"] > 0
    borrow_events = [e for e in result.events if e["event"] == "margin_borrow"]
    assert borrow_events
    # Intraday draws are consolidated to at most one margin_borrow event per day, with the
    # cash-buffer reason, total drawn, ending balance and draw count explained.
    assert len({e["date"] for e in borrow_events}) == len(borrow_events)
    assert any((e.get("reasons") or {}).get("cash_buffer_topup", 0) > 0 for e in borrow_events)
    assert all(
        e.get("amount", 0) > 0 and e.get("ending_balance", 0) > 0 and e.get("draw_count", 0) >= 1
        for e in borrow_events
    )
    assert result.final_trial_balance["balanced"] is True
    assert abs(result.ledger.equity_and_earnings()["accounting_identity_error"]) <= Decimal("0.0001")


def test_simulator_revolver_flag_gates_borrowing():
    days = _days(3)
    cfg = SimulationConfig(
        initial_capital=100_000,
        allow_margin=True,
        allow_revolver=False,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            commission_per_share=0.0, min_commission=0.0, min_adv_dollars=0,
        ),
    )
    with pytest.raises(InsufficientCashError):
        AccountingBacktestEngine(cfg).run(
            weights_by_signal={days[0]: {"AAA": 1.2}},
            trading_days=days,
            bars_by_symbol={"AAA": _bars(days, [10.0] * 3)},
            instruments={"AAA": _equity("AAA")},
        )


def test_simulator_excess_futures_margin_is_used_for_variation_margin():
    days = _days(4)
    bars = {
        "ES": pd.DataFrame(
            {
                "close": [100.0, 100.0, 100.0, 30.0],
                "volume": [1_000_000] * 4,
                "dividend": [0.0] * 4,
                "split_factor": [1.0] * 4,
            },
            index=pd.DatetimeIndex(days),
        )
    }
    fut = Instrument(
        symbol="ES", asset_class=AssetClass.FUTURE, currency="USD",
        point_value=Decimal("50"), tick_size=Decimal("0.25"),
        initial_margin=Decimal("10000"), maintenance_margin=Decimal("9000"),
    )
    cfg = SimulationConfig(
        initial_capital=11_000,
        auto_repay_margin=False,
        allow_margin=True,
        allow_revolver=True,
        min_cash_pct=0.0,
        cash_sweep_enabled=False,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            futures_commission_per_contract=0.0, min_adv_dollars=0,
        ),
    )
    result = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"ES": 0.5}},
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"ES": fut},
    )
    # Day1: 1 contract opens; initial margin 10,000, operating cash 1,000.
    assert result.ledger.local_balance(
        "asset:futures_margin:ES", "USD", as_of=days[1].date()
    ) == Decimal("10000.00000000")
    # Day3: price 100 -> 30, loss = 50 * 70 = 3,500.  The 1,000 excess over maintenance
    # (10,000 - 9,000) is used first, then cash 1,000, then 1,500 revolver borrow.
    assert any(e["event"] == "futures_margin_vm_draw" and e["amount_local"] == pytest.approx(1000.0)
               for e in result.events)
    assert result.ledger.local_balance("asset:futures_margin:ES", "USD") == Decimal("9000.00000000")
    exp = result.exposure.iloc[-1]
    assert exp["margin_loan"] == pytest.approx(1500.0, abs=1.0)
    assert exp["operating_cash"] == pytest.approx(0.0, abs=0.01)
    assert result.final_trial_balance["balanced"] is True
    assert abs(result.ledger.equity_and_earnings()["accounting_identity_error"]) <= Decimal("0.0001")


def test_simulator_futures_margin_earns_no_interest():
    days = _days(3)
    bars = {
        "ES": pd.DataFrame(
            {
                "close": [100.0, 100.0, 100.0],
                "volume": [1_000_000] * 3,
                "dividend": [0.0] * 3,
                "split_factor": [1.0] * 3,
            },
            index=pd.DatetimeIndex(days),
        )
    }
    fut = Instrument(
        symbol="ES", asset_class=AssetClass.FUTURE, currency="USD",
        point_value=Decimal("50"), tick_size=Decimal("0.25"),
        initial_margin=Decimal("10000"), maintenance_margin=Decimal("9000"),
    )
    rates = pd.Series([0.05] * 3, index=days)
    cfg = SimulationConfig(
        initial_capital=10_000,
        auto_repay_margin=False,
        min_cash_pct=0.0,
        cash_sweep_enabled=True,
        execution=ExecutionConfig(
            auction_spread_bps=0, slippage_bps=0, impact_bps=0,
            futures_commission_per_contract=0.0, min_adv_dollars=0,
        ),
    )
    result = AccountingBacktestEngine(cfg).run(
        weights_by_signal={days[0]: {"ES": 0.5}},
        trading_days=days,
        bars_by_symbol=bars,
        instruments={"ES": fut},
        policy_rates={"USD": rates},
    )
    assert result.ledger.local_balance("asset:futures_margin:ES", "USD") == Decimal("10000.00000000")
    # Only the small residual operating/parked cash earned interest; at 5% the 10,000 held as
    # futures margin for two days would have earned ~2.78 more if it had been interest-bearing.
    assert 0 <= result.cost_totals["interest_income"] < 1.5
    assert result.final_trial_balance["balanced"] is True
