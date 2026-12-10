"""
UNS-1: the Training page's routes through the real engine (under the response-contract guard), with the fine-tuning
fakes of test_ml_train_lora.py (an 8 GB GPU, a complete training environment, no process ever started): the catalogue,
the plan, a start that asks first (428 without the page's confirmation) and then runs the chat's own finetune_run
start, a start while a run holds the GPU joining the queue, stop / resume / status / export through the same tools,
the YAML configurations (a new file, replaced only with overwrite), and a network client refused everywhere.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.domains.science.mlresearch.training import page_catalog, run_queue, run_record
from engine.domains.science.mlresearch.training import run_files as files
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok
from tests.unit.domains.science.mlresearch.test_ml_train_lora import folders, lora  # noqa: F401


@pytest.fixture
def page(isolated_settings, lora, folders, monkeypatch, tmp_path):  # noqa: F811
    """The owner's client, the page's catalogue on this test's folders and the shells' start recorded."""
    started = []
    models = tmp_path / "models"
    monkeypatch.setattr(page_catalog, "model_roots", lambda settings: [models])
    monkeypatch.setattr("engine.domains.science.mlresearch.training.lease_keeper.keep_lease",
                        lambda services, run_dir, alive: None)

    async def one_gpu():                                    # PC-5.2: never this computer's own nvidia-smi
        return [{"index": 0, "name": "RTX", "total_mb": 8192}]

    monkeypatch.setattr("engine.llm.training.devices.detect_gpus", one_gpu)
    with _client() as client:
        async def start_background(conversation, name, command, cwd, log_dir, plan=None):
            started.append({"conversation": conversation, "command": command})
            return SimpleNamespace(process=SimpleNamespace(pid=4_194_305, returncode=None),   # never a live PID
                                   log_path=log_dir / f"{name}.log")

        monkeypatch.setattr(client.app.state.services.shells, "start_background", start_background)
        base, data = folders
        yield SimpleNamespace(client=client, started=started, args={"base_model": str(base), "data": str(data)},
                              settings=isolated_settings, models=models, base=base)
    run_queue._worker = None


def test_the_catalogue_offers_the_models_datasets_and_every_field(page):
    page.models.mkdir()
    (page.models / "tiny").symlink_to(page.base, target_is_directory=True)
    catalog = _ok(page.client.get("/api/training/catalog"))
    assert [row["name"] for row in catalog["models"]] == ["tiny"]
    assert {row["name"] for row in catalog["fields"]} >= {"learning_rate", "use_dora", "target_modules", "optimizer"}
    assert catalog["defaults"] == {"rank": 16, "epochs": 2, "max_seq": 0, "seed": 42} and catalog["configs"] == []


def test_plan_then_a_start_that_asks_first_and_runs_the_chats_own_tool(page):
    planned = _ok(page.client.post("/api/training/plan", json={"args": {**page.args, "lora_dropout": 0.1, "rank": ""}}))
    assert planned["operation"] == "plan" and planned["plan"]["ok"] and planned["hyper"] == {"lora_dropout": 0.1}
    refused = page.client.post("/api/training/plan", json={"args": {**page.args, "learning_rate": 5}})
    assert refused.status_code == 409 and "learning_rate: between" in refused.json()["detail"]
    asked = page.client.post("/api/training/start", json={"args": page.args})
    assert asked.status_code == 428 and "Fine-tuning: start" in asked.json()["detail"] and page.started == []
    done = _ok(page.client.post("/api/training/start", json={"args": page.args, "confirm": True}))
    assert done["started"]["operation"] == "start" and len(page.started) == 1
    assert "--train" in page.started[0]["command"]
    state = _ok(page.client.get("/api/training/state"))
    assert [row["handle"] for row in state["runs"]] == [done["started"]["handle"]] and state["queue"] == []


def test_a_start_while_a_run_holds_the_gpu_joins_the_queue(page):
    root = run_record.runs_root(page.settings)
    files.write_json(root / "busy-1" / files.RUN, {"status": files.RUNNING})
    files.write_json(root / "busy-1" / files.HOST, {"pid": os.getpid()})
    bad = page.client.post("/api/training/start", json={"args": {**page.args, "lora_alpha": 0}, "confirm": True})
    assert bad.status_code == 400 and "lora_alpha" in bad.json()["detail"]
    queued = _ok(page.client.post("/api/training/start", json={"args": page.args, "confirm": True}))["queued"]
    assert queued["state"] == "waiting" and page.started == []
    state = _ok(page.client.get("/api/training/state"))
    assert state["active"] == "busy-1" and [entry["id"] for entry in state["queue"]] == [queued["id"]]
    assert _ok(page.client.delete(f"/api/training/queue/{queued['id']}"))["removed"] is True
    assert page.client.delete(f"/api/training/queue/{queued['id']}").status_code == 404
    stopped = _ok(page.client.post("/api/training/runs/busy-1/stop"))
    assert stopped["requested"] is True and (root / "busy-1" / files.STOP_REQUEST).is_file()
    assert _ok(page.client.get("/api/training/runs/busy-1"))["status"] == files.RUNNING
    assert page.client.post("/api/training/runs/nope/stop").status_code == 409


def test_resume_and_an_export_run_ask_first(page):
    root = run_record.runs_root(page.settings)
    (root / "old-1" / files.CHECKPOINTS / "checkpoint-8").mkdir(parents=True)
    files.write_json(root / "old-1" / files.RUN, {"status": files.STOPPED, "reason": "stopped by the owner"})
    files.write_json(root / "old-1" / files.PLAN, {"python": "/env/bin/python", "limits": {}})
    assert page.client.post("/api/training/runs/old-1/resume", json={}).status_code == 428
    resumed = _ok(page.client.post("/api/training/runs/old-1/resume", json={"confirm": True}))
    assert resumed["from_checkpoint"] == "checkpoint-8" and len(page.started) == 1
    asked = page.client.post("/api/training/runs/old-1/export", json={"run": True, "ollama_base": "qwen2.5:0.5b"})
    assert asked.status_code == 428


def test_the_checkpoints_and_a_checkpoint_export_through_the_page(page, monkeypatch):
    """UNS-7: the picker's list and an export of a checkpoint (planned: nothing runs) through the chat's own tools."""
    import importlib
    import json

    root = run_record.runs_root(page.settings)
    folder = root / "old-2" / files.CHECKPOINTS / "checkpoint-8"
    folder.mkdir(parents=True)
    (folder / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": str(page.base)}))
    (folder / "trainer_state.json").write_text(json.dumps({"log_history": [{"loss": 1.2, "step": 8},
                                                                           {"eval_loss": 1.1, "step": 8}]}))
    files.write_json(root / "old-2" / files.RUN, {"status": files.STOPPED})
    files.write_json(root / "old-2" / files.PLAN, {"python": "/env/bin/python", "base_model": str(page.base)})
    lora_ollama = importlib.import_module("lora_ollama")
    monkeypatch.setattr(importlib.import_module("lora_export"), "find_llamacpp", lambda binary="": lora_ollama.LlamaCpp())
    listed = _ok(page.client.get("/api/training/runs/old-2/checkpoints"))
    assert listed["operation"] == "checkpoints" and listed["best"] == "checkpoint-8"
    assert listed["checkpoints"][0]["eval_loss"] == 1.1 and listed["export"]["imatrix"] is False
    planned = _ok(page.client.post("/api/training/runs/old-2/export", json={
        "ollama_base": "qwen2.5:0.5b", "checkpoint": "best", "imatrix": False, "calibration": ""}))
    assert planned["checkpoint"]["name"] == "checkpoint-8" and planned["ran"] is False and page.started == []
    refused = page.client.post("/api/training/runs/old-2/export", json={"route": "merged", "quantize": "Q4_K_M",
                                                                        "checkpoint": "best", "imatrix": True})
    assert refused.status_code == 409 and "imatrix" in refused.json()["detail"]


def test_configurations_load_save_and_replace_only_with_consent(page):
    text = _ok(page.client.post("/api/training/config/dump", json={"args": {**page.args, "rank": 8, "use_rslora": True,
                                                                             "weight_decay": ""}}))["text"]
    assert "use_rslora: true" in text and "weight_decay" not in text
    parsed = _ok(page.client.post("/api/training/config/parse", json={"text": text}))["args"]
    assert parsed == {**page.args, "rank": 8, "use_rslora": True}
    assert page.client.post("/api/training/config/parse", json={"text": "rank: [1"}).status_code == 400
    saved = _ok(page.client.post("/api/training/config/save", json={"name": "small", "args": parsed}))
    assert saved["name"] == "small"
    again = page.client.post("/api/training/config/save", json={"name": "small", "args": {"rank": 4}})
    assert again.status_code == 409
    assert _ok(page.client.get("/api/training/config/small"))["args"]["rank"] == 8        # untouched
    _ok(page.client.post("/api/training/config/save", json={"name": "small", "args": {"rank": 4}, "overwrite": True}))
    assert _ok(page.client.get("/api/training/config/small"))["args"] == {"rank": 4}
    assert page.client.get("/api/training/config/missing").status_code == 404
    assert [row["name"] for row in _ok(page.client.get("/api/training/catalog"))["configs"]] == ["small"]
    root = run_record.runs_root(page.settings)
    (root / "r-1").mkdir(parents=True)
    files.write_json(root / "r-1" / files.RUN, {"status": files.FINISHED})
    assert page.client.get("/api/training/runs/r-1/config").status_code == 404
    (root / "r-1" / "run_config.yaml").write_text(text)
    assert _ok(page.client.get("/api/training/runs/r-1/config"))["args"]["rank"] == 8


def test_the_devices_choice_is_offered_planned_and_passed_only_when_chosen(page):
    """PC-5.2: one GPU here: This GPU, the others with their reason; a Devices choice reaches the plan and the start
    command, a run left alone keeps the command of before; a YAML configuration keeps the choice."""
    offered = _ok(page.client.get("/api/training/catalog"))["devices"]
    assert offered["count"] == 1 and offered["default"] == "this_gpu"
    assert [(m["id"], m["available"], m["reason"]) for m in offered["modes"]] == [
        ("this_gpu", True, ""), ("all_gpus", False, "one_gpu"), ("machines", False, "no_machines")]
    planned = _ok(page.client.post("/api/training/plan", json={"args": {**page.args, "devices": "all_gpus"}}))
    assert planned["plan"]["world_size"] == 1 and "join" not in planned             # one GPU: one process
    several = page.client.post("/api/training/plan", json={"args": {**page.args, "devices": "machines"}})
    assert several.status_code == 200 and "no computers listed" in several.json()["plan"]["reason"]
    assert page.client.post("/api/training/plan", json={"args": {**page.args, "devices": "cluster"}}).status_code \
        in (400, 409, 422)
    _ok(page.client.post("/api/training/start", json={"args": {**page.args, "devices": "all_gpus",
                                                                "strategy": "fsdp"}, "confirm": True}))
    assert "--devices all_gpus --strategy fsdp --train" in page.started[0]["command"]
    text = _ok(page.client.post("/api/training/config/dump", json={"args": {"devices": "machines"}}))["text"]
    assert "devices: machines" in text
    assert page.client.post("/api/training/config/parse", json={"text": "devices: cluster\n"}).status_code == 400


def test_a_network_client_is_refused(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("192.168.1.50", 50000)) as client:
        for method, path in (("get", "/api/training/catalog"), ("get", "/api/training/state"),
                             ("post", "/api/training/start")):
            assert getattr(client, method)(path).status_code in (401, 403)
