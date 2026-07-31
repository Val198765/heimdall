import numpy as np
import pandas as pd
import pytest

from app.engine.weighting import solve_sleeve_weights


def _synthetic_treynor_black_inputs():
    """Controlled (not deterministic-fake-feed) synthetic data: a market factor plus one sleeve
    that *is* the market (zero alpha, zero residual noise -- the "beta" sleeve) and one sleeve
    with genuine idiosyncratic noise and a real positive alpha (the "active" sleeve). Real
    Gaussian noise (fixed seed) so the active sleeve's residual variance is meaningfully nonzero,
    unlike the project's deterministic FakeFeed -- needed to actually exercise the
    tracking-error constraint rather than have it trivially satisfied at any weight."""
    rng = np.random.default_rng(7)
    n = 500
    market = pd.Series(rng.normal(0.0005, 0.01, n))
    noise = pd.Series(rng.normal(0.0, 0.01, n))
    beta_sleeve = market.copy()  # literally the market factor: alpha=0, residual=0
    active_sleeve = 0.0003 + 0.3 * market + noise  # real alpha + real idiosyncratic risk

    returns_frame = pd.DataFrame({"BETA": beta_sleeve, "ACTIVE": active_sleeve})
    factor_returns = pd.DataFrame({"market": market})
    bounds = {"BETA": (0.0, 1.0), "ACTIVE": (0.0, 1.0)}
    return returns_frame, factor_returns, bounds


def test_treynor_black_beta_sleeve_weight_is_core_allocation_not_solver_artifact():
    returns_frame, factor_returns, bounds = _synthetic_treynor_black_inputs()

    tight = solve_sleeve_weights(
        "treynor_black", pd.Series(dtype=float), pd.DataFrame(), pd.DataFrame(), returns_frame,
        bounds, max_gross_leverage=1.0, target_tracking_error=0.02,
        factor_returns=factor_returns, beta_sleeve_names=frozenset({"BETA"}),
    )
    loose = solve_sleeve_weights(
        "treynor_black", pd.Series(dtype=float), pd.DataFrame(), pd.DataFrame(), returns_frame,
        bounds, max_gross_leverage=1.0, target_tracking_error=0.50,
        factor_returns=factor_returns, beta_sleeve_names=frozenset({"BETA"}),
    )

    # The reported bug: BETA's weight used to be a meaningless artifact of the bounds-midpoint
    # starting guess, identical (0.5) regardless of the tracking-error budget. Excluding it from
    # the active solve means its weight is now whatever the core allocation implies, which is
    # free to (and, with a real active alpha/beta, does) differ across budgets.
    assert tight["BETA"] != pytest.approx(0.5)
    assert loose["BETA"] != pytest.approx(0.5)

    # The active sleeve must be genuinely constrained by the tracking-error budget -- a tight
    # budget should allow meaningfully less active weight than a loose one.
    assert tight["ACTIVE"] < loose["ACTIVE"]


def test_treynor_black_without_beta_tag_solves_every_sleeve_as_active():
    returns_frame, factor_returns, bounds = _synthetic_treynor_black_inputs()

    weights = solve_sleeve_weights(
        "treynor_black", pd.Series(dtype=float), pd.DataFrame(), pd.DataFrame(), returns_frame,
        bounds, max_gross_leverage=1.0, target_tracking_error=0.10,
        factor_returns=factor_returns, beta_sleeve_names=frozenset(),
    )
    assert set(weights.index) == {"BETA", "ACTIVE"}


def test_treynor_black_requires_at_least_one_non_beta_sleeve():
    returns_frame, factor_returns, bounds = _synthetic_treynor_black_inputs()
    bounds_beta_only = {"BETA": bounds["BETA"]}
    returns_frame_beta_only = returns_frame[["BETA"]]

    with pytest.raises(Exception):
        solve_sleeve_weights(
            "treynor_black", pd.Series(dtype=float), pd.DataFrame(), pd.DataFrame(),
            returns_frame_beta_only, bounds_beta_only, max_gross_leverage=1.0,
            target_tracking_error=0.10, factor_returns=factor_returns,
            beta_sleeve_names=frozenset({"BETA"}),
        )
