from fastapi.testclient import TestClient


def test_get_settings_returns_defaults(client: TestClient):
    resp = client.get("/api/settings")
    assert resp.status_code == 200
    body = resp.json()
    assert body["rebalance_frequency"] == "daily"
    assert body["max_gross_leverage"] == 1.0
    assert body["margin_mode"] == "institutional"
    assert body["min_cash_pct"] == 0.02
    assert body["allow_revolver"] is True


def test_put_settings_roundtrips_and_persists(client: TestClient):
    current = client.get("/api/settings").json()
    current["aum"] = 25_000_000.0
    current["commission_bps"] = 2.5
    current["margin_mode"] = "reg_t"

    put_resp = client.put("/api/settings", json=current)
    assert put_resp.status_code == 200
    assert put_resp.json()["aum"] == 25_000_000.0

    get_resp = client.get("/api/settings")
    assert get_resp.json()["aum"] == 25_000_000.0
    assert get_resp.json()["commission_bps"] == 2.5
    assert get_resp.json()["margin_mode"] == "reg_t"


def test_put_settings_rejects_malformed_body(client: TestClient):
    resp = client.put("/api/settings", json={"aum": "not-a-number"})
    assert resp.status_code == 422


def test_risk_free_rate_status_reports_not_synced_without_data(client: TestClient):
    resp = client.get("/api/settings/risk-free-rate-status")
    assert resp.status_code == 200
    assert "synced" in resp.json()
