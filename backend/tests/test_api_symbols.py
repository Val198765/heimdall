import json

import pytest
from fastapi.testclient import TestClient


def test_list_symbols_returns_valid_shape_even_without_a_synced_cache(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path
):
    """Like data-coverage, the manifest is gitignored -- a fresh checkout/CI run has no cache,
    so this must degrade to an empty list rather than erroring. Points at an isolated empty
    tmp_path rather than asserting on the real manifest, which may or may not exist locally."""
    import app.api.symbols as symbols_mod

    monkeypatch.setattr(symbols_mod, "MANIFEST_PATH", tmp_path / "manifest.json")

    resp = client.get("/api/symbols")
    assert resp.status_code == 200
    assert resp.json() == {"symbols": []}


def test_list_symbols_respects_limit_param(client: TestClient):
    resp = client.get("/api/symbols?limit=5")
    assert resp.status_code == 200
    assert len(resp.json()["symbols"]) <= 5


def test_list_symbols_prefix_filter_and_error_exclusion(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path
):
    import app.api.symbols as symbols_mod

    manifest = {
        "prices": {
            "AAPL": {"last_date": "2026-07-24", "first_date": "2020-01-01"},
            "AAA": {"last_date": "2026-07-24", "first_date": "2020-01-01"},
            "MSFT": {"last_date": "2026-07-24", "first_date": "2020-01-01"},
            "BROKEN": {"last_error": "delisted"},
        }
    }
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    monkeypatch.setattr(symbols_mod, "MANIFEST_PATH", manifest_path)

    resp = client.get("/api/symbols?q=AA")
    assert resp.status_code == 200
    assert resp.json()["symbols"] == ["AAA", "AAPL"]

    resp_all = client.get("/api/symbols")
    assert resp_all.json()["symbols"] == ["AAA", "AAPL", "MSFT"]
