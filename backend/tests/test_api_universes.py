from fastapi.testclient import TestClient


def test_list_universes_uses_live_indices(client: TestClient, monkeypatch):
    import app.api.universes as universes_mod

    class FakeService:
        def list_indices(self):
            return ["S&P TSX 60", "S&P TSX Composite"]

    monkeypatch.setattr(universes_mod, "get_research_service", lambda: FakeService())
    resp = client.get("/api/universes")
    assert resp.status_code == 200
    names = {u["index"] for u in resp.json()["universes"]}
    assert names == {"S&P TSX 60", "S&P TSX Composite"}
    for option in resp.json()["universes"]:
        assert isinstance(option["available"], bool)


def test_list_universes_falls_back_to_known_when_ndu_offline(client: TestClient, monkeypatch):
    import app.api.universes as universes_mod

    def boom():
        raise RuntimeError("NDU offline")

    monkeypatch.setattr(universes_mod, "get_research_service", boom)
    resp = client.get("/api/universes")
    assert resp.status_code == 200
    names = {u["index"] for u in resp.json()["universes"]}
    assert "S&P TSX 60" in names
