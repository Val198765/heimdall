from app.core.risk_free_rates import effective_risk_free_rate, load_daily_risk_free_rate


def test_load_daily_risk_free_rate_is_none_when_not_synced():
    # This repo's test environment never runs scripts/sync_risk_free_rates.py -- the loader
    # must degrade gracefully rather than erroring when the parquet file doesn't exist.
    assert load_daily_risk_free_rate() is None


def test_effective_risk_free_rate_falls_back_to_the_flat_setting():
    assert effective_risk_free_rate(0.0321) == 0.0321
