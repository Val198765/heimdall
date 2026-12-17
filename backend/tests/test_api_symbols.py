from fastapi.testclient import TestClient


def test_list_symbols_uses_live_research_search(client: TestClient, monkeypatch):
    import app.api.symbols as symbols_mod

    class FakeService:
        def search(self, query, limit=30):
            return {"securities": [{"symbol": "RY.ca"}, {"symbol": "RY.PR.S.ca"}], "indices": []}

    monkeypatch.setattr(symbols_mod, "get_research_service", lambda: FakeService())
    resp = client.get("/api/symbols?q=RY&limit=5")
    assert resp.status_code == 200
    assert resp.json() == {"symbols": ["RY.ca", "RY.PR.S.ca"]}


def test_list_symbols_empty_query_returns_empty(client: TestClient):
    resp = client.get("/api/symbols")
    assert resp.status_code == 200
    assert resp.json() == {"symbols": []}


def test_list_symbols_rejects_path_shaped_query(client: TestClient):
    for bad_q in ["../evil", "..\..\evil", "..", "a/b"]:
        resp = client.get("/api/symbols", params={"q": bad_q})
        assert resp.status_code == 200, bad_q
        assert resp.json() == {"symbols": []}, bad_q
