import pandas as pd

from app.core import risk_free_rates
from app.core.risk_free_rates import effective_risk_free_rate, load_daily_risk_free_rate


def test_load_daily_risk_free_rate_is_none_when_not_synced(tmp_path, monkeypatch):
    # Points RATE_PATH at an empty tmp dir -- the loader must degrade gracefully rather than
    # erroring when the parquet file doesn't exist, regardless of whether this repo's own
    # cache happens to be synced.
    monkeypatch.setattr(risk_free_rates, "RATE_PATH", tmp_path / "risk_free_rate_daily.parquet")
    assert load_daily_risk_free_rate() is None


def test_effective_risk_free_rate_falls_back_to_the_flat_setting(tmp_path, monkeypatch):
    monkeypatch.setattr(risk_free_rates, "RATE_PATH", tmp_path / "risk_free_rate_daily.parquet")
    assert effective_risk_free_rate(0.0321) == 0.0321


def test_effective_risk_free_rate_returns_historical_series_when_synced(tmp_path, monkeypatch):
    rate_path = tmp_path / "risk_free_rate_daily.parquet"
    dates = pd.date_range("2020-01-01", periods=5, freq="D")
    pd.DataFrame({"rate_pct": [1.0, 1.0, 1.0, 1.0, 1.0]}, index=dates).to_parquet(rate_path)
    monkeypatch.setattr(risk_free_rates, "RATE_PATH", rate_path)

    daily = load_daily_risk_free_rate()
    assert daily is not None
    assert daily.iloc[0] == 0.01  # annual decimal, not percent

    effective = effective_risk_free_rate(0.0321)
    assert isinstance(effective, pd.Series)
