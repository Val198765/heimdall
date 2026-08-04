import pytest

import pandas as pd

from app.engine.tax_lots import TaxLotTracker, apply_fund_level_wash_sales


def _d(s: str) -> pd.Timestamp:
    return pd.Timestamp(s)


def test_fifo_consumes_oldest_lot_first():
    t = TaxLotTracker()
    t.trade("AAPL", _d("2024-01-01"), 100, 10.0)  # lot 1: 100 @ $10
    t.trade("AAPL", _d("2024-02-01"), 100, 20.0)  # lot 2: 100 @ $20
    t.trade("AAPL", _d("2024-06-01"), -150, 25.0)  # sell 150 -> all of lot 1, half of lot 2

    assert len(t.realized) == 2
    first, second = t.realized
    assert first.quantity == 100 and first.cost_basis == 1000.0 and first.proceeds == 2500.0
    assert first.gain == 1500.0
    assert second.quantity == 50 and second.cost_basis == 1000.0 and second.proceeds == 1250.0
    assert second.gain == 250.0
    # 50 shares of lot 2 remain open.
    assert sum(lot.quantity for lot in t.lots["AAPL"]) == 50


def test_holding_period_classifies_short_vs_long_term():
    t = TaxLotTracker()
    t.trade("MSFT", _d("2023-01-01"), 10, 100.0)
    # Sold exactly 365 days later -> not yet long-term (requires > 365 days).
    t.trade("MSFT", _d("2024-01-01"), -10, 110.0)

    t2 = TaxLotTracker()
    t2.trade("MSFT", _d("2023-01-01"), 10, 100.0)
    t2.trade("MSFT", _d("2024-01-02"), -10, 110.0)

    assert t.realized[0].term == "short"
    assert t2.realized[0].term == "long"


def test_partial_close_and_reopen_creates_new_lot():
    t = TaxLotTracker()
    t.trade("SPY", _d("2024-01-01"), 100, 400.0)
    t.trade("SPY", _d("2024-03-01"), -100, 420.0)  # fully closes lot 1, realized gain
    t.trade("SPY", _d("2024-04-01"), 50, 410.0)  # opens a fresh lot

    assert len(t.realized) == 1
    assert t.realized[0].gain == 2000.0
    assert t.lots["SPY"][0].quantity == 50
    assert t.lots["SPY"][0].cost_basis_per_share == 410.0


def test_short_positions_are_not_lot_tracked():
    t = TaxLotTracker()
    t.trade("TSLA", _d("2024-01-01"), -50, 200.0)  # opening a short: no lots, no realization
    assert t.lots.get("TSLA", []) == []
    assert t.realized == []


def test_wash_sale_flags_loss_with_repurchase_within_window():
    t = TaxLotTracker()
    t.trade("NFLX", _d("2024-01-01"), 100, 500.0)
    t.trade("NFLX", _d("2024-02-01"), -100, 450.0)  # loss
    t.trade("NFLX", _d("2024-02-15"), 100, 460.0)  # repurchase within 30 days
    t.apply_wash_sale_rule()

    assert len(t.realized) == 1
    assert t.realized[0].wash_sale_disallowed is True
    assert t.realized[0].disallowed_amount == 5000.0


def test_wash_sale_not_flagged_outside_window():
    t = TaxLotTracker()
    t.trade("NFLX", _d("2024-01-01"), 100, 500.0)
    t.trade("NFLX", _d("2024-02-01"), -100, 450.0)  # loss
    t.trade("NFLX", _d("2024-04-01"), 100, 460.0)  # repurchase well outside 30 days
    t.apply_wash_sale_rule()

    assert t.realized[0].wash_sale_disallowed is False


def test_wash_sale_does_not_self_flag_a_simple_short_term_loss():
    """A lot's own opening purchase must not count as its own "replacement buy" -- otherwise
    every short-term loss would trivially disallow itself."""
    t = TaxLotTracker()
    t.trade("GME", _d("2024-01-01"), 100, 20.0)
    t.trade("GME", _d("2024-01-10"), -100, 15.0)  # loss, no other purchase anywhere
    t.apply_wash_sale_rule()

    assert t.realized[0].wash_sale_disallowed is False


def test_short_flip_then_cover_realizes_short_gain_and_opens_excess_long_lot():
    """Regression test: a buy that flips a short position back through zero must only open a
    new long lot for the excess beyond flat, not the full delta -- and a buy that covers a
    short now realizes the short's gain (sale proceeds at open minus cover cost, always
    short-term), which the pre-audit tracker silently skipped."""
    t = TaxLotTracker()
    t.trade("XYZ", _d("2024-01-01"), 100, 10.0)  # open long: 100 @ $10
    t.trade("XYZ", _d("2024-02-01"), -150, 12.0)  # sell 150: closes the 100 long (realized gain), opens -50 short
    assert len(t.realized) == 1
    assert t.realized[0].gain == 200.0  # 100 * (12 - 10)
    assert t.realized[0].position_side == "long"
    assert sum(lot.quantity for lot in t.lots.get("XYZ", [])) == 0
    assert t.short_lots["XYZ"][0].quantity == 50
    assert t.short_lots["XYZ"][0].sale_price_per_share == 12.0

    t.trade("XYZ", _d("2024-03-01"), 80, 11.0)  # covers the 50 short, opens a new 30-share long lot
    assert len(t.realized) == 2
    short_gain = t.realized[1]
    assert short_gain.position_side == "short"
    assert short_gain.term == "short"
    assert short_gain.quantity == 50
    assert short_gain.proceeds == 600.0  # 50 @ $12 sale proceeds
    assert short_gain.cost_basis == 550.0  # 50 @ $11 cover cost
    assert short_gain.gain == 50.0
    remaining_lots = t.lots["XYZ"]
    assert len(remaining_lots) == 1
    assert remaining_lots[0].quantity == 30
    assert remaining_lots[0].cost_basis_per_share == 11.0
    assert remaining_lots[0].open_date == _d("2024-03-01")

    # A pure short-cover (no flip) realizes the short gain and opens no long lot.
    t2 = TaxLotTracker()
    t2.trade("ABC", _d("2024-01-01"), -50, 20.0)  # open short
    t2.trade("ABC", _d("2024-01-10"), 50, 18.0)  # cover exactly flat
    assert t2.lots.get("ABC", []) == []
    assert len(t2.realized) == 1
    assert t2.realized[0].gain == 100.0  # 50 * (20 - 18)
    assert t2.realized[0].position_side == "short"


def test_wash_sale_disallowance_prorates_to_replacement_quantity():
    """26 U.S.C. §1091 disallows a loss only to the extent of replacement shares: a 10-share
    repurchase against a 100-share loss disallows 10% of the loss, not all of it."""
    t = TaxLotTracker()
    t.trade("NFLX", _d("2024-01-01"), 100, 500.0)
    t.trade("NFLX", _d("2024-02-01"), -100, 450.0)  # loss: -$5,000 on 100 shares
    t.trade("NFLX", _d("2024-02-15"), 10, 460.0)  # repurchase only 10 of the 100 sold
    t.apply_wash_sale_rule()

    assert t.realized[0].wash_sale_disallowed is True
    assert t.realized[0].disallowed_amount == pytest.approx(500.0)  # 10% of the loss


def test_wash_sale_partial_quantity_leaves_rest_of_loss_deductible():
    t = TaxLotTracker()
    t.trade("NFLX", _d("2024-01-01"), 100, 500.0)
    t.trade("NFLX", _d("2024-02-01"), -100, 450.0)  # loss -$5,000
    t.trade("NFLX", _d("2024-02-10"), 50, 460.0)  # half-quantity replacement
    t.apply_wash_sale_rule()

    assert t.realized[0].wash_sale_disallowed is True
    assert t.realized[0].disallowed_amount == pytest.approx(2500.0)  # 50%


def test_short_loss_wash_sale_against_short_reopen():
    """A loss on covering a short is disallowed if a same-symbol short is re-opened within the
    30-day window -- the short-side mirror of the long-side rule."""
    t = TaxLotTracker()
    t.trade("TSLA", _d("2024-01-01"), -50, 200.0)  # short at $200
    t.trade("TSLA", _d("2024-02-01"), 50, 210.0)  # cover at $210 -> loss 50 * (200 - 210) = -$500
    t.trade("TSLA", _d("2024-02-10"), -50, 205.0)  # re-open short within 30 days
    t.apply_wash_sale_rule()

    loss = t.realized[0]
    assert loss.position_side == "short"
    assert loss.gain == -500.0
    assert loss.wash_sale_disallowed is True
    assert loss.disallowed_amount == pytest.approx(500.0)


def test_short_loss_not_washed_by_a_long_repurchase():
    """Position side matters: a short-cover loss is only washed by a short *re-open*, not by a
    long repurchase of the same symbol (they're different positions to the wash rule)."""
    t = TaxLotTracker()
    t.trade("TSLA", _d("2024-01-01"), -50, 200.0)  # short
    t.trade("TSLA", _d("2024-02-01"), 50, 210.0)  # cover -> loss
    t.trade("TSLA", _d("2024-02-10"), 50, 205.0)  # long repurchase (different side)
    t.apply_wash_sale_rule()

    assert t.realized[0].wash_sale_disallowed is False


def test_exact_one_year_anniversary_sale_is_short_term_even_across_a_leap_day():
    """Regression test: a sale exactly on the one-year anniversary must be short-term even when
    a Feb 29 falls inside the holding period (366 raw calendar days, but still not "more than
    one year" by the calendar-anniversary rule)."""
    t = TaxLotTracker()
    t.trade("LEAP", _d("2023-03-01"), 10, 100.0)
    t.trade("LEAP", _d("2024-03-01"), -10, 110.0)  # exactly one year later, spans 2024-02-29
    assert t.realized[0].term == "short"

    t2 = TaxLotTracker()
    t2.trade("LEAP", _d("2023-03-01"), 10, 100.0)
    t2.trade("LEAP", _d("2024-03-02"), -10, 110.0)  # one day past the anniversary
    assert t2.realized[0].term == "long"


def test_gains_are_not_wash_sale_candidates():
    t = TaxLotTracker()
    t.trade("AMD", _d("2024-01-01"), 100, 50.0)
    t.trade("AMD", _d("2024-02-01"), -100, 60.0)  # gain
    t.trade("AMD", _d("2024-02-10"), 100, 61.0)
    t.apply_wash_sale_rule()

    assert t.realized[0].gain > 0
    assert t.realized[0].wash_sale_disallowed is False


def test_fund_level_wash_sales_catches_cross_sleeve_repurchase():
    """Wash rules are taxpayer-level: a loss realized in sleeve A with a same-symbol repurchase
    in sleeve B within 30 days is a wash -- per-sleeve trackers can't see that, the fund-level
    re-run must."""
    # Sleeve A's tracker: loss, no repurchase inside A -> not flagged per-sleeve.
    a = TaxLotTracker()
    a.trade("NFLX", _d("2024-01-01"), 100, 500.0)
    a.trade("NFLX", _d("2024-02-01"), -100, 450.0)  # loss -5000
    a.apply_wash_sale_rule()
    assert a.realized[0].wash_sale_disallowed is False

    # Sleeve B buys the same symbol 14 days later.
    b = TaxLotTracker()
    b.trade("NFLX", _d("2024-02-15"), 50, 460.0)
    b.apply_wash_sale_rule()

    # Fund-level re-run over both streams: the loss is now washed (50/100 = 50% disallowed).
    fund_gains = list(a.realized) + list(b.realized)
    fund_purchases = (
        [{"symbol": s, "date": str(pd.Timestamp(d).date()), "quantity": q, "id": i, "side": "long"}
         for s, d, q, i in a._purchases]
        + [{"symbol": s, "date": str(pd.Timestamp(d).date()), "quantity": q, "id": i, "side": "long"}
           for s, d, q, i in b._purchases]
    )
    apply_fund_level_wash_sales(fund_gains, fund_purchases)

    loss = fund_gains[0]
    assert loss.wash_sale_disallowed is True
    assert loss.disallowed_amount == pytest.approx(2500.0)  # 50 of 100 shares replaced


def test_fund_level_wash_sales_does_not_self_flag_own_opening_purchase():
    """The lot's own opening purchase must still be excluded at the fund level (by purchase id),
    even when another sleeve's purchase shares its date."""
    a = TaxLotTracker()
    a.trade("GME", _d("2024-01-01"), 100, 20.0)
    a.trade("GME", _d("2024-01-10"), -100, 15.0)  # loss, no other purchase
    a.apply_wash_sale_rule()

    b = TaxLotTracker()
    b.trade("GME", _d("2024-01-01"), 50, 21.0)  # same-day purchase in another sleeve

    fund_gains = list(a.realized) + list(b.realized)
    fund_purchases = (
        [{"symbol": s, "date": str(pd.Timestamp(d).date()), "quantity": q, "id": i, "side": "long"}
         for s, d, q, i in a._purchases]
        + [{"symbol": s, "date": str(pd.Timestamp(d).date()), "quantity": q, "id": i, "side": "long"}
           for s, d, q, i in b._purchases]
    )
    apply_fund_level_wash_sales(fund_gains, fund_purchases)

    loss = fund_gains[0]
    assert loss.gain == pytest.approx(-500.0)  # 100 shares x (15 - 20)
    assert loss.wash_sale_disallowed is True  # sleeve B's same-day buy IS a replacement
    assert loss.disallowed_amount == pytest.approx(250.0)  # 50 of 100 shares replaced
