"""Project workspace API: durable links across research -> strategy -> portfolio -> risk -> live."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.core import project_store


def test_projects_crud_and_partial_updates(client: TestClient, monkeypatch, tmp_path):
    monkeypatch.setattr(project_store, "PROJECTS_PATH", tmp_path / "projects.json")

    assert client.get("/api/projects").json() == []

    created = client.post(
        "/api/projects",
        json={
            "name": "TSX Momentum Project",
            "description": "Research momentum effects in the S&P/TSX 60.",
            "start": "2025-06-02",
            "end": "2026-12-15",
            "universe_index": "S&P TSX 60",
            "benchmark_symbol": "$SPTSX60TR.ca",
            "notebook_ids": ["nb-1"],
            "strategy_ids": ["st-1", "st-1"],
            "portfolio_ids": [],
            "notes": "Initial hypothesis: 3-month momentum.",
        },
    )
    assert created.status_code == 200, created.text
    project = created.json()
    project_id = project["id"]
    assert project_id
    assert project["name"] == "TSX Momentum Project"
    assert project["current_step"] == "research"
    # Duplicate link ids are cleaned up by the store model.
    assert project["strategy_ids"] == ["st-1"]
    assert project["created_at"] and project["updated_at"]
    # Auto-split 60/20/20 chronological windows are materialized on create.
    splits = project["splits"]
    assert splits["train"]["start"] == "2025-06-02"
    assert splits["oos"]["end"] == "2026-12-15"
    assert splits["train"]["end"] < splits["validation"]["start"]
    assert splits["validation"]["end"] < splits["oos"]["start"]
    assert project["start"] == splits["train"]["start"]
    assert project["end"] == splits["oos"]["end"]
    assert project["oos_evaluated"] is False

    listing = client.get("/api/projects").json()
    assert [p["id"] for p in listing] == [project_id]
    assert client.get(f"/api/projects/{project_id}").json()["description"].startswith("Research")

    # Partial update: advance the workflow step and link a saved strategy + portfolio without
    # losing the existing notebook/description/date metadata.
    updated = client.put(
        f"/api/projects/{project_id}",
        json={
            "current_step": "portfolio",
            "strategy_ids": ["st-1", "st-2"],
            "portfolio_ids": ["pf-1"],
            "description": "Updated mandate note.",
        },
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["id"] == project_id
    assert body["current_step"] == "portfolio"
    assert body["description"] == "Updated mandate note."
    assert body["strategy_ids"] == ["st-1", "st-2"]
    assert body["portfolio_ids"] == ["pf-1"]
    assert body["notebook_ids"] == ["nb-1"]
    assert body["universe_index"] == "S&P TSX 60"
    assert body["start"] == "2025-06-02"
    assert body["created_at"] == project["created_at"]

    # Project dates are immutable once set at creation: any start/end/splits update is rejected
    # with 409 and leaves the stored split windows unchanged.
    for patch in (
        {"start": "2025-06-03"},
        {"end": "2026-12-14"},
        {
            "splits": {
                "train": {"start": "2025-06-02", "end": "2025-12-31"},
                "validation": {"start": "2026-01-01", "end": "2026-06-30"},
                "oos": {"start": "2026-07-01", "end": "2026-12-15"},
            }
        },
    ):
        locked = client.put(f"/api/projects/{project_id}", json=patch)
        assert locked.status_code == 409, locked.text
        assert "dates" in locked.json()["detail"].lower()
    assert client.get(f"/api/projects/{project_id}").json()["splits"] == splits

    # Clearing nullable fields is allowed via explicit null.
    cleared = client.put(
        f"/api/projects/{project_id}",
        json={"universe_index": None, "notes": None},
    )
    assert cleared.status_code == 200
    assert cleared.json()["universe_index"] is None
    assert cleared.json()["notes"] == ""
    # Linked artifacts remain intact.
    assert cleared.json()["notebook_ids"] == ["nb-1"]

    deleted = client.delete(f"/api/projects/{project_id}")
    assert deleted.status_code == 200 and deleted.json() == {"ok": True}
    assert client.get(f"/api/projects/{project_id}").status_code == 404
    assert client.put(f"/api/projects/{project_id}", json={"name": "x"}).status_code == 404
    assert client.delete(f"/api/projects/{project_id}").status_code == 404


def test_project_validation_rejects_blank_name_and_unknown_step(
    client: TestClient, monkeypatch, tmp_path
):
    monkeypatch.setattr(project_store, "PROJECTS_PATH", tmp_path / "projects.json")

    blank = client.post("/api/projects", json={"name": "   "})
    assert blank.status_code == 422

    ok = client.post("/api/projects", json={"name": "Valid"})
    assert ok.status_code == 200
    pid = ok.json()["id"]

    bad_step = client.put(f"/api/projects/{pid}", json={"current_step": "unknown"})
    assert bad_step.status_code == 422

    # Empty name update is rejected without corrupting the stored project.
    bad_name = client.put(f"/api/projects/{pid}", json={"name": "  "})
    assert bad_name.status_code == 422
    assert client.get(f"/api/projects/{pid}").json()["name"] == "Valid"


def test_freeze_oos_deploy_lifecycle_locks_dates_artifacts_and_oos(
    client: TestClient, monkeypatch, tmp_path
):
    from datetime import date
    from types import SimpleNamespace

    from app.api.accounting import _research_request_error
    from app.core import portfolio_store, strategy_store
    from app.core.project_store import (
        record_oos_evaluation,
        record_validation_optimization,
    )

    monkeypatch.setattr(project_store, "PROJECTS_PATH", tmp_path / "projects.json")
    monkeypatch.setattr(strategy_store, "STRATEGIES_PATH", tmp_path / "strategies.json")
    monkeypatch.setattr(portfolio_store, "PORTFOLIOS_PATH", tmp_path / "portfolios.json")

    created = client.post(
        "/api/projects",
        json={"name": "Lifecycle Project", "start": "2025-06-02", "end": "2026-12-15"},
    ).json()
    pid = created["id"]
    splits = created["splits"]
    train = splits["train"]
    oos = splits["oos"]
    req_cls = SimpleNamespace

    # Building state: Train/Validation accessible, OOS data locked for any request touching it.
    train_req = req_cls(
        project_id=pid, split_stage="train",
        start=date.fromisoformat(train["start"]), end=date.fromisoformat(train["end"]),
    )
    assert _research_request_error(train_req) is None
    oos_req = req_cls(
        project_id=pid, split_stage="oos", sleeves=[],
        start=date.fromisoformat(oos["start"]), end=date.fromisoformat(oos["end"]),
    )
    building_err = _research_request_error(oos_req, allow_oos=True)
    assert building_err and "OOS data is locked" in building_err
    custom_oos = req_cls(
        project_id=pid, split_stage=None, sleeves=[],
        start=date.fromisoformat(train["start"]), end=date.fromisoformat(oos["end"]),
    )
    assert "OOS data is locked" in (_research_request_error(custom_oos, allow_oos=True) or "")

    # Freezing requires at least one alpha, exactly one beta and a layered portfolio.
    early_freeze = client.post(f"/api/projects/{pid}/freeze")
    assert early_freeze.status_code == 400 and "alpha" in early_freeze.json()["detail"].lower()

    alpha = client.post(
        "/api/strategy-library",
        json={"name": "Alpha Fund", "code": "def on_rebalance(s): return {}", "universe_index": "S&P TSX 60", "layer_type": "alpha"},
    ).json()
    beta = client.post(
        "/api/strategy-library",
        json={"name": "Beta Fund", "code": "def on_rebalance(s): return {}", "universe_index": "S&P TSX 60", "layer_type": "beta"},
    ).json()
    assert alpha["layer_type"] == "alpha" and beta["layer_type"] == "beta"
    portfolio = client.post(
        "/api/portfolio-library",
        json={
            "name": "Layered Portfolio",
            "benchmark_symbol": "SPY",
            "compare_benchmark_symbols": [],
            "sleeves": [
                {"name": "Alpha Fund", "code": "def on_rebalance(s): return {}", "symbols": None,
                 "universe_index": "S&P TSX 60", "weight": 0.7, "layer_type": "alpha"},
                {"name": "Beta Fund", "code": "def on_rebalance(s): return {}", "symbols": None,
                 "universe_index": "S&P TSX 60", "weight": 0.3, "layer_type": "beta"},
            ],
        },
    ).json()
    linked = client.put(
        f"/api/projects/{pid}",
        json={
            "strategy_ids": [alpha["id"], beta["id"]],
            "portfolio_ids": [portfolio["id"]],
        },
    )
    assert linked.status_code == 200, linked.text

    # Wrong stage window still rejected by the split framework.
    wrong = req_cls(
        project_id=pid, split_stage="train",
        start=date.fromisoformat(oos["start"]), end=date.fromisoformat(oos["end"]),
    )
    mismatch = _research_request_error(wrong)
    assert mismatch and "do not match project train window" in mismatch

    # Validation optimization is recorded while building and unlocks the risk-optimization OOS
    # path after freeze (not the fixed-layer OOS path, which needs no validation optimization).
    val_updated, val_err = record_validation_optimization(
        pid,
        run_id="val-opt-1",
        name="Validation opt",
        summary={"total_return": 0.1},
        mode="target_te",
        target_tracking_error=0.10,
        allocation_rebalance_frequency="monthly",
    )
    assert val_err is None and val_updated is not None
    assert val_updated.validation_optimization_run_id == "val-opt-1"
    assert val_updated.validation_optimization_target_tracking_error == 0.10
    assert val_updated.validation_optimization_allocation_rebalance_frequency == "monthly"

    frozen = client.post(f"/api/projects/{pid}/freeze")
    assert frozen.status_code == 200, frozen.text
    assert frozen.json()["status"] == "frozen" and frozen.json()["frozen_at"]

    # Frozen project is immutable, including dates/brief/links; linked artifacts cannot change.
    for patch in ({"name": "Renamed"}, {"description": "x"}, {"strategy_ids": []}):
        locked = client.put(f"/api/projects/{pid}", json=patch)
        assert locked.status_code == 409
    assert client.put(
        f"/api/strategy-library/{alpha['id']}",
        json={"name": "Changed", "code": "def on_rebalance(s): return {}", "universe_index": "S&P TSX 60", "layer_type": "alpha"},
    ).status_code == 409
    assert client.delete(f"/api/strategy-library/{beta['id']}").status_code == 409
    assert client.put(
        f"/api/portfolio-library/{portfolio['id']}",
        json={"name": "Changed", "benchmark_symbol": "SPY", "compare_benchmark_symbols": [],
              "sleeves": portfolio["sleeves"]},
    ).status_code == 409
    assert client.delete(f"/api/portfolio-library/{portfolio['id']}").status_code == 409

    # Frozen: non-OOS runs blocked, OOS only allowed on the linked layered portfolio, not on
    # individual strategy/optimize requests.
    assert "deploy-only" in (_research_request_error(train_req) or "")
    assert "only available on the full layered portfolio" in (_research_request_error(oos_req, allow_oos=False) or "")
    matching = req_cls(
        project_id=pid, split_stage="oos",
        sleeves=[
            req_cls(name="Alpha Fund", code="def on_rebalance(s): return {}", weight=0.7,
                    symbols=None, universe_index="S&P TSX 60"),
            req_cls(name="Beta Fund", code="def on_rebalance(s): return {}", weight=0.3,
                    symbols=None, universe_index="S&P TSX 60"),
        ],
        start=date.fromisoformat(oos["start"]), end=date.fromisoformat(oos["end"]),
    )
    assert _research_request_error(matching, allow_oos=True) is None
    assert _research_request_error(matching, allow_oos=True, oos_kind="optimize") is None
    wrong_te = req_cls(
        **vars(matching), optimize_mode="target_te", target_tracking_error=0.20,
        allocation_rebalance_frequency="monthly",
    )
    te_err = _research_request_error(wrong_te, allow_oos=True, oos_kind="optimize")
    assert te_err and "target_tracking_error" in te_err
    wrong_freq = req_cls(
        **vars(matching), optimize_mode="target_te", target_tracking_error=0.10,
        allocation_rebalance_frequency="weekly",
    )
    freq_err = _research_request_error(wrong_freq, allow_oos=True, oos_kind="optimize")
    assert freq_err and "allocation_rebalance_frequency" in freq_err
    matching_opt = req_cls(
        **vars(matching), optimize_mode="target_te", target_tracking_error=0.10,
        allocation_rebalance_frequency="monthly",
    )
    assert _research_request_error(matching_opt, allow_oos=True, oos_kind="optimize") is None
    tampered = req_cls(
        project_id=pid, split_stage="oos",
        sleeves=[req_cls(name="Alpha Fund", code="def on_rebalance(s): return {}", weight=0.9,
                         symbols=None, universe_index="S&P TSX 60")],
        start=date.fromisoformat(oos["start"]), end=date.fromisoformat(oos["end"]),
    )
    assert "saved layered portfolio" in (_research_request_error(tampered, allow_oos=True) or "")

    # Cannot deploy before the one-time OOS test is recorded.
    early_deploy = client.post(f"/api/projects/{pid}/deploy")
    assert early_deploy.status_code == 400 and "OOS" in early_deploy.json()["detail"]

    updated, err = record_oos_evaluation(
        pid, run_id="run-1", kind="portfolio", name="OOS run",
        summary={"total_return": 0.12, "sharpe": 1.1}, framework="fixed_layers",
    )
    assert err is None and updated is not None
    assert updated.oos_evaluated is True
    assert updated.oos_evaluation_run_id == "run-1"
    assert updated.oos_framework == "fixed_layers"
    assert updated.oos_evaluation_summary["total_return"] == 0.12
    # Optimize OOS is also blocked after the one-time OOS was consumed by the fixed layer path.
    assert "already been evaluated" in (
        _research_request_error(matching, allow_oos=True, oos_kind="optimize") or ""
    )

    # One-time only: same run id idempotent; another OOS attempt rejected; reset endpoint gone.
    same, same_err = record_oos_evaluation(
        pid, run_id="run-1", kind="portfolio", name="OOS run", summary={}
    )
    assert same_err is None and same is not None
    again, again_err = record_oos_evaluation(
        pid, run_id="run-2", kind="portfolio", name="OOS run 2", summary={}
    )
    assert again is None and again_err and "already been evaluated" in again_err
    blocked = _research_request_error(matching, allow_oos=True)
    assert blocked and "already been evaluated" in blocked
    assert client.post(f"/api/projects/{pid}/oos-reset", json={"confirm": "RESET OOS"}).status_code in (404, 405)

    deployed = client.post(f"/api/projects/{pid}/deploy")
    assert deployed.status_code == 200, deployed.text
    body = deployed.json()
    assert body["status"] == "deployed" and body["deployed_at"]
    assert body["deployment"]["mode"] == "ibkr_paper"
    assert body["deployment"]["portfolio_id"] == portfolio["id"]
    assert client.post(f"/api/projects/{pid}/deploy").status_code == 400
    assert client.post(f"/api/projects/{pid}/freeze").status_code == 400

    # Second project frozen WITHOUT a validation optimization run: fixed-weights OOS works
    # (risk optimization treated as ignored), while the optimized OOS path is blocked.
    created2 = client.post(
        "/api/projects",
        json={"name": "Fixed Only Project", "start": "2025-06-02", "end": "2026-12-15"},
    ).json()
    pid2 = created2["id"]
    splits2 = created2["splits"]
    linked2 = client.put(
        f"/api/projects/{pid2}",
        json={"strategy_ids": [alpha["id"], beta["id"]], "portfolio_ids": [portfolio["id"]]},
    )
    assert linked2.status_code == 200, linked2.text
    frozen2 = client.post(f"/api/projects/{pid2}/freeze")
    assert frozen2.status_code == 200, frozen2.text
    matching2 = req_cls(
        project_id=pid2, split_stage="oos",
        sleeves=[
            req_cls(name="Alpha Fund", code="def on_rebalance(s): return {}", weight=0.7,
                    symbols=None, universe_index="S&P TSX 60"),
            req_cls(name="Beta Fund", code="def on_rebalance(s): return {}", weight=0.3,
                    symbols=None, universe_index="S&P TSX 60"),
        ],
        start=date.fromisoformat(splits2["oos"]["start"]),
        end=date.fromisoformat(splits2["oos"]["end"]),
    )
    assert _research_request_error(matching2, allow_oos=True) is None
    opt_err = _research_request_error(matching2, allow_oos=True, oos_kind="optimize")
    assert opt_err and "Validation optimization" in opt_err
    updated2, err2 = record_oos_evaluation(
        pid2, run_id="run-fixed-1", kind="portfolio", name="Fixed OOS", summary={}
    )
    assert err2 is None and updated2 is not None
    assert updated2.oos_framework == "fixed_layers"
    # Optimize path cannot run first or second after fixed-layer OOS has recorded.
    assert "already been evaluated" in (
        _research_request_error(matching2, allow_oos=True, oos_kind="optimize") or ""
    )

    # Deployed/frozen projects can still have their workspace record deleted; linked
    # notebooks/strategies/portfolios remain in the library.
    deleted_deployed = client.delete(f"/api/projects/{pid}")
    assert deleted_deployed.status_code == 200 and client.get(f"/api/projects/{pid}").status_code == 404

    # Live/IBKR paths are blocked for a frozen, undeployed project's portfolio (live deployment
    # under construction); no preview/rebalance can reach the paper account.
    from app.api import live as live_api

    blocked_risk = live_api.get_ex_ante_risk(portfolio["id"])
    assert blocked_risk.ok is False and "under construction" in (blocked_risk.error or "")
    blocked_preview = live_api.preview_rebalance(portfolio["id"])
    assert blocked_preview.ok is False and "under construction" in (blocked_preview.error or "")

    deleted_frozen = client.delete(f"/api/projects/{pid2}")
    assert deleted_frozen.status_code == 200 and client.get(f"/api/projects/{pid2}").status_code == 404
    disposable = client.post("/api/projects", json={"name": "Disposable"}).json()
    deleted = client.delete(f"/api/projects/{disposable['id']}")
    assert deleted.status_code == 200 and client.get(f"/api/projects/{disposable['id']}").status_code == 404
