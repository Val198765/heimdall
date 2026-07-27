from fastapi.testclient import TestClient


def test_list_universes_includes_known_suggestions(client: TestClient):
    resp = client.get("/api/universes")
    assert resp.status_code == 200
    body = resp.json()
    names = {u["index"] for u in body["universes"]}
    # KNOWN_UNIVERSES are always suggested, cached or not, so a fresh/empty cache still shows
    # a non-empty dropdown.
    assert "S&P 500" in names
    assert "Dow Jones Industrial Average" in names


def test_list_universes_marks_cache_status(client: TestClient):
    resp = client.get("/api/universes")
    body = resp.json()
    for option in body["universes"]:
        assert isinstance(option["cached"], bool)
