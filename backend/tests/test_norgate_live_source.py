"""In-memory Norgate live source tests (no NDU required, no persistence)."""

from __future__ import annotations

import sys
import types
from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

from app.accounting.instruments import AssetClass
from app.data.norgate_live_source import NorgateLiveSource, infer_split_factors


def _install_fake_norgate(monkeypatch, *, raw_prices=None, cap_prices=None):
    pkg = types.ModuleType("norgatedata")
    helper = types.ModuleType("norgatedata.norgatehelper")
    helper.norgate_web_api_base_url = "http://localhost:38889/api/v1/"

    class Adj:
        NONE = "NONE"
        CAPITAL = "CAPITAL"

    pkg.StockPriceAdjustmentType = Adj
    pkg.norgatehelper = helper

    def price_timeseries(symbol, stock_price_adjustment_setting=None, start_date=None,
                         end_date=None, timeseriesformat="pandas-dataframe", **kw):
        if symbol not in ("AAA", "FUT", "BAD"):
            return pd.DataFrame()
        if stock_price_adjustment_setting == Adj.CAPITAL:
            return cap_prices.copy()
        return raw_prices.copy()

    pkg.price_timeseries = price_timeseries
    pkg.status = lambda: True
    pkg.databases = lambda: ["US Equities", "CA Equities", "Futures"]
    pkg.watchlists = lambda: ["S&P/TSX Composite Current & Past"]
    pkg.futures_market_symbols = lambda: ["ES"]
    pkg.futures_market_session_symbols = lambda: ["ES"]
    pkg.watchlist_symbols = lambda name: ["AAA", "BBB"]
    pkg.database_symbols = lambda name: ["AAA", "BBB"]

    membership = pd.DataFrame(
        {"Index Constituent": [1, 1, 0, 1]},
        index=pd.to_datetime(["2025-01-02", "2025-01-03", "2025-01-06", "2025-01-07"]),
    )
    pkg.index_constituent_timeseries = lambda *a, **k: membership.copy()

    def base_type(sym):
        return "Futures" if sym == "FUT" else "Equity"

    pkg.base_type = base_type
    pkg.currency = lambda sym: "USD"
    pkg.exchange_name = lambda sym: "TSX" if sym != "FUT" else "CME"
    pkg.security_name = lambda sym: f"{sym} name"
    pkg.domicile = lambda sym: "CA"
    pkg.point_value = lambda sym: 50.0
    pkg.tick_size = lambda sym: 0.25
    pkg.margin = lambda sym: 12000.0
    pkg.futures_market_symbol = lambda sym: "ES"
    pkg.futures_market_session_symbol = lambda sym: "ES"
    pkg.first_notice_date = lambda sym: "2025-03-21"

    monkeypatch.setitem(sys.modules, "norgatedata", pkg)
    monkeypatch.setitem(sys.modules, "norgatedata.norgatehelper", helper)
    return pkg


def test_infer_split_factors_from_raw_and_adjusted_close():
    raw = pd.Series([100.0, 100.0, 50.0, 50.0])
    adj = pd.Series([50.0, 50.0, 50.0, 50.0])
    factors = infer_split_factors(raw, adj)
    assert factors.tolist() == [1.0, 1.0, 2.0, 1.0]


def test_fetch_bars_raw_dividends_and_split_factor(monkeypatch, tmp_path):
    days = pd.to_datetime(["2025-01-02", "2025-01-03", "2025-01-06", "2025-01-07"])
    raw = pd.DataFrame(
        {
            "Open": [100.0, 100.0, 50.0, 50.0],
            "High": [100.0, 100.0, 50.0, 50.0],
            "Low": [100.0, 100.0, 50.0, 50.0],
            "Close": [100.0, 100.0, 50.0, 50.0],
            "Volume": [1e6] * 4,
            "Dividend": [0.0, 0.5, 0.0, 0.0],
        },
        index=days,
    )
    cap = raw.copy()
    cap["Close"] = [50.0, 50.0, 50.0, 50.0]
    _install_fake_norgate(monkeypatch, raw_prices=raw, cap_prices=cap)
    src = NorgateLiveSource(max_workers=2)
    monkeypatch.chdir(tmp_path)  # prove no market-data files are written
    out = src.load_bars_bulk(["AAA"], date(2025, 1, 2), date(2025, 1, 7))
    assert list(out) == ["AAA"]
    bars = out["AAA"]
    assert bars["close"].iloc[-1] == 50.0
    assert bars["volume"].iloc[0] == 1_000_000
    assert bars["dividend"].iloc[1] == 0.5
    assert bars["split_factor"].iloc[2] == 2.0
    assert list(tmp_path.iterdir()) == []


def test_fetch_instrument_maps_futures_metadata(monkeypatch):
    _install_fake_norgate(
        monkeypatch,
        raw_prices=pd.DataFrame(),
        cap_prices=pd.DataFrame(),
    )
    src = NorgateLiveSource(max_workers=1)
    fut = src.fetch_instrument("FUT")
    assert fut.asset_class == AssetClass.FUTURE
    assert fut.currency == "USD"
    assert fut.point_value == Decimal("50.0")
    assert fut.tick_size == Decimal("0.25")
    assert fut.initial_margin == Decimal("12000.0")
    assert fut.futures_market == "ES"
    eq = src.fetch_instrument("AAA")
    assert eq.asset_class == AssetClass.EQUITY
    assert eq.exchange == "TSX"


def test_load_index_membership_point_in_time(monkeypatch):
    _install_fake_norgate(monkeypatch, raw_prices=pd.DataFrame(), cap_prices=pd.DataFrame())
    src = NorgateLiveSource(max_workers=2)
    membership = src.load_index_membership(
        "S&P/TSX Composite", ["AAA", "BBB", "NOT_IN_ROSTER"],
        date(2025, 1, 2), date(2025, 1, 7),
    )
    assert membership[date(2025, 1, 2)] == {"AAA", "BBB"}
    assert membership[date(2025, 1, 6)] == set()
    assert membership[date(2025, 1, 7)] == {"AAA", "BBB"}


def test_probe_capabilities_reports_subscription_surface(monkeypatch):
    _install_fake_norgate(monkeypatch, raw_prices=pd.DataFrame(), cap_prices=pd.DataFrame())
    src = NorgateLiveSource(max_workers=1)
    caps = src.probe_capabilities()
    assert caps["connected"] is True
    assert "Futures" in caps["databases"]
    assert caps["watchlists"] == ["S&P/TSX Composite Current & Past"]
    assert caps["futures_market_symbols"] == ["ES"]
    assert caps["errors"] == []


def test_fetch_instrument_strict_unknown_and_continuous(monkeypatch):
    _install_fake_norgate(monkeypatch, raw_prices=pd.DataFrame(), cap_prices=pd.DataFrame())
    src = NorgateLiveSource(max_workers=1)
    import sys
    fake = sys.modules["norgatedata"]

    def fake_base_type(sym):
        if sym == "MISSING":
            raise ValueError("not found")
        if sym.startswith("&"):
            return "Futures Market"
        if sym == "RY.ca":
            return "Stock Market"
        return "Economic"

    fake.base_type = fake_base_type
    with pytest.raises(ValueError, match="unknown Norgate symbol"):
        src.fetch_instrument("MISSING")
    fake.base_type = fake_base_type
    cont = src.fetch_instrument("&ES")
    assert cont.asset_class == AssetClass.FUTURE
    assert cont.is_continuous is True
    eq = src.fetch_instrument("RY.ca")
    assert eq.asset_class == AssetClass.EQUITY
    with pytest.raises(ValueError, match="unsupported Norgate instrument type"):
        src.fetch_instrument("BADTYPE")


def test_index_roster_filters_index_and_indicator_tickers(monkeypatch):
    _install_fake_norgate(monkeypatch, raw_prices=pd.DataFrame(), cap_prices=pd.DataFrame())
    import sys
    fake = sys.modules["norgatedata"]
    fake.watchlist_symbols = lambda name: ["$SPTSX60.ca", "#BREADTH", "%IRX", "&ES", "RY.ca", "BMO.ca"]
    src = NorgateLiveSource(max_workers=1)
    assert src.index_roster("S&P TSX 60") == ["RY.ca", "BMO.ca"]
