"""
UNS-10: the Training page's "Open logs" (GET /api/training/runs/{handle}/logs) through the real engine under the
response-contract guard: an unknown run is a 404, a run without logs says so (empty folder), a run with TensorBoard
files gives the folder and the tensorboard command; a network client is refused. Nothing is run.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from engine.domains.science.mlresearch.training import run_record
from engine.domains.science.mlresearch.training import run_files as files
from tests.unit.api.test_training_routes import page  # noqa: F401
from tests.unit.api.test_web_contracts_owner_devices import _ok
from tests.unit.domains.science.mlresearch.test_ml_train_lora import folders, lora  # noqa: F401


def test_open_logs_gives_the_folders_and_the_command(page):  # noqa: F811
    assert page.client.get("/api/training/runs/nothing-1/logs").status_code == 404
    root = run_record.runs_root(page.settings)
    files.write_json(root / "r-1" / files.RUN, {"status": files.FINISHED})
    assert _ok(page.client.get("/api/training/runs/r-1/logs")) == {"folder": "", "tensorboard": "", "wandb": "",
                                                                   "commands": []}
    (root / "r-1" / "logs" / "tensorboard").mkdir(parents=True)
    (root / "r-1" / "logs" / "wandb").mkdir()
    logs = _ok(page.client.get("/api/training/runs/r-1/logs"))
    assert logs["folder"].endswith("r-1/logs") and logs["wandb"].endswith("logs/wandb")
    assert logs["commands"] == [f'tensorboard --logdir "{logs["tensorboard"]}"']


def test_a_network_client_cannot_read_them(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("192.168.1.50", 50000)) as client:
        assert client.get("/api/training/runs/r-1/logs").status_code in (401, 403)
