import pytest

from app.engine.exposure import investable_fraction, scale_target_weights, scale_to_investable_fraction


def test_investable_fraction_uses_leverage_cap_alone_when_no_cash_floor_set():
    assert investable_fraction(min_cash_pct=0.0, max_gross_leverage=2.0) == pytest.approx(2.0)
    assert investable_fraction(min_cash_pct=0.0, max_gross_leverage=1.0) == pytest.approx(1.0)


def test_investable_fraction_tightens_when_cash_floor_binds():
    # A 20% cash floor is tighter than a 1.0x leverage cap -- the floor wins.
    assert investable_fraction(min_cash_pct=0.2, max_gross_leverage=1.0) == pytest.approx(0.8)


def test_investable_fraction_leverage_cap_still_wins_when_looser_than_cash_floor():
    # A 20% cash floor (0.8 investable) is looser than a 0.5x leverage cap -- the cap wins.
    assert investable_fraction(min_cash_pct=0.2, max_gross_leverage=0.5) == pytest.approx(0.5)


def test_investable_fraction_never_negative():
    assert investable_fraction(min_cash_pct=1.5, max_gross_leverage=1.0) == pytest.approx(0.0)


def test_scale_to_investable_fraction_is_noop_under_cap():
    weights = {"AAA": 0.3, "BBB": 0.3}
    assert scale_to_investable_fraction(weights, min_cash_pct=0.0, max_gross_leverage=1.0) == 1.0


def test_scale_to_investable_fraction_scales_down_over_cap():
    weights = {"AAA": 0.6, "BBB": 0.6}  # gross 1.2
    scale = scale_to_investable_fraction(weights, min_cash_pct=0.0, max_gross_leverage=1.0)
    assert scale == pytest.approx(1.0 / 1.2)


def test_scale_to_investable_fraction_handles_zero_gross():
    assert scale_to_investable_fraction({}, min_cash_pct=0.1, max_gross_leverage=1.0) == 1.0


def test_scale_target_weights_independent_cash_floor_allows_leverage():
    # Unlevered 100% target reserves the 2% cash floor out of own capital -> 98% gross.
    w = scale_target_weights({"AAA": 1.0}, min_cash_pct=0.02, max_gross_leverage=5.0)
    assert abs(sum(abs(v) for v in w.values()) - 0.98) < 1e-12
    # Levered request within the leverage cap is not reduced to 98%.
    w2 = scale_target_weights({"AAA": 2.0}, min_cash_pct=0.02, max_gross_leverage=2.0)
    assert abs(sum(abs(v) for v in w2.values()) - 2.0) < 1e-12
    # Above leverage cap scales down to the cap; >1 cap with 2% floor still levered.
    w3 = scale_target_weights({"AAA": 3.0}, min_cash_pct=0.02, max_gross_leverage=2.0)
    assert abs(sum(abs(v) for v in w3.values()) - 2.0) < 1e-12
    # Cap <= 1 still caps at 1 - min_cash.
    w4 = scale_target_weights({"AAA": 2.0}, min_cash_pct=0.02, max_gross_leverage=1.0)
    assert abs(sum(abs(v) for v in w4.values()) - 0.98) < 1e-12
    # Below-cap unlevered weights are not scaled up.
    w5 = scale_target_weights({"AAA": 0.5}, min_cash_pct=0.02, max_gross_leverage=5.0)
    assert abs(sum(abs(v) for v in w5.values()) - 0.5) < 1e-12
