"""Research service + notebook executor/store tests with a fake norgatedata module."""

from __future__ import annotations

import sys
import types
from datetime import date

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.core import notebook_store
from app.data.norgate_live_source import NorgateLiveSource
from app.research.notebook import NotebookExecutor
from app.research.service import ResearchService

_DAYS = pd.bdate_range("2024-12-02", periods=120)


def _membership_for(symbol):
    """RY always member; BMO leaves after 2025-01-03; CNR joins 2025-01-06."""
    flags = []
    for ts in _DAYS:
        if symbol == "RY.ca":
            flags.append(1)
        elif symbol == "BMO.ca":
            flags.append(1 if ts <= pd.Timestamp("2025-01-03") else 0)
        elif symbol == "CNR.ca":
            flags.append(1 if ts >= pd.Timestamp("2025-01-06") else 0)
        else:
            flags.append(0)
    return pd.DataFrame({"Index Constituent": flags}, index=_DAYS)


def _install_fake(monkeypatch):
    pkg = types.ModuleType("norgatedata")
    helper = types.ModuleType("norgatedata.norgatehelper")
    helper.norgate_web_api_base_url = "http://localhost:38889/api/v1/"

    class Adj:
        NONE = "NONE"
        CAPITAL = "CAPITAL"

    pkg.StockPriceAdjustmentType = Adj
    pkg.norgatehelper = helper
    pkg.status = lambda: True
    pkg.databases = lambda: ["CA Equities", "CA Equities Delisted", "Futures", "Forex Spot", "Economic"]
    pkg.database = lambda db: {
        "CA Equities": [
            {"symbol": "RY.ca", "assetid": 1, "securityname": "Royal Bank of Canada"},
            {"symbol": "BMO.ca", "assetid": 2, "securityname": "Bank of Montreal"},
            {"symbol": "CNR.ca", "assetid": 3, "securityname": "Canadian National Railway"},
        ],
        "CA Equities Delisted": [
            {"symbol": "ACO.Y-202512.ca", "assetid": 4, "securityname": "ATCO Ltd"},
        ],
        "Futures": [{"symbol": "ES-2026H", "assetid": 5, "securityname": "E-mini S&P 500"}],
        "Forex Spot": [{"symbol": "CADUSD", "assetid": 6, "securityname": "CAD/USD"}],
        "Economic": [{"symbol": "%CACRT", "assetid": 7, "securityname": "BoC Cash Rate"}],
    }.get(db, [])
    pkg.watchlists = lambda: [
        "S&P TSX 60 Current & Past", "S&P TSX 60",
        "S&P TSX Composite Current & Past", "S&P TSX Composite",
    ]
    pkg.watchlist = lambda name: [
        {"symbol": "$SPTSX60.ca", "assetid": 1, "securityname": "Index"},
        {"symbol": "RY.ca", "assetid": 1, "securityname": "Royal Bank of Canada"},
        {"symbol": "CNR.ca", "assetid": 3, "securityname": "Canadian National Railway"},
    ]
    pkg.watchlist_symbols = lambda name: [
        "$SPTSX60.ca", "RY.ca", "BMO.ca", "CNR.ca",
    ]
    pkg.index_constituent_timeseries = lambda sym, index, start_date=None, end_date=None, **k: (
        _membership_for(sym).loc[
            (lambda df: (df.index >= pd.Timestamp(start_date)) & (df.index <= pd.Timestamp(end_date)))(
                _membership_for(sym)
            )
        ]
    )
    pkg.base_type = lambda sym: (
        "Futures Market" if sym.startswith(("ES", "&")) else
        "Foreign Exchange Market" if sym in ("CADUSD", "USDCAD") else "Stock Market"
    )
    pkg.currency = lambda sym: "CAD" if sym.endswith(".ca") else "USD"
    pkg.exchange_name = lambda sym: "TSX" if sym.endswith(".ca") else "CME"
    pkg.security_name = lambda sym: f"{sym} name"
    pkg.domicile = lambda sym: "Canada"
    pkg.point_value = lambda sym: 50.0
    pkg.tick_size = lambda sym: 0.25 if sym.startswith("ES") else 0.01
    pkg.margin = lambda sym: 16060.0
    pkg.futures_market_symbol = lambda sym: "ES"
    pkg.futures_market_session_symbol = lambda sym: "ES"
    pkg.first_notice_date = lambda sym: None

    def price_timeseries(symbol, stock_price_adjustment_setting=None, start_date=None,
                         end_date=None, timeseriesformat="pandas-dataframe", **kw):
        if symbol not in ("RY.ca", "CADUSD", "%CACRT"):
            return pd.DataFrame()
        n = len(_DAYS)
        if symbol == "RY.ca":
            if stock_price_adjustment_setting == Adj.CAPITAL:
                close = [100.0 + i for i in range(n)]
            else:
                close = [100.0 + i for i in range(n)]
                div = [0.0] * n
                div[10] = 1.25
                return pd.DataFrame(
                    {
                        "Open": close, "High": close, "Low": close, "Close": close,
                        "Volume": [2_000_000.0] * n,
                        "Unadjusted Close": close, "Dividend": div,
                    },
                    index=_DAYS,
                )
            return pd.DataFrame(
                {"Open": close, "High": close, "Low": close, "Close": close,
                 "Volume": [2_000_000.0] * n},
                index=_DAYS,
            )
        if symbol == "CADUSD":
            close = [0.70 + 0.0001 * i for i in range(n)]
            return pd.DataFrame(
                {"Open": close, "High": close, "Low": close, "Close": close}, index=_DAYS
            )
        close = [2.75] * n
        return pd.DataFrame(
            {"Open": close, "High": close, "Low": close, "Close": close}, index=_DAYS
        )

    pkg.price_timeseries = price_timeseries
    monkeypatch.setitem(sys.modules, "norgatedata", pkg)
    monkeypatch.setitem(sys.modules, "norgatedata.norgatehelper", helper)
    return pkg


@pytest.fixture()
def service(monkeypatch):
    _install_fake(monkeypatch)
    src = NorgateLiveSource(max_workers=2)
    return ResearchService(src, ttl_seconds=60)


def test_search_ranks_symbols_and_finds_indices(service):
    res = service.search("ry")
    assert res["securities"][0]["symbol"] == "RY.ca"
    assert any(i["name"] == "S&P TSX 60" for i in service.search("tsx")["indices"])
    delisted = service.search("ACO")
    assert delisted["securities"][0]["delisted"] is True
    no_q = service.search("")
    assert no_q["securities"] == []
    assert len(no_q["indices"]) >= 2


def test_index_details_point_in_time_and_changes(service):
    current = service.index_details("S&P TSX 60", include_changes=False)
    assert [m["symbol"] for m in current["current_members"]] == ["CNR.ca", "RY.ca"]
    assert "$SPTSX60.ca" not in [m["symbol"] for m in current["members"]]

    as_of_old = service.index_details("S&P TSX 60", as_of=date(2025, 1, 2), include_changes=False)
    assert {m["symbol"] for m in as_of_old["members"]} == {"RY.ca", "BMO.ca"}

    changes = service.index_details(
        "S&P TSX 60", start=date(2025, 1, 2), end=date(2025, 1, 10), include_changes=True
    )
    assert changes["changes"] is not None
    added = {m["symbol"]: m for m in changes["changes"]["added"]}
    removed = {m["symbol"]: m for m in changes["changes"]["removed"]}
    assert set(added) == {"CNR.ca"}
    assert set(removed) == {"BMO.ca"}
    assert added["CNR.ca"]["date"] == "2025-01-06"
    assert removed["BMO.ca"]["date"] == "2025-01-06"

    # Project data cap: index_details must default/limit as_of to the cap date AND never
    # expose today's current watchlist as current_members (CNR.ca joins after the cap date).
    capped = service.index_details(
        "S&P TSX 60",
        start=date(2024, 12, 30),
        end=date(2025, 1, 10),
        include_changes=False,
        as_of_limit=date(2025, 1, 2),
    )
    assert capped["as_of"] == "2025-01-02"
    assert {m["symbol"] for m in capped["members"]} == {"RY.ca", "BMO.ca"}
    assert {m["symbol"] for m in capped["current_members"]} == {"RY.ca", "BMO.ca"}
    assert capped["current_member_count"] == 2

    from app.research.notebook import DataAPI

    capped_api = DataAPI(service, max_date=date(2025, 1, 2))
    members = capped_api.index_members("S&P TSX 60")
    assert set(members["symbol"]) == {"RY.ca", "BMO.ca"}
    details = capped_api.index_details("S&P TSX 60")
    assert details["as_of"] == "2025-01-02"
    assert {m["symbol"] for m in details["current_members"]} == {"RY.ca", "BMO.ca"}

    with pytest.raises(KeyError):
        service.index_details("Not A Real Index")


def test_symbol_snapshot_returns_chart_summary_and_dividends(service):
    snap = service.symbol_snapshot("RY.ca", start=date(2024, 12, 2), end=_DAYS[-1].date())
    assert snap["symbol"] == "RY.ca"
    assert snap["currency"] == "CAD"
    assert snap["exchange"] == "TSX"
    assert snap["summary"]["rows"] == len(_DAYS)
    assert snap["summary"]["last_price"] == pytest.approx(219.0)
    assert snap["dividends"][0]["amount"] == pytest.approx(1.25)
    assert len(snap["chart"]["dates"]) == len(_DAYS)
    assert snap["recent_bars"]
    with pytest.raises(KeyError):
        service.symbol_snapshot("MISSING.ca")


def test_notebook_execute_arithmetic_output_table_chart_and_errors(service):
    ex = NotebookExecutor(service)
    r = ex.execute("1 + 2")
    assert r["ok"] is True and r["result"] == 3

    r = ex.execute("print('hello')\nresult = pd.DataFrame({'a': [1, 2]})")
    assert r["ok"] is True and "hello" in r["stdout"]
    assert r["result_type"] == "table"
    assert r["table"]["columns"] == ["a"]
    assert r["table"]["rows"] == [[1], [2]]

    r = ex.execute("df = data.bars('RY.ca')\nprint(len(df))\nplot(df['close'], title='RY')")
    assert r["ok"] is True and r["result_type"] == "chart"
    assert r["chart"]["title"] == "RY"
    assert len(r["chart"]["series"][0]["points"]) == len(_DAYS)

    r = ex.execute("data.index_members('S&P TSX 60')")
    assert r["ok"] is True and r["result_type"] == "table"
    assert "RY.ca" in [row[0] for row in r["table"]["rows"]]

    r = ex.execute("import os")
    assert r["ok"] is False and r["error"]
    r = ex.execute("open('/etc/passwd')")
    assert r["ok"] is False and "NameError" in r["error"]


def test_research_api_search_symbol_index_and_notebooks(client: TestClient, monkeypatch, service, tmp_path):
    import app.api.research as research_api

    monkeypatch.setattr(research_api, "get_research_service", lambda: service)
    monkeypatch.setattr(notebook_store, "NOTEBOOKS_PATH", tmp_path / "notebooks.json")

    r = client.get("/api/research/search", params={"q": "ry"})
    assert r.status_code == 200 and r.json()["securities"][0]["symbol"] == "RY.ca"

    r = client.get("/api/research/indices")
    assert r.status_code == 200 and "S&P TSX 60" in r.json()["indices"]

    r = client.get("/api/research/indices/S&P TSX 60", params={"as_of": "2025-01-02"})
    assert r.status_code == 200
    assert r.json()["member_count"] == 2

    r = client.get("/api/research/symbols/RY.ca", params={"limit": 60})
    assert r.status_code == 200 and r.json()["summary"]["currency"] == "CAD"

    r = client.post("/api/research/execute", json={"code": "2 * 21"})
    assert r.status_code == 200 and r.json()["result"] == 42

    r = client.post("/api/research/notebooks", json={
        "title": "My Notebook", "cells": [{"id": "c1", "cell_type": "code", "source": "1+1"}],
    })
    assert r.status_code == 200
    nb = r.json()
    assert nb["id"]
    r = client.get("/api/research/notebooks")
    assert r.status_code == 200 and len(r.json()) == 1
    r = client.get(f"/api/research/notebooks/{nb['id']}")
    assert r.status_code == 200 and r.json()["title"] == "My Notebook"
    r = client.delete(f"/api/research/notebooks/{nb['id']}")
    assert r.status_code == 200
    r = client.get(f"/api/research/notebooks/{nb['id']}")
    assert r.status_code == 404


def test_project_gates_oos_data_until_frozen(client: TestClient, monkeypatch, service, tmp_path):
    import app.api.research as research_api
    from app.core import portfolio_store, project_store, strategy_store

    monkeypatch.setattr(research_api, "get_research_service", lambda: service)
    monkeypatch.setattr(research_api, "_executor", None)
    monkeypatch.setattr(project_store, "PROJECTS_PATH", tmp_path / "projects.json")
    monkeypatch.setattr(strategy_store, "STRATEGIES_PATH", tmp_path / "strategies.json")
    monkeypatch.setattr(portfolio_store, "PORTFOLIOS_PATH", tmp_path / "portfolios.json")

    created = client.post(
        "/api/projects",
        json={
            "name": "Research Guard Project",
            "splits": {
                "train": {"start": "2024-12-02", "end": "2025-01-31"},
                "validation": {"start": "2025-02-01", "end": "2025-03-31"},
                "oos": {"start": "2025-04-01", "end": "2025-05-16"},
            },
        },
    )
    assert created.status_code == 200, created.text
    pid = created.json()["id"]

    # Building: research explorer and notebook execution are capped at Validation end.
    blocked_symbol = client.get(
        "/api/research/symbols/RY.ca",
        params={"project_id": pid, "start": "2024-12-02", "end": "2025-04-01"},
    )
    assert blocked_symbol.status_code == 403
    assert "OOS data is locked" in blocked_symbol.json()["detail"]
    blocked_index = client.get(
        "/api/research/indices/S&P TSX 60",
        params={"project_id": pid, "end": "2025-04-01"},
    )
    assert blocked_index.status_code == 403
    blocked_cell = client.post(
        "/api/research/execute",
        json={
            "code": "data.bars('RY.ca', start='2024-12-02', end='2025-04-01')",
            "project_id": pid,
        },
    ).json()
    assert blocked_cell["ok"] is False and "OOS data is locked" in blocked_cell["error"]
    allowed_cell = client.post(
        "/api/research/execute",
        json={
            "code": "data.bars('RY.ca', start='2024-12-02', end='2025-03-31')",
            "project_id": pid,
        },
    ).json()
    assert allowed_cell["ok"] is True

    # Create and link the layered artifacts needed to freeze (plus a notebook to lock).
    notebook = client.post(
        "/api/research/notebooks",
        json={"id": "nb-guard", "title": "Guarded notebook", "cells": []},
    ).json()
    alpha = client.post(
        "/api/strategy-library",
        json={"name": "Guard Alpha", "code": "def on_rebalance(snapshot): return {}",
              "universe_index": "S&P TSX 60", "layer_type": "alpha"},
    ).json()
    beta = client.post(
        "/api/strategy-library",
        json={"name": "Guard Beta", "code": "def on_rebalance(snapshot): return {}",
              "universe_index": "S&P TSX 60", "layer_type": "beta"},
    ).json()
    sleeve_code = "def on_rebalance(snapshot): return {}"
    portfolio = client.post(
        "/api/portfolio-library",
        json={
            "name": "Guard Portfolio",
            "benchmark_symbol": "SPY",
            "compare_benchmark_symbols": [],
            "sleeves": [
                {"name": "Guard Alpha", "code": sleeve_code, "symbols": None,
                 "universe_index": "S&P TSX 60", "weight": 0.6, "layer_type": "alpha"},
                {"name": "Guard Beta", "code": sleeve_code, "symbols": None,
                 "universe_index": "S&P TSX 60", "weight": 0.4, "layer_type": "beta"},
            ],
        },
    ).json()
    linked = client.put(
        f"/api/projects/{pid}",
        json={
            "notebook_ids": [notebook["id"]],
            "strategy_ids": [alpha["id"], beta["id"]],
            "portfolio_ids": [portfolio["id"]],
        },
    )
    assert linked.status_code == 200, linked.text
    frozen = client.post(f"/api/projects/{pid}/freeze")
    assert frozen.status_code == 200, frozen.text

    # Frozen before the one-time OOS run: linked notebook is read-only AND OOS data remains
    # locked in research/notebook cell execution until the OOS test is recorded.
    locked_save = client.post(
        "/api/research/notebooks",
        json={"id": "nb-guard", "title": "Changed", "cells": []},
    )
    assert locked_save.status_code == 409
    assert client.delete("/api/research/notebooks/nb-guard").status_code == 409
    pre_oos_cell = client.post(
        "/api/research/execute",
        json={
            "code": "data.bars('RY.ca', start='2024-12-02', end='2025-05-16')",
            "project_id": pid,
        },
    ).json()
    assert pre_oos_cell["ok"] is False and "OOS data is locked" in pre_oos_cell["error"]
    pre_oos_symbol = client.get(
        "/api/research/symbols/RY.ca",
        params={"project_id": pid, "start": "2024-12-02", "end": "2025-05-16"},
    )
    assert pre_oos_symbol.status_code == 403

    # After the one-time OOS evaluation is recorded, the project is frozen forever and OOS
    # data is available for read-only inspection.
    from app.core.project_store import record_oos_evaluation

    updated, oos_err = record_oos_evaluation(
        pid, run_id="oos-research-1", kind="portfolio", name="OOS run", summary={}
    )
    assert oos_err is None and updated is not None and updated.oos_evaluated is True
    oos_cell = client.post(
        "/api/research/execute",
        json={
            "code": "data.bars('RY.ca', start='2024-12-02', end='2025-05-16')",
            "project_id": pid,
        },
    ).json()
    assert oos_cell["ok"] is True
    oos_symbol = client.get(
        "/api/research/symbols/RY.ca",
        params={"project_id": pid, "start": "2024-12-02", "end": "2025-05-16"},
    )
    assert oos_symbol.status_code == 200


def test_notebook_executor_persists_variables_per_session(service):
    ex = NotebookExecutor(service)
    assert ex.execute("x = 21", session_id="nb-1")["ok"] is True
    r = ex.execute("x * 2", session_id="nb-1")
    assert r["ok"] is True and r["result"] == 42
    # Different session is isolated.
    r = ex.execute("x", session_id="nb-2")
    assert r["ok"] is False and "NameError" in r["error"]
    ex.reset_session("nb-1")
    r = ex.execute("x", session_id="nb-1")
    assert r["ok"] is False
