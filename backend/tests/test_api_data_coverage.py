from fastapi.testclient import TestClient


def test_data_coverage_returns_valid_shape_even_without_a_synced_cache(client: TestClient):
    """The manifest (`backend/data/cache/manifest.json`) is produced by
    `scripts/sync_norgate_cache.py` and is gitignored -- a fresh checkout/CI run won't have it,
    so the endpoint must degrade to an empty-but-valid response rather than erroring."""
    resp = client.get("/api/data-coverage")
    assert resp.status_code == 200
    body = resp.json()
    assert "symbol_count" in body["prices"]
    assert isinstance(body["membership"], list)
