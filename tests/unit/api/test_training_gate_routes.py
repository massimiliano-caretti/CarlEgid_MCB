"""
PC-5.3: the evaluation gate's routes through the real engine (under the response-contract guard) with fakes only: a
scripted Ollama (base, tuned, a judge preferring the tuned model), a fake benchmark, the Model Arena's fake residency.
The catalogue lists the chat models and the benchmarks; a gate asks first (428 with what would run), refuses while a
chat turn runs, then runs in the background and its verdict and samples come back with the run; the export that runs
and the Hub publishing of the run are locked (423) without a "better" verdict unless the page sends `anyway`; the
automatic start happens only with mlresearch.training_gate_auto on; a network client is refused everywhere.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.domains.science.mlresearch.training import gate_job, gate_rule, gate_samples, run_record
from engine.domains.science.mlresearch.training import run_files as files
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok
from tests.unit.domains.science.mlresearch.training.test_gate_job import CASES, ScriptedOllama
from tests.unit.llm.model_arena.fakes import GB, FakeInfo, FakeResidency

BODY = {"base_model": "base:1b", "tuned_model": "tuned:1b", "judge_model": "judge:8b", "source": "eval",
        "benchmark": "smoke", "prompts": 10}


@pytest.fixture
def page(isolated_settings, monkeypatch, tmp_path):
    fake = ScriptedOllama(loaded=[{"name": "chat:9b", "size": 6 * GB, "size_vram": 6 * GB, "context_length": 16384}])
    infos = [FakeInfo("base:1b"), FakeInfo("tuned:1b"), FakeInfo("judge:8b"), FakeInfo("chat:9b"),
             FakeInfo("nomic-embed-text", capabilities=["embedding"])]
    monkeypatch.setattr(gate_samples, "benchmark_cases", lambda name: list(CASES) if name else [])
    monkeypatch.setattr(gate_samples, "case_prompt", lambda case: f"CASE {case['answer']}")
    monkeypatch.setattr(gate_samples, "grade", lambda case, answer, truncated=False: {
        "id": case["id"], "status": "PASSED" if answer == f"Answer: {case['answer']}" else "FAILED", "got": answer})
    gate_job._JOB.clear()
    with _client() as client:
        services = client.app.state.services
        for name in ("loaded_models", "unload_model", "chat", "chat_stream", "is_available"):
            monkeypatch.setattr(services.ollama, name, getattr(fake, name))
        monkeypatch.setattr(services.ollama, "_loaded_context", fake._loaded_context)
        small = FakeResidency(fake, capacity=1)
        for name in ("can_coexist", "fits_alongside"):
            monkeypatch.setattr(services.residency, name, getattr(small, name))

        async def list_models(check: bool = False):
            return list(infos)

        monkeypatch.setattr(services.models, "list_models", list_models)
        chats: list[str] = []
        monkeypatch.setattr(client.app.state.chat_runner, "active_conversations", lambda *a, **k: list(chats))
        root = run_record.runs_root(services.settings)
        run = root / "run-1"
        data = tmp_path / "set"
        data.mkdir()
        rows = [{"messages": [{"role": "user", "content": f"q{i}"}, {"role": "assistant", "content": f"a{i}"}]}
                for i in range(10)]
        (data / "validation.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        files.write_json(run / files.RUN, {"status": files.FINISHED})
        files.write_json(run / files.PLAN, {"data_dir": str(data), "python": "/env/bin/python"})
        (run / files.ADAPTER).mkdir()
        yield SimpleNamespace(client=client, fake=fake, chats=chats, run=run, settings=services.settings)
    gate_job._JOB.clear()


def _finish(page) -> None:
    """Waits for the background gate on the client's own event loop (the TestClient's portal)."""
    page.client.portal.call(gate_job.wait_finished)


def test_the_catalogue_and_a_gate_that_asks_first_then_runs(page):
    catalog = _ok(page.client.get("/api/training/gate/catalog"))
    assert [m["name"] for m in catalog["models"]] == ["base:1b", "chat:9b", "judge:8b", "tuned:1b"]
    assert {b["id"] for b in catalog["benchmarks"]} >= {"smoke"} and catalog["settings"]["auto"] is False
    view = _ok(page.client.get("/api/training/runs/run-1/gate"))
    assert view["record"] is None and view["lock"]["allowed"] is False and view["sources"] == {"holdout": 0, "eval": 10}
    assert view["has_adapter"] is True and view["job"] is None
    asked = page.client.post("/api/training/runs/run-1/gate", json=BODY)
    assert asked.status_code == 428 and "10 prompts and 2 benchmark cases" in asked.json()["detail"]
    page.chats.append("c1")
    busy = page.client.post("/api/training/runs/run-1/gate", json={**BODY, "confirm": True})
    assert busy.status_code == 409 and "chat turn" in busy.json()["detail"]
    page.chats.clear()
    assert page.client.post("/api/training/runs/run-1/gate", json={**BODY, "judge_model": "base:1b",
                                                                   "confirm": True}).status_code == 400
    assert page.client.post("/api/training/runs/nope/gate", json={**BODY, "confirm": True}).status_code == 404
    started = _ok(page.client.post("/api/training/runs/run-1/gate", json={**BODY, "confirm": True}))
    assert started["job"]["running"] is True and started["job"]["run"] == "run-1"
    _finish(page)
    view = _ok(page.client.get("/api/training/runs/run-1/gate"))
    assert view["record"]["verdict"] == "better" and len(view["record"]["samples"]) == 10
    assert view["lock"] == {"allowed": True, "verdict": "better", "code": "better"} and view["job"]["running"] is False
    gates = _ok(page.client.get("/api/training/gates"))
    assert gates["gates"]["run-1"]["verdict"] == "better" and gates["started"] == ""
    assert _ok(page.client.post("/api/training/gate/stop"))["stopped"] is False


def test_the_export_and_the_hub_publishing_wait_for_a_better_verdict(page):
    body = {"route": "adapter", "ollama_base": "qwen3:1.7b", "run": True, "confirm": True}
    locked = page.client.post("/api/training/runs/run-1/export", json=body)
    assert locked.status_code == 423 and "no gate result yet" in locked.json()["detail"]
    assert page.client.post("/api/training/runs/run-1/export", json={**body, "anyway": True}).status_code != 423
    planned = page.client.post("/api/training/runs/run-1/export", json={**body, "run": False, "confirm": False})
    assert planned.status_code != 423                                    # planning is never locked
    publish = {"source": str(page.run / files.ADAPTER), "repo_id": "max/run-1", "kind": "model"}
    hub = page.client.post("/api/model-hub/publish", json=publish)
    assert hub.status_code == 423 and "evaluation gate" in hub.json()["detail"]
    gate_rule.write_record(page.run, {"status": "finished", "verdict": "inconclusive", "code": "not_significant"})
    refused = page.client.post("/api/training/runs/run-1/export", json=body)
    assert refused.status_code == 423 and "inconclusive (not_significant)" in refused.json()["detail"]
    gate_rule.write_record(page.run, {"status": "finished", "verdict": "better", "code": "better"})
    assert page.client.post("/api/training/runs/run-1/export", json=body).status_code != 423
    assert page.client.post("/api/model-hub/publish", json=publish).status_code != 423


def test_the_automatic_start_only_when_the_setting_is_on(page, monkeypatch):
    page.settings.mlresearch.training_gate_judge_model = "judge:8b"
    files.write_json(page.run / "export" / "export.json", {"status": "finished", "name": "tuned:1b",
                                                           "ollama_base": "base:1b"})
    assert _ok(page.client.get("/api/training/gates"))["started"] == ""
    monkeypatch.setattr(page.settings.mlresearch, "training_gate_auto", True)
    monkeypatch.setattr(page.settings.mlresearch, "training_gate_prompts", 10)
    page.chats.append("c1")
    assert _ok(page.client.get("/api/training/gates"))["started"] == ""          # never while a chat turn runs
    page.chats.clear()
    gates = _ok(page.client.get("/api/training/gates"))
    assert gates["started"] == "run-1" and gates["job"]["models"]["judge"] == "judge:8b"
    _finish(page)
    assert gate_rule.read_record(page.run)["request"]["source"] == "eval"      # no frozen set: the eval split
    assert _ok(page.client.get("/api/training/gates"))["started"] == ""          # one gate per run


def test_a_network_client_is_refused(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("192.168.1.40", 50000)) as network:
        for method, path in (("get", "/api/training/gates"), ("get", "/api/training/gate/catalog"),
                             ("get", "/api/training/runs/run-1/gate"), ("post", "/api/training/gate/stop")):
            assert getattr(network, method)(path).status_code in (401, 403)
        assert network.post("/api/training/runs/run-1/gate", json=BODY).status_code in (401, 403)
    assert asyncio.iscoroutinefunction(gate_job.wait_finished)
