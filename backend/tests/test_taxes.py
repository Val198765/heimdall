import pandas as pd
import pytest

from app.analytics.taxes import TaxModel, compute_tax_summary
from app.engine.tax_lots import RealizedGain


def _rg(
    gain: float,
    term: str,
    wash_sale_disallowed: bool = False,
    disallowed_amount: float = 0.0,
    close: str | None = None,
):
    return RealizedGain(
        symbol="X",
        open_date=None,
        close_date=close if close is None else pd.Timestamp(close),
        quantity=1,
        proceeds=0.0,
        cost_basis=0.0,
        gain=gain,
        term=term,
        wash_sale_disallowed=wash_sale_disallowed,
        disallowed_amount=disallowed_amount,
    )


def test_short_and_long_term_taxed_at_their_own_rate():
    gains = [_rg(1000.0, "short"), _rg(1000.0, "long")]
    tm = TaxModel(short_term_rate=0.37, long_term_rate=0.20, dividend_rate=0.0)
    summary = compute_tax_summary(gains, 0.0, tm, starting_aum=100_000, ending_nav=102_000)

    assert summary["realized_short_term_gain"] == 1000.0
    assert summary["realized_long_term_gain"] == 1000.0
    assert summary["tax_owed"] == 1000.0 * 0.37 + 1000.0 * 0.20


def test_net_short_term_loss_offsets_net_long_term_gain():
    gains = [_rg(-500.0, "short"), _rg(2000.0, "long")]
    tm = TaxModel(short_term_rate=0.37, long_term_rate=0.20, dividend_rate=0.0)
    summary = compute_tax_summary(gains, 0.0, tm, starting_aum=100_000, ending_nav=101_500)

    # Short-term loss (500) offsets long-term gain dollar-for-dollar -> taxable long-term = 1500.
    assert summary["tax_owed"] == 1500.0 * 0.20


def test_net_long_term_loss_offsets_net_short_term_gain():
    gains = [_rg(3000.0, "short"), _rg(-1000.0, "long")]
    tm = TaxModel(short_term_rate=0.37, long_term_rate=0.20, dividend_rate=0.0)
    summary = compute_tax_summary(gains, 0.0, tm, starting_aum=100_000, ending_nav=102_000)

    assert summary["tax_owed"] == 2000.0 * 0.37


def test_all_loss_year_owes_zero_tax():
    gains = [_rg(-500.0, "short"), _rg(-1000.0, "long")]
    tm = TaxModel()
    summary = compute_tax_summary(gains, 0.0, tm, starting_aum=100_000, ending_nav=98_500)

    assert summary["tax_owed"] == 0.0


def test_wash_sale_disallowed_loss_excluded_from_netting():
    gains = [
        _rg(-500.0, "short", wash_sale_disallowed=True, disallowed_amount=500.0),
        _rg(2000.0, "long"),
    ]
    tm = TaxModel(short_term_rate=0.37, long_term_rate=0.20, dividend_rate=0.0, wash_sale_enabled=True)
    summary = compute_tax_summary(gains, 0.0, tm, starting_aum=100_000, ending_nav=101_500)

    # The disallowed loss must not offset the long-term gain.
    assert summary["realized_short_term_gain"] == 0.0
    assert summary["wash_sale_disallowed_total"] == 500.0
    assert summary["tax_owed"] == 2000.0 * 0.20


def test_dividend_income_taxed_at_dividend_rate():
    tm = TaxModel(short_term_rate=0.0, long_term_rate=0.0, dividend_rate=0.20)
    summary = compute_tax_summary([], 1000.0, tm, starting_aum=100_000, ending_nav=101_000)

    assert summary["tax_owed"] == 200.0


def test_additional_rate_stacks_on_every_bucket():
    gains = [_rg(1000.0, "short")]
    tm = TaxModel(short_term_rate=0.37, long_term_rate=0.20, dividend_rate=0.20, additional_rate=0.05)
    summary = compute_tax_summary(gains, 0.0, tm, starting_aum=100_000, ending_nav=101_000)

    assert summary["tax_owed"] == 1000.0 * (0.37 + 0.05)


def test_after_tax_return_reflects_tax_drag():
    gains = [_rg(1000.0, "short")]
    tm = TaxModel(short_term_rate=0.37, long_term_rate=0.20, dividend_rate=0.20)
    summary = compute_tax_summary(gains, 0.0, tm, starting_aum=100_000, ending_nav=101_000)

    tax_owed = summary["tax_owed"]
    assert summary["after_tax_nav"] == 101_000 - tax_owed
    assert summary["after_tax_return"] == (101_000 - tax_owed) / 100_000 - 1.0


def test_gains_net_per_calendar_year_not_across_years():
    """A +$1M 2024 and -$1M 2025 pair must NOT net to zero: the gain year pays tax, the loss
    year pays none (no carryforward) -- the pre-audit single-bucket netting hid this entirely."""
    gains = [
        _rg(1000.0, "short", close="2024-12-30"),
        _rg(-1000.0, "short", close="2025-12-30"),
    ]
    tm = TaxModel(short_term_rate=0.37, long_term_rate=0.20, dividend_rate=0.0)
    summary = compute_tax_summary(gains, 0.0, tm, starting_aum=100_000, ending_nav=101_000)

    assert summary["tax_owed"] == pytest.approx(1000.0 * 0.37)
    assert summary["realized_short_term_gain"] == 0.0  # aggregate net across years
    assert summary["tax_by_year"]["2024"] == pytest.approx(1000.0 * 0.37)
    assert summary["tax_by_year"]["2025"] == pytest.approx(0.0)


def test_cross_bucket_netting_happens_within_each_year():
    """A short-term loss in 2024 offsets a long-term gain in the SAME year, but a 2025
    short-term gain is not offset by the 2024 loss (no carry)."""
    gains = [
        _rg(-500.0, "short", close="2024-06-01"),
        _rg(2000.0, "long", close="2024-12-01"),
        _rg(1000.0, "short", close="2025-06-01"),
    ]
    tm = TaxModel(short_term_rate=0.37, long_term_rate=0.20, dividend_rate=0.0)
    summary = compute_tax_summary(gains, 0.0, tm, starting_aum=100_000, ending_nav=104_000)

    # 2024: -500 ST offsets 2000 LT -> taxable LT 1500 @ 20% = 300; 2025: 1000 ST @ 37% = 370.
    assert summary["tax_owed"] == pytest.approx(300.0 + 370.0)
