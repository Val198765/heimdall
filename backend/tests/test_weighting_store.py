import pytest

from app.core import weighting_store
from app.core.weighting_store import SavedWeightingScript


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(weighting_store, "WEIGHTING_SCRIPTS_PATH", tmp_path / "weighting_scripts.json")


def test_create_list_update_delete_roundtrip():
    assert weighting_store.list_weighting_scripts() == []

    created = weighting_store.create_weighting_script(
        SavedWeightingScript(name="Min variance", code="def compute_weights(mu, cov, r, b, g): return {}")
    )
    assert created.id != ""
    assert weighting_store.list_weighting_scripts() == [created]

    updated = weighting_store.update_weighting_script(
        created.id,
        SavedWeightingScript(name="Min variance v2", code="def compute_weights(mu, cov, r, b, g): return {}"),
    )
    assert updated is not None
    assert updated.name == "Min variance v2"
    assert updated.id == created.id
    assert weighting_store.list_weighting_scripts()[0].name == "Min variance v2"

    assert weighting_store.update_weighting_script("nonexistent-id", updated) is None

    assert weighting_store.delete_weighting_script(created.id) is True
    assert weighting_store.list_weighting_scripts() == []
    assert weighting_store.delete_weighting_script(created.id) is False
