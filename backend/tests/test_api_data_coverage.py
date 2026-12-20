from fastapi.testclient import TestClient


def test_data_coverage_returns_valid_empty_compatibility_shape(client: TestClient):
    """There is no local market-data cache; `/api/data-coverage` returns the empty compatibility
    shape."""
    resp = client.get("/api/data-coverage")
    assert resp.status_code == 200
    body = resp.json()
    assert "symbol_count" in body["prices"]
    assert isinstance(body["membership"], list)
