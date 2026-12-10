"""
FEAT-4: publish to Hugging Face (engine/domains/science/mlresearch/model_hub/publish.py), offline with a fake HfApi:
only what is inside the training folder, never the training leftovers or a key, a card written when there is none, a
dataset's personal data found and a public upload of it refused unless acknowledged, private by default, the token
switch respected, and the token never in a job's state or error.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from engine.domains.science.mlresearch.model_hub import hub_token, publish

TOKEN = "hf_" + "AbCdEfGhIjKlMnOp" * 2


@pytest.fixture()
def training(tmp_path, monkeypatch):
    root = tmp_path / "training"
    adapter = root / "lora" / "run-1" / "adapter"
    adapter.mkdir(parents=True)
    (adapter / "adapter_model.safetensors").write_bytes(b"\0" * 2048)
    (adapter / "adapter_config.json").write_text('{"r": 16}')
    (adapter / "tokenizer_config.json").write_text("{}")
    (adapter / "optimizer.pt").write_bytes(b"x")
    (adapter / "checkpoint-10").mkdir()
    (adapter / "checkpoint-10" / "model.bin").write_bytes(b"x")
    (adapter / ".env").write_text("HF_TOKEN=x")
    data = root / "datasets" / "chats"
    data.mkdir(parents=True)
    (data / "train.jsonl").write_text('{"text": "write to mario.rossi@example.com or +39 333 123 4567"}\n')
    monkeypatch.setattr("engine.domains.science.mlresearch.training.run_record.training_root", lambda settings: root)
    monkeypatch.setattr(hub_token, "upload_token", lambda settings: TOKEN)
    monkeypatch.setattr(hub_token, "state", lambda settings: {"enabled": True, "stored": True})
    return root, adapter, data


class FakeApi:
    calls: list = []

    def __init__(self, token):
        self.token = token

    def create_repo(self, repo_id, **options):
        FakeApi.calls.append(("create", repo_id, options))

    def upload_folder(self, **options):
        FakeApi.calls.append(("folder", options))

    def upload_file(self, **options):
        if options["path_in_repo"] == "README.md" and options["repo_id"].endswith("broken"):
            raise RuntimeError(f"401 for token {self.token}")
        FakeApi.calls.append(("file", options))


def _wait(publisher, job):
    for _ in range(200):
        state = publisher.get(job["id"])
        if state["state"] != "running":
            return state
        time.sleep(0.01)
    raise AssertionError("the upload never ended")


def test_the_plan_keeps_only_what_may_leave(training):
    root, adapter, data = training
    settings = SimpleNamespace()
    prepared = publish.plan(settings, adapter, "max/run-1-lora", "model", meta={"base_model": "Qwen/Qwen3-4B",
                                                                                  "adapter": True})
    assert [item["name"] for item in prepared["files"]] == ["adapter_config.json", "adapter_model.safetensors",
                                                           "tokenizer_config.json"]
    assert prepared["private"] is True and "base_model: Qwen/Qwen3-4B" in prepared["card"]
    assert prepared["url"] == "https://huggingface.co/max/run-1-lora" and prepared["personal_data"] == []
    for bad in ("max", "max/", "../x/y", "max/run 1"):
        with pytest.raises(publish.PublishProblem):
            publish.plan(settings, adapter, bad, "model")
    with pytest.raises(publish.PublishProblem):
        publish.plan(settings, root.parent, "max/x", "model")                     # outside the training folder
    with pytest.raises(publish.PublishProblem):
        publish.plan(settings, adapter / "optimizer.pt", "max/x", "model")
    dataset = publish.plan(settings, data, "max/chats", "dataset")
    assert dataset["url"] == "https://huggingface.co/datasets/max/chats"
    assert dataset["personal_data"] and "mario.rossi@example.com" not in str(dataset["personal_data"])


def test_uploads_private_or_acknowledged_and_never_show_the_token(training):
    _, adapter, data = training
    settings = SimpleNamespace()
    publisher = publish.Publisher(api_factory=FakeApi)
    FakeApi.calls = []

    async def run():
        model = await publisher.start(settings, publish.plan(settings, adapter, "max/run-1-lora", "model"))
        public_data = publish.plan(settings, data, "max/chats", "dataset", private=False)
        with pytest.raises(publish.PublishProblem):
            await publisher.start(settings, public_data)
        acknowledged = await publisher.start(settings, public_data, accept_warnings=True)
        broken = await publisher.start(settings, publish.plan(settings, adapter, "max/broken", "model"))
        return model, acknowledged, broken

    model, acknowledged, broken = asyncio.run(run())
    assert _wait(publisher, model)["state"] == "done" and _wait(publisher, acknowledged)["state"] == "done"
    failed = _wait(publisher, broken)
    assert failed["state"] == "failed" and TOKEN not in failed["error"] and "***" in failed["error"]
    creates = [call for call in FakeApi.calls if call[0] == "create"]
    assert ("create", "max/run-1-lora", {"private": True, "repo_type": "model", "exist_ok": True}) in creates
    folder = next(call[1] for call in FakeApi.calls if call[0] == "folder" and call[1]["repo_id"] == "max/run-1-lora")
    assert "optimizer.pt" not in folder["allow_patterns"] and ".env" not in folder["allow_patterns"]
    assert all(TOKEN not in str(job) for job in publisher._jobs.values())


def test_off_until_the_token_is_on(tmp_path, monkeypatch):
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path), integrations={})
    monkeypatch.undo()
    with pytest.raises(hub_token.TokenOff):
        hub_token.upload_token(settings)


def test_the_routes_plan_and_refuse_while_the_token_is_off(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.domains.science.mlresearch.training.run_record import training_root
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        root = training_root(client.app.state.services.settings)
        adapter = root / "lora" / "r-1" / "adapter"
        adapter.mkdir(parents=True)
        (adapter / "adapter_model.safetensors").write_bytes(b"\0" * 64)
        body = {"source": str(adapter), "repo_id": "max/r-1-lora", "kind": "model"}
        plan = client.post("/api/model-hub/publish/plan", json=body).json()
        assert plan["files"] == [{"name": "adapter_model.safetensors", "size": 64}] and plan["private"] is True
        assert plan["token"] == {"enabled": False, "stored": False}
        assert client.post("/api/model-hub/publish/plan", json={**body, "repo_id": "bad"}).status_code == 400
        locked = client.post("/api/model-hub/publish", json=body)        # PC-5.3: no evaluation gate verdict yet
        assert locked.status_code == 423 and "evaluation gate" in locked.json()["detail"]
        anyway = {**body, "anyway": True}                                # the owner's "publish anyway"
        assert client.post("/api/model-hub/publish", json=anyway).status_code == 409           # the token is off
        assert client.get("/api/model-hub/publish/nothing").status_code == 404
        network = TestClient(client.app, client=("192.168.1.40", 50000))
        assert network.post("/api/model-hub/publish/plan", json=body).status_code in (401, 403)
