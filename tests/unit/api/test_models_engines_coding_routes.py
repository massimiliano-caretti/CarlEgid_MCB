"""
The coding model proposal of Settings > Models and engines (engine/api/routes/system/models_engines.py,
engine/api/coding_model_proposal.py) with fakes: today's two coding bench runs (tests/fixtures/coding_bench) in the
test's data folder, the 35B installed, this machine's facts, its GPU and the memory estimate faked (no Ollama, no
nvidia-smi, no GPU). The page carries the proposal with both models' numbers and reading writes nothing; Accept writes
router.agent_model with the page's guarded path and gives it to the running router; Dismiss hides it until a new run;
a stale id is refused; a model too big for the machine is never proposed; without results nothing more is read.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "coding_bench" / "results.jsonl"
CANDIDATE, CURRENT = "qwen3.6-35b-a3b", "qwen3.5:9b"
MEASURED_HERE = {"cpu": "12th Gen Intel(R) Core(TM) i7-12700H", "threads": 20, "ram_gb": 62, "arch": "x86_64",
                 "os": "Linux"}
BASE = "/api/models-and-engines"


@pytest.fixture()
def client(isolated_settings, monkeypatch):
    from engine.api import coding_model_proposal
    from engine.llm.residency import gpu_memory
    from engine.main import create_app

    monkeypatch.setattr(coding_model_proposal, "machine", lambda: dict(MEASURED_HERE))
    monkeypatch.setattr(gpu_memory, "query_ram_memory", lambda: {"total_mb": 63488, "available_mb": 40000})
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as test_client:
        services = app.state.services
        asked: list = []
        needed = {"mb": 19000}

        async def available():
            return True

        async def loaded(max_age=0):
            return []

        async def show(model):
            return {"modelfile": "FROM /nonexistent/blob"}

        async def tags():
            return [{"name": name, "size": 1000, "details": {}}
                    for name in ("qwen3.5:4b", CURRENT, "bge-m3", CANDIDATE)]

        async def gpu(fresh=False):
            asked.append("gpu")
            return gpu_memory.GpuMemory(total_mb=8192, used_mb=0, free_mb=8192, available=True)

        async def fit_estimate(model, context, model_info=None):
            asked.append(("fit", model.name, context))
            return {"needed_mb": needed["mb"]}

        services.ollama.is_available, services.ollama.loaded_models = available, loaded
        services.ollama.show_model, services.ollama.list_models = show, tags
        services.memory_planner.gpu, services.memory_planner.fit_estimate = gpu, fit_estimate
        yield test_client, services, asked, needed


def measured(services, path: Path = FIXTURE) -> Path:
    bench = services.settings.paths.data_dir / "bench"
    bench.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, bench / "results.jsonl")
    return bench / "results.jsonl"


def local_file():
    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path

    return local_config_path(config_file())


def test_no_results_no_proposal_and_nothing_else_read(client):
    test_client, services, asked, _ = client
    body = test_client.get(BASE).json()
    assert body["coding_proposal"] is None and asked == []          # no GPU query, no estimate
    assert test_client.post(f"{BASE}/coding-proposal/0123456789abcdef/accept").status_code == 409
    assert services.settings.router.agent_model == CURRENT


def test_the_page_proposes_the_model_measured_better_and_writes_nothing(client):
    test_client, services, asked, _ = client
    measured(services)
    found = test_client.get(BASE).json()["coding_proposal"]
    assert found["model"] == CANDIDATE and found["key"] == "router.agent_model" and found["suite"] == "v2"
    assert (found["current"]["model"], found["current"]["passed"], found["current"]["false_done"],
            found["current"]["median_s"]) == (CURRENT, 11, 7, 549.5)
    assert (found["candidate"]["passed"], found["candidate"]["false_done"], found["candidate"]["median_s"],
            found["tasks"]) == (25, 2, 294.0, 28)
    assert found["fit"] == {"where": "split", "needed_mb": 19000, "gpu_mb": 8192, "ram_mb": 57139}
    assert ("fit", CANDIDATE, 32768) in asked                        # the coding context of the model guide
    data = services.settings.paths.data_dir
    assert not (data / "settings_backups").exists() and not (data / "coding_model_proposal.json").exists()
    assert services.settings.router.agent_model == CURRENT
    services.settings.router.enabled = False                         # the coding row is no longer router.agent_model
    assert test_client.get(BASE).json()["coding_proposal"] is None


def test_accept_writes_the_coding_model_and_the_router_takes_it(client):
    test_client, services, _, _ = client
    measured(services)
    found = test_client.get(BASE).json()["coding_proposal"]
    answer = test_client.post(f"{BASE}/coding-proposal/{found['id']}/accept")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["written"] == "router.agent_model" and (body["backup"] is None or "settings_backups" in body["backup"])
    assert services.settings.router.agent_model == CANDIDATE and services.router.agent_model == CANDIDATE
    assert yaml.safe_load(local_file().read_text(encoding="utf-8"))["router"]["agent_model"] == CANDIDATE
    assert body["coding_proposal"] is None                           # the 9B is never proposed back
    assert next(row for row in body["tasks"] if row["task"] == "coding")["model"] == CANDIDATE
    saved = json.loads((services.settings.paths.data_dir / "coding_model_proposal.json").read_text(encoding="utf-8"))
    assert saved["decisions"][found["id"]]["status"] == "accepted"
    assert saved["decisions"][found["id"]]["current"] == CURRENT
    again = test_client.post(f"{BASE}/coding-proposal/{found['id']}/accept")
    assert again.status_code == 409                                  # no longer the page's proposal


def test_dismiss_hides_it_until_new_results_arrive(client):
    test_client, services, _, _ = client
    results = measured(services)
    found = test_client.get(BASE).json()["coding_proposal"]
    body = test_client.post(f"{BASE}/coding-proposal/{found['id']}/dismiss").json()
    assert body["coding_proposal"] is None and body["written"] == "" and body["backup"] is None
    assert services.settings.router.agent_model == CURRENT
    assert not local_file().exists() or "agent_model" not in local_file().read_text(encoding="utf-8")
    assert test_client.get(BASE).json()["coding_proposal"] is None
    rows = [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines()]
    newer = [{**row, "run": "20261209_090000"} for row in rows if row["label"] == "moe35b-gm"]
    with results.open("a", encoding="utf-8") as handle:
        handle.write("".join(json.dumps(row) + "\n" for row in newer))
    back = test_client.get(BASE).json()["coding_proposal"]
    assert back is not None and back["id"] != found["id"] and back["candidate"]["run"] == "20261209_090000"


def test_a_model_too_big_for_this_computer_is_never_proposed(client):
    test_client, services, _, needed = client
    measured(services)
    needed["mb"] = 8192 + 57139 + 1
    assert test_client.get(BASE).json()["coding_proposal"] is None
    needed["mb"] = 6000
    assert test_client.get(BASE).json()["coding_proposal"]["fit"]["where"] == "gpu"


def test_owner_only(client):
    test_client, services, _, _ = client
    measured(services)
    lan = TestClient(test_client.app, client=("192.168.1.50", 50001))
    signed = lan.post("/api/auth/register", json={"username": "network_user", "password": "segreta123-test-passphrase"})
    headers = {"Authorization": f"Bearer {signed.json()['token']}"}
    for action in ("accept", "dismiss"):
        assert lan.post(f"{BASE}/coding-proposal/0123/{action}", headers=headers).status_code == 403
    assert services.settings.router.agent_model == CURRENT
