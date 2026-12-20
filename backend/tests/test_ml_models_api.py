"""Saved ML model artifact API endpoints (list / get / delete)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.core import ml_model_store

_ARTIFACT = {
    "model_type": "ridge",
    "label_column": "forward_return",
    "feature_columns": ["mom_21", "vol_21"],
    "params": {"alpha": 10.0, "fit_intercept": True},
    "scaler": {"mean": [0.0, 1.0], "scale": [1.0, 2.0]},
    "coef": [0.25, -0.5],
    "intercept": 0.01,
}


def test_ml_models_api_list_get_delete(client: TestClient, monkeypatch, tmp_path):
    monkeypatch.setattr(ml_model_store, "ML_MODELS_PATH", tmp_path / "ml_models.json")
    assert client.get("/api/ml-models").json() == []

    record = ml_model_store.save_ml_model(
        "api-demo",
        _ARTIFACT,
        description="API test model",
        metrics={"ic": 0.05},
    )

    listed = client.get("/api/ml-models")
    assert listed.status_code == 200
    body = listed.json()
    assert len(body) == 1
    assert body[0]["id"] == record.id
    assert body[0]["name"] == "api-demo"
    assert body[0]["model_type"] == "ridge"
    assert body[0]["feature_columns"] == ["mom_21", "vol_21"]
    assert body[0]["n_features"] == 2
    assert body[0]["metrics"] == {"ic": 0.05}
    assert "artifact" not in body[0]

    by_name = client.get("/api/ml-models/api-demo")
    assert by_name.status_code == 200
    full = by_name.json()
    assert full["id"] == record.id
    assert full["artifact"]["coef"] == [0.25, -0.5]
    assert client.get(f"/api/ml-models/{record.id}").status_code == 200

    assert client.get("/api/ml-models/missing").status_code == 404
    deleted = client.delete("/api/ml-models/api-demo")
    assert deleted.status_code == 200 and deleted.json() == {"ok": True}
    assert client.get("/api/ml-models").json() == []
    assert client.delete("/api/ml-models/api-demo").status_code == 404
