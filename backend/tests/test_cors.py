"""CORS whitelist for the browser frontend.

The frontend runs at localhost:3000 and calls the API at localhost:8000, so the API must
answer the browser's cross-origin requests for both spellings of the loopback (a browser may
be opened at either "http://localhost:3000" or "http://127.0.0.1:3000" -- an origin that
isn't whitelisted is silently CORS-blocked, surfacing as "Failed to fetch" in the UI).
"""

from fastapi.testclient import TestClient

ALLOWED = ("http://localhost:3000", "http://127.0.0.1:3000")


def test_cors_allows_both_local_frontend_origins(client: TestClient):
    for origin in ALLOWED:
        resp = client.get("/api/health", headers={"Origin": origin})
        assert resp.status_code == 200
        assert resp.headers["access-control-allow-origin"] == origin


def test_cors_rejects_unknown_origin(client: TestClient):
    resp = client.get("/api/health", headers={"Origin": "http://evil.example"})
    assert resp.status_code == 200
    assert "access-control-allow-origin" not in resp.headers
