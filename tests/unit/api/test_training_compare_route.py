"""
CA-7: the Training page's "Compare runs" (GET /api/training/runs/compare) and "repeat with one change"
(POST /api/training/runs/{handle}/repeat) through the real engine under the response-contract guard: the differing
fields of two runs, an unknown run a 404, a new configuration in the page's saved configurations (listed by the
catalogue), an unknown field a 400, an existing name a 409; a network client is refused. Nothing starts.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from engine.domains.science.mlresearch.training import page_catalog, run_config, run_record
from tests.unit.api.test_training_routes import page  # noqa: F401
from tests.unit.api.test_web_contracts_owner_devices import _ok
from tests.unit.domains.science.mlresearch.test_ml_train_lora import folders, lora  # noqa: F401
from tests.unit.domains.science.mlresearch.training.test_run_compare import make_run


def test_compare_two_runs_and_repeat_one_with_one_change(page):  # noqa: F811
    root = run_record.runs_root(page.settings)
    make_run(root, "qwen-a")
    make_run(root, "qwen-b", {"learning_rate": 1e-4})
    compared = _ok(page.client.get("/api/training/runs/compare", params={"ids": "qwen-a, qwen-b,qwen-a"}))
    assert [row["handle"] for row in compared["runs"]] == ["qwen-a", "qwen-b"]
    assert compared["differing"] == ["params.learning_rate"] and "seed" in compared["repeatable"]
    assert page.client.get("/api/training/runs/compare", params={"ids": "qwen-a,nothing-1"}).status_code == 404
    assert page.client.get("/api/training/runs/compare").status_code == 400

    made = _ok(page.client.post("/api/training/runs/qwen-a/repeat", json={"field": "params.epochs", "value": "3"}))
    assert made["name"] == "qwen-a-epochs" and made["source"] == "qwen-a" and made["args"]["epochs"] == 3
    folder = page_catalog.configs_folder(page.settings)
    assert run_config.load_file(folder / "qwen-a-epochs.yaml") == made["args"]
    assert [row["name"] for row in _ok(page.client.get("/api/training/catalog"))["configs"]] == ["qwen-a-epochs"]
    refused = page.client.post("/api/training/runs/qwen-a/repeat", json={"field": "tokens_per_s", "value": 1})
    assert refused.status_code == 400 and "not a setting" in refused.json()["detail"]
    taken = page.client.post("/api/training/runs/qwen-a/repeat", json={"field": "epochs", "value": 4,
                                                                       "name": "qwen-a-epochs"})
    assert taken.status_code == 409
    assert page.client.post("/api/training/runs/nothing-1/repeat", json={"field": "epochs", "value": 4}).status_code == 404
    assert page.started == []                                                    # nothing ever starts


def test_a_network_client_cannot_compare_or_repeat(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("192.168.1.50", 50000)) as client:
        assert client.get("/api/training/runs/compare", params={"ids": "a,b"}).status_code in (401, 403)
        assert client.post("/api/training/runs/a/repeat", json={"field": "epochs", "value": 3}).status_code in (401, 403)
