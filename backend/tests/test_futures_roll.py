"""Continuous-futures alias roll resolution tests (roll config: contract offset & days before)."""

from __future__ import annotations

from decimal import Decimal

import pandas as pd

from app.accounting.execution import ExecutionConfig
from app.accounting.instruments import AssetClass, Instrument
from app.accounting.service import AccountingBacktestRequestData, run_accounting_backtest

DAYS = list(pd.bdate_range("2025-03-10", periods=9))


def _bar_frame(closes):
    df = pd.DataFrame(
        {
            "open": closes, "high": closes, "low": closes, "close": closes,
            "volume": [1_000_000.0] * len(closes), "dividend": [0.0] * len(closes),
            "split_factor": [1.0] * len(closes),
        },
        index=pd.DatetimeIndex(DAYS),
    )
    for col in ("open", "high", "low", "close"):
        df[f"adj_{col}"] = df[col]
    return df


class FakeFuturesSource:
    def load_bars_bulk(self, symbols, start, end, progress_cb=None, log=None):
        out = {}
        for s in symbols:
            if s == "&ES":
                out[s] = _bar_frame([100.0] * len(DAYS))
            elif s == "ES-2025H":
                out[s] = _bar_frame([100.0] * len(DAYS))
            elif s == "ES-2025M":
                out[s] = _bar_frame([101.0] * len(DAYS))
            elif s == "ES-2025U":
                out[s] = _bar_frame([102.0] * len(DAYS))
        return out

    def load_instruments_bulk(self, symbols, log=None, minimal=False, progress_cb=None):
        out = {}
        for s in symbols:
            if s == "&ES":
                out[s] = Instrument(
                    symbol=s, asset_class=AssetClass.FUTURE, currency="USD", exchange="CME",
                    point_value=Decimal("50"), tick_size=Decimal("0.25"),
                    initial_margin=Decimal("1000"), maintenance_margin=Decimal("900"),
                    futures_market="ES", futures_session="ES", is_continuous=True,
                )
            elif s.startswith("ES-"):
                out[s] = Instrument(
                    symbol=s, asset_class=AssetClass.FUTURE, currency="USD", exchange="CME",
                    point_value=Decimal("50"), tick_size=Decimal("0.25"),
                    initial_margin=Decimal("1000"), maintenance_margin=Decimal("900"),
                    futures_market="ES", futures_session="ES", last_trade_date=None,
                )
        return out

    def list_futures_contracts(self, market):
        assert market == "ES"
        return ["ES-2025H", "ES-2025M", "ES-2025U"]

    def load_fx_series(self, pairs, start, end):
        return {}


CODE = 'def on_rebalance(snapshot):\n    return {"&ES": 0.01}\n'


def _request(**kwargs):
    base = dict(
        code=CODE, symbols=["&ES"], start=DAYS[0].date(), end=DAYS[-1].date(),
        base_currency="USD", initial_capital=1_000_000.0,
        execution=ExecutionConfig(
            auction_spread_bps=1, slippage_bps=1, impact_bps=0, min_adv_dollars=0,
            futures_commission_per_contract=2.0,
        ),
        futures_roll_days_before_expiry=5,
    )
    base.update(kwargs)
    return AccountingBacktestRequestData(**base)


def test_continuous_futures_alias_rolls_from_front_to_next_contract():
    res = run_accounting_backtest(_request(futures_contract_offset=0), source=FakeFuturesSource())
    assert res.final_trial_balance["balanced"] is True
    roll_events = [e for e in res.events if e["event"] == "futures_roll"]
    assert len(roll_events) == 1
    ev = roll_events[0]
    # Third-Friday expiry 2025-03-21 minus 5 calendar days = 2025-03-16 -> roll on Monday 03-17.
    assert ev["date"] == "2025-03-17"
    assert ev["from"] == "ES-2025H" and ev["to"] == "ES-2025M"
    assert ev["contracts"] == 2.0
    reasons = [f.order_reason for f in res.fills]
    assert "futures_roll_close" in reasons and "futures_roll_open" in reasons
    # Front contract traded before roll, deferred contract held after roll.
    held = res.holdings_history[res.holdings_history["date"] == DAYS[1].date().isoformat()]
    assert set(held["symbol"]) == {"ES-2025H"}
    held_after = res.holdings_history[res.holdings_history["date"] == DAYS[-1].date().isoformat()]
    assert set(held_after["symbol"]) == {"ES-2025M"}
    assert "futures_rolls" in res.diagnostics
    assert res.diagnostics["futures_rolls"]["&ES"]["rolls"][0]["date"] == "2025-03-17"
    # Roll commissions: close 2 + open 2 contracts at 2.0 each.
    assert res.cost_totals["commissions"] >= 8.0
    # Per-contract margin subaccounts: old contract released, new contract funded via transfer.
    assert abs(res.ledger.local_balance("asset:futures_margin:ES-2025H", "USD")) <= Decimal("0.0001")
    assert res.ledger.local_balance("asset:futures_margin:ES-2025M", "USD") == Decimal("2000.00000000")
    assert any(e["event"] == "futures_margin_transfer" for e in res.events)
    assert any(e["event"] == "futures_margin_posting" for e in res.events)


def test_contract_offset_selects_longer_dated_futures():
    res = run_accounting_backtest(_request(futures_contract_offset=1), source=FakeFuturesSource())
    assert res.final_trial_balance["balanced"] is True
    # Offset 1 picks the second eligible contract (M) from the very first entry; no roll in window.
    assert res.fills[0].symbol == "ES-2025M"
    assert not any(e["event"] == "futures_roll" for e in res.events)
    assert res.diagnostics["futures_rolls"]["&ES"]["contract_offset"] == 1
