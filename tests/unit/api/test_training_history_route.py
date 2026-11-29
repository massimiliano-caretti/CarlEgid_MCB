"""
FEAT-1: the live charts of the Training page (GET /api/training/runs/{handle}/history) through the real engine under
the response-contract guard: an unknown run is a 404, a run that wrote nothing yet gives no point, each poll gives only
the readings after the offset it was handed; a network client is refused. The page side: the overfitting note.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from engine.domains.science.mlresearch.training import run_record
from engine.domains.science.mlresearch.training import run_files as files
from tests.unit.api.test_training_routes import page  # noqa: F401
from tests.unit.api.test_web_contracts_owner_devices import _ok
from tests.unit.domains.science.mlresearch.test_ml_train_lora import folders, lora  # noqa: F401


def test_each_poll_gives_only_the_new_readings(page):  # noqa: F811
    assert page.client.get("/api/training/runs/nothing-1/history").status_code == 404
    root = run_record.runs_root(page.settings)
    files.write_json(root / "r-1" / files.RUN, {"status": files.RUNNING})
    assert _ok(page.client.get("/api/training/runs/r-1/history")) == {"points": [], "next": 0}
    history = root / "r-1" / "metrics" / "history.jsonl"
    history.parent.mkdir(parents=True)
    history.write_text("".join(json.dumps({"step": s, "train/loss": 2.0 / s}) + "\n" for s in (1, 2)))
    first = _ok(page.client.get("/api/training/runs/r-1/history"))
    assert [p["step"] for p in first["points"]] == [1, 2] and first["next"] == history.stat().st_size
    with open(history, "a") as handle:
        handle.write(json.dumps({"step": 3, "eval/loss": 0.9}) + "\n")
    second = _ok(page.client.get(f"/api/training/runs/r-1/history?since={first['next']}"))
    assert second["points"] == [{"step": 3, "eval/loss": 0.9}]


def test_a_network_client_cannot_read_them(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("192.168.1.50", 50000)) as client:
        assert client.get("/api/training/runs/r-1/history").status_code in (401, 403)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_the_overfitting_note_needs_a_rising_validation_and_a_falling_training_loss(tmp_path):
    script = tmp_path / "check.mjs"
    script.write_text("""
globalThis.window = globalThis; globalThis.document = { documentElement: {} };
const { overfitting } = await import(process.argv[2]);
const train = [1, 2, 3, 4, 5, 6, 7, 8].map((x) => ({ x, y: 2 - x / 10 }));
const pts = (ys) => ys.map((y, i) => ({ x: i * 2 + 1, y }));
console.log(JSON.stringify([overfitting(train, pts([1.0, 1.1, 1.2, 1.3])), overfitting(train, pts([1.0, 0.9, 1.2, 1.3])),
  overfitting(train.map((p) => ({ x: p.x, y: p.x })), pts([1.0, 1.1, 1.2, 1.3])), overfitting(train, pts([1.1, 1.2]))]));
""")
    module = (files.__file__.split("/engine/")[0] + "/interface/js/components/training_charts.js")
    done = subprocess.run(["node", str(script), "file://" + module], capture_output=True, text=True, timeout=60)
    if "Cannot find module" in done.stderr or "ERR_MODULE_NOT_FOUND" in done.stderr:
        pytest.skip("the page modules need the browser")
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [True, False, False, False]
