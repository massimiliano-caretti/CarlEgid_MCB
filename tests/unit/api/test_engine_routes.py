"""
The engine selector's routes (engine/api/routes/system/model_providers.py engines_router), with fakes (no Ollama, no
process, no GPU): off by default (the engines and the options are read, nothing is changed or started); on, a user's
choice is stored for him only, a choice the engine cannot serve is refused with its reason; start / stop are the
owner's, only for colibrì, vLLM and Strata, and stop never touches a server CarlEgid did not start.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from engine.llm.engines.lifecycle import Outcome

SLASHED = "hf.co/unsloth/Qwen3-4B-GGUF:Q4_K_M"


@pytest.fixture()
def client(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as test_client:
        services = app.state.services

        async def available():
            return True

        async def loaded(max_age=0):
            return [{"name": "qwen3.5:9b", "size_vram": 3 * 1024 * 1024 * 1024}]

        async def show(model):
            return {"modelfile": "FROM /nonexistent/blob"}

        async def tags():
            return [{"name": "qwen3.5:9b", "size": 1000, "details": {}}, {"name": SLASHED, "size": 10, "details": {}}]

        services.ollama.is_available, services.ollama.loaded_models = available, loaded
        services.ollama.show_model, services.ollama.list_models = show, tags
        yield test_client, services


def fake_servers(services):
    from engine.llm.engines.registry import selector_of

    selector = selector_of(services)
    calls = []

    async def healthy(url):
        return False

    async def served(url, key=""):
        return []

    async def ensure(engine, model_id=""):
        calls.append(("start", engine))
        return Outcome(False, engine, "no model to start it with")

    async def stop(engine):
        calls.append(("stop", engine))
        return Outcome(False, engine, "not started by CarlEgid: left alone")

    selector.lifecycle.probe.healthy, selector.lifecycle.probe.served = healthy, served
    selector.lifecycle.ensure, selector.lifecycle.stop = ensure, stop

    async def no_vram():
        return {}

    selector._vram_by_pid = no_vram
    return selector, calls


def test_off_by_default_reads_but_never_changes(client):
    test_client, services = client
    _, calls = fake_servers(services)
    answer = test_client.get("/api/engines").json()
    assert answer["selector"] is False and answer["calibrated"] is False
    rows = {row["name"]: row for row in answer["engines"]}
    assert set(rows) == {"ollama", "llamacpp", "colibri", "vllm", "strata"}
    assert rows["strata"]["enabled"] is False and rows["strata"]["owned"] is None
    assert rows["ollama"]["running"] and rows["ollama"]["vram_mb"] == 3072 and rows["ollama"]["models"] == ["qwen3.5:9b"]
    assert rows["colibri"]["enabled"] is False and rows["colibri"]["owned"] is None
    engine = test_client.get("/api/models/qwen3.5:9b/engine").json()
    assert engine["preference"] == "auto" and engine["selector"] is False and engine["today"] == "ollama"
    options = {row["engine"]: row for row in engine["options"]}
    assert options["ollama"]["available"] and options["ollama"]["target"] == "qwen3.5:9b"
    assert not options["vllm"]["available"] and "Hugging Face" in options["vllm"]["reason"]
    assert not options["strata"]["available"] and options["strata"]["reason"]
    assert all(row["other_file"] == "" for row in engine["options"])
    assert engine["state"] == "ready" and engine["state_reason"] == ""                 # RT-3: listed by Ollama
    assert test_client.put("/api/models/qwen3.5:9b/engine", json={"engine": "ollama"}).status_code == 409
    assert test_client.post("/api/engines/colibri/start").status_code == 409 and calls == []
    from engine.llm.engines.preferences import FILE_NAME

    assert not (services.settings.paths.data_dir / FILE_NAME).exists()


def test_a_choice_is_stored_per_user_and_checked(client):
    test_client, services = client
    services.settings.engines.selector = True
    fake_servers(services)
    answer = test_client.put("/api/models/qwen3.5:9b/engine", json={"engine": "ollama"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["preference"] == "ollama"
    assert test_client.get("/api/models/qwen3.5:9b/engine").json()["preference"] == "ollama"
    refused = test_client.put("/api/models/qwen3.5:9b/engine", json={"engine": "colibri"})
    assert refused.status_code == 409 and "colibrì" in refused.text
    assert test_client.put("/api/models/qwen3.5:9b/engine", json={"engine": "tensorrt"}).status_code == 400
    assert test_client.put("/api/models/qwen3.5:9b/engine", json={"engine": "strata"}).status_code == 409
    back = test_client.put("/api/models/qwen3.5:9b/engine", json={"engine": "auto"}).json()
    assert back["preference"] == "auto"
    assert test_client.get("/api/models/no-such-model/engine").status_code == 404


def test_a_stopped_vllm_model_is_startable_with_its_mapping(client, tmp_path):
    """RT-3: the model its stopped server alone would list is "startable", with its runtime id and weights identity."""
    from engine.core.settings.models import VllmSettings

    test_client, services = client
    services.settings.engines.selector = True
    folder = tmp_path / "Qwen3-1.7B"
    folder.mkdir()
    services.settings.remote_models.vllm = VllmSettings(
        enabled=True, model_path=str(folder), model_id="qwen3-1.7b",
        start_command="/usr/bin/env vllm serve {model_path} --port {port} --served-model-name {model_id}")
    fake_servers(services)
    answer = test_client.get("/api/models/qwen3-1.7b@vllm/engine")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["state"] == "startable" and "not running" in body["state_reason"] and body["today"] == "vllm"
    vllm = {row["engine"]: row for row in body["options"]}["vllm"]
    assert vllm["available"] and vllm["startable"] and vllm["running"] is False
    assert vllm["target"] == "qwen3-1.7b@vllm" and vllm["weights"] == "hf:Qwen3-1.7B"
    unknown = test_client.get("/api/models/nobody@vllm/engine").json()
    assert unknown["state"] == "" and "does not serve nobody" in unknown["state_reason"]


def test_a_model_name_with_slashes(client):
    test_client, _ = client
    answer = test_client.get(f"/api/models/{SLASHED}/engine")
    assert answer.status_code == 200, answer.text
    assert answer.json()["model"] == SLASHED and answer.json()["today"] == "ollama"
    # the chat bar (browser, VS Code) sends the name with encodeURIComponent: "/" and ":" escaped
    from urllib.parse import quote

    encoded = test_client.get(f"/api/models/{quote(SLASHED, safe='')}/engine")
    assert encoded.status_code == 200 and encoded.json()["model"] == SLASHED, encoded.text


def test_start_and_stop_only_colibri_vllm_and_strata(client):
    test_client, services = client
    services.settings.engines.selector = True
    _, calls = fake_servers(services)
    assert test_client.post("/api/engines/ollama/start").status_code == 404
    started = test_client.post("/api/engines/colibri/start").json()
    assert started == {"ok": False, "engine": "colibri", "reason": "no model to start it with", "started": False,
                       "model_id": "", "cold": False}
    stopped = test_client.post("/api/engines/vllm/stop").json()
    assert not stopped["ok"] and "left alone" in stopped["reason"]
    assert test_client.post("/api/engines/strata/start").json()["engine"] == "strata"
    assert "left alone" in test_client.post("/api/engines/strata/stop").json()["reason"]
    assert calls == [("start", "colibri"), ("stop", "vllm"), ("start", "strata"), ("stop", "strata")]


def test_a_network_user_has_his_own_choice_and_never_a_server(client):
    test_client, services = client
    services.settings.engines.selector = True
    fake_servers(services)
    lan = TestClient(test_client.app, client=("192.168.1.50", 50001))
    signed = lan.post("/api/auth/register", json={"username": "network_user", "password": "segreta123-test-passphrase"})
    assert signed.status_code == 200, signed.text
    headers = {"Authorization": f"Bearer {signed.json()['token']}"}
    mine = lan.put("/api/models/qwen3.5:9b/engine", json={"engine": "ollama"}, headers=headers)
    assert mine.status_code == 200 and mine.json()["preference"] == "ollama"
    options = {row["engine"]: row for row in mine.json()["options"]}
    assert not options["colibri"]["available"] and "network" in options["colibri"]["reason"]
    assert lan.put("/api/models/qwen3.5:9b/engine", json={"engine": "colibri"}, headers=headers).status_code == 409
    assert test_client.get("/api/models/qwen3.5:9b/engine").json()["preference"] == "auto"     # the owner's: his own
    assert lan.get("/api/engines", headers=headers).status_code == 403


def test_owner_only_routes(client):
    from engine.main import create_app

    with TestClient(create_app(), client=("203.0.113.9", 50000)) as remote:
        assert remote.get("/api/engines").status_code in (401, 403)
        assert remote.post("/api/engines/colibri/start").status_code in (401, 403)
        assert remote.post("/api/engines/colibri/stop").status_code in (401, 403)
        assert remote.get("/api/engines/proposals").status_code in (401, 403)
        assert remote.post("/api/engines/proposals/p1/accept").status_code in (401, 403)
        assert remote.post("/api/engines/proposals/p1/dismiss").status_code in (401, 403)


def test_a_proposal_is_decided_by_the_owner_only_with_the_selector_on(client):
    test_client, services = client
    fake_servers(services)
    answer = test_client.get("/api/engines/proposals")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["selector"] is False and body["proposals"] == [] and body["calibration"]["running"] is False
    assert test_client.post("/api/engines/proposals/p1/accept").status_code == 409
    services.settings.engines.selector = True
    assert test_client.post("/api/engines/proposals/p1/accept").status_code == 404
    from engine.llm.engines.calibration import calibrator_of

    calibrator_of(services).store.put_proposal({
        "id": "p1", "group": "k", "model": "qwen3.5:9b", "engine": "ollama", "target": "qwen3.5:9b",
        "today": "llamacpp", "status": "open", "created_at": 1.0, "gain": {"decode_pct": 20.0}, "measured": {}})
    accepted = test_client.post("/api/engines/proposals/p1/accept")
    assert accepted.status_code == 200, accepted.text
    assert [row["status"] for row in accepted.json()["proposals"]] == ["accepted"]
    assert test_client.get("/api/models/qwen3.5:9b/engine").json()["preference"] == "ollama"
    again = test_client.post("/api/engines/proposals/p1/dismiss")
    assert again.status_code == 409 and "already accepted" in again.text


def test_the_interface_config_says_whether_the_model_menu_offers_the_engine(client):
    """E3b: the chat bar's model menu (browser, VS Code) asks a model's engine only with engines.selector on."""
    test_client, services = client
    assert test_client.get("/api/config").json()["engine_selector"] is False
    services.settings.engines.selector = True
    assert test_client.get("/api/config").json()["engine_selector"] is True


def test_the_measured_loads_per_model_with_their_causes_and_advice(client):
    """RT-5: GET /api/engines "loads" (selector off too): per model the starts measured (load_s median / p95, the
    causes the measures show, the advice for an existing switch) and the page-cache warmer's state (off)."""
    test_client, services = client
    fake_servers(services)
    from engine.llm.engines import load_causes
    from engine.llm.speeds import inference_metrics

    slow = {"id": "llamacpp-1", "at": 10.0, "engine": "llamacpp", "model": "big", "ok": True, "load_s": 187.0,
            "weights_mb": 17000.0, "cached_before": 0.0, "read_mb": 16900.0, "read_mb_s": 90.0,
            "first": {"prompt_ms": 259000.0, "prompt_tokens": 12421, "read_mb": 4000.0}}
    slow["causes"] = load_causes.causes(slow)
    inference_metrics.metrics().add_load(slow)
    loads = test_client.get("/api/engines").json()["loads"]
    assert loads["enabled"] is True and loads["page_cache_warm"]["enabled"] is False
    row = next(row for row in loads["models"] if row["model"] == "big")
    assert row["loads"] == 1 and row["load_s"]["median"] == 187.0
    assert set(row["causes"]) == {"cold_cache", "slow_disk", "lazy_weight_reads", "long_first_prompt"}
    assert [advice["setting"] for advice in row["advice"]] == ["engines.page_cache_warm", "llamacpp.mmap"]
