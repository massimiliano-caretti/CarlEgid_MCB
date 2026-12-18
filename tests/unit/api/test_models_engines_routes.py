"""
Settings > Models and engines (engine/api/routes/system/models_engines.py, engine/api/models_engines.py) with fakes:
no Ollama, no process, no GPU, no network. One row per task in a fixed order, owner only; the chat models' engine
is the selector's per-user preference (the chat bar's); a choice is checked, written into settings.local.yaml with a
backup and applied to the running settings at once; a slow reranker detection or a failing service never holds or
breaks the page; nothing is written when the page is only read.
"""

from __future__ import annotations

import asyncio
import time

import pytest
import yaml
from fastapi.testclient import TestClient

TASKS = ["chat", "coding", "vision", "embedding", "reranker", "pdf", "transcription", "voice", "separation", "image",
         "video", "music"]


@pytest.fixture()
def client(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as test_client:
        services = app.state.services
        calls = []

        async def available():
            return True

        async def loaded(max_age=0):
            calls.append("ps")
            return [{"name": "qwen3.5:9b", "size_vram": 1024}]

        async def show(model):
            return {"modelfile": "FROM /nonexistent/blob"}

        async def tags():
            calls.append("tags")
            return [{"name": name, "size": 1000, "details": {}} for name in ("qwen3.5:4b", "qwen3.5:9b", "bge-m3")]

        services.ollama.is_available, services.ollama.loaded_models = available, loaded
        services.ollama.show_model, services.ollama.list_models = show, tags
        yield test_client, services, calls


def rows(answer) -> dict:
    return {row["task"]: row for row in answer["tasks"]}


def local_file(services):
    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path

    return local_config_path(config_file())


def test_every_task_once_in_order_and_nothing_written(client):
    test_client, services, _ = client
    answer = test_client.get("/api/models-and-engines")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert [row["task"] for row in body["tasks"]] == TASKS
    assert body["selector"] is False and body["calibrated"] is False
    assert body["coding_proposal"] is None                     # no coding bench results in this data folder
    by_task = rows(body)
    chat, coding = by_task["chat"], by_task["coding"]
    assert chat["model"] == services.settings.router.fast_model and coding["model"] == services.settings.router.agent_model
    assert chat["installed"] is True and coding["in_use"] is True and chat["in_use"] is False
    assert chat["engine"] == "Ollama" and chat["measured"] is False and chat["speeds"] == {}   # selector off: not read
    engine_choice = chat["choices"][0]
    assert engine_choice["key"] == "engine" and engine_choice["value"] == "auto" and engine_choice["auto"]
    assert engine_choice["editable"] is False and engine_choice["reason"] == "selector_off"
    assert engine_choice["model"] == chat["model"]
    assert by_task["embedding"]["engine"] == "Ollama" and by_task["embedding"]["installed"] is True
    assert by_task["separation"]["licence"] is True and not any(row["licence"] for row in body["tasks"]
                                                                if row["task"] != "separation")
    assert {choice["key"] for choice in by_task["pdf"]["choices"]} == {"knowledge.pdf_extractor", "knowledge.ocr",
                                                                       "knowledge.granite_docling"}
    assert by_task["transcription"]["choices"][0]["options"] == ["off", "fast", "accurate", "both"]
    assert by_task["music"]["engine"] == "ComfyUI" and by_task["music"]["installed"] is False
    from engine.llm.engines.preferences import FILE_NAME

    assert not (services.settings.paths.data_dir / FILE_NAME).exists()
    assert not (services.settings.paths.data_dir / "settings_backups").exists()


def test_a_choice_is_written_with_a_backup_and_applied_at_once(client):
    test_client, services, _ = client
    answer = test_client.put("/api/models-and-engines", json={"key": "knowledge.pdf_extractor", "value": "pdftotext"})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["written"] == "knowledge.pdf_extractor" and body["backup"] is None or "settings_backups" in body["backup"]
    assert services.settings.knowledge.pdf_extractor == "pdftotext"
    saved = yaml.safe_load(local_file(services).read_text(encoding="utf-8"))
    assert saved["knowledge"]["pdf_extractor"] == "pdftotext"
    pdf = {choice["key"]: choice for choice in rows(body)["pdf"]["choices"]}
    assert pdf["knowledge.pdf_extractor"]["value"] == "pdftotext"
    again = test_client.put("/api/models-and-engines", json={"key": "knowledge.pdf_extractor", "value": "pdftotext"})
    assert again.json()["written"] == "" and again.json()["backup"] is None          # the same value: nothing written
    device = test_client.put("/api/models-and-engines", json={"key": "audio.separation_device", "value": "cpu"}).json()
    assert device["backup"] and services.settings.audio.separation_device == "cpu"
    assert yaml.safe_load(local_file(services).read_text(encoding="utf-8"))["audio"]["separation_device"] == "cpu"
    parakeet = test_client.put("/api/models-and-engines", json={"key": "speech.stt_parakeet", "value": "fast"})
    assert parakeet.status_code == 200 and services.stt.parakeet_wanted("fast")       # the service reads it at once


def test_refused_choices_change_nothing(client):
    test_client, services, _ = client
    for body in ({"key": "knowledge.pdf_extractor", "value": "magic"}, {"key": "ollama.default_model", "value": "x"},
                 {"key": "engines.selector", "value": "yes"}, {"key": "knowledge.granite_docling", "value": "on"},
                 {"key": "knowledge.ocr", "value": True}):
        answer = test_client.put("/api/models-and-engines", json=body)
        assert answer.status_code == 400, (body, answer.text)
    assert services.settings.knowledge.pdf_extractor == "auto" and services.settings.engines.selector is False
    assert not local_file(services).exists() or "magic" not in local_file(services).read_text(encoding="utf-8")
    music = test_client.put("/api/models-and-engines", json={"key": "comfyui.music_generator", "value": "ace_step_15"})
    assert music.status_code == 409 and "not installed" in music.text                 # its files are not on disk


def test_the_selector_switch_and_the_chat_bars_preference(client):
    test_client, services, _ = client
    on = test_client.put("/api/models-and-engines", json={"key": "engines.selector", "value": True}).json()
    assert on["selector"] is True and services.settings.engines.selector is True
    assert yaml.safe_load(local_file(services).read_text(encoding="utf-8"))["engines"]["selector"] is True
    chat = rows(on)["chat"]
    assert chat["choices"][0]["editable"] is True and chat["choices"][0]["reason"] == ""
    model = chat["model"]
    chosen = test_client.put(f"/api/models/{model}/engine", json={"engine": "ollama"})
    assert chosen.status_code == 200, chosen.text
    after = rows(test_client.get("/api/models-and-engines").json())["chat"]
    assert after["choices"][0]["value"] == "ollama" and after["choices"][0]["auto"] is False
    assert test_client.get(f"/api/models/{model}/engine").json()["preference"] == "ollama"    # one preference
    from engine.llm.engines.calibration import calibrator_of
    from engine.llm.engines.calibration_store import Result

    calibrator = calibrator_of(services)
    machine = asyncio.run(calibrator._machine_key())
    calibrator.store.put_group("gguf-1-abc", model=model, kind="ollama", today="ollama",
                               members={"ollama": model}, weights={})
    calibrator.store.put_result("gguf-1-abc", Result(engine="ollama", target=model, ok=True, machine=machine,
                                                     ttft_s=0.412, decode_tps=31.27, measured_at=5.0))
    speeds = rows(test_client.get("/api/models-and-engines").json())["chat"]["speeds"]
    assert speeds == {"ollama": {"decode_tps": 31.3, "ttft_s": 0.41, "measured_at": 5.0}}    # beside the choice


def test_a_new_reranker_mode_makes_the_reranker_again(client):
    test_client, services, _ = client
    first = services.knowledge.reranker
    answer = test_client.put("/api/models-and-engines", json={"key": "knowledge.reranker", "value": "off"}).json()
    reranker = rows(answer)["reranker"]
    assert reranker["choices"][0]["value"] == "off" and reranker["installed"] is None
    assert services.knowledge.reranker is not first and services.knowledge.reranker.mode == "off"


def test_a_slow_detection_or_a_broken_service_never_holds_the_page(client, monkeypatch):
    test_client, services, _ = client
    from engine.api import models_engines

    monkeypatch.setattr(models_engines, "DETECT_WAIT_S", 0.2)
    reranker = services.knowledge.reranker

    async def slow(refresh=False):
        await asyncio.sleep(30)

    reranker.status = slow

    def broken(services):
        raise RuntimeError("voice engine exploded")

    monkeypatch.setattr(models_engines, "voice_row", broken)
    started = time.perf_counter()
    answer = test_client.get("/api/models-and-engines")
    elapsed = time.perf_counter() - started
    assert answer.status_code == 200 and elapsed < 10           # never the 30 s of the detection (a busy CI: slack)
    by_task = rows(answer.json())
    assert by_task["reranker"]["detail"] == "checking" and by_task["reranker"]["installed"] is None
    assert "voice engine exploded" in by_task["voice"]["detail"]
    assert [row["task"] for row in answer.json()["tasks"]] == TASKS


def test_reading_twice_is_cheap_and_uses_the_caches(client):
    test_client, _, calls = client
    test_client.get("/api/models-and-engines")
    calls.clear()
    started = time.perf_counter()
    for _ in range(5):
        assert test_client.get("/api/models-and-engines").status_code == 200
    each = (time.perf_counter() - started) / 5
    assert calls.count("tags") <= 1                     # the model list comes from the registry's cache
    assert each < 1.0, each                             # ~5 ms measured; slack for a busy machine


def test_owner_only(client):
    test_client, _, _ = client
    lan = TestClient(test_client.app, client=("192.168.1.50", 50001))
    signed = lan.post("/api/auth/register", json={"username": "network_user", "password": "segreta123-test-passphrase"})
    headers = {"Authorization": f"Bearer {signed.json()['token']}"}
    assert lan.get("/api/models-and-engines", headers=headers).status_code == 403
    assert lan.put("/api/models-and-engines", json={"key": "knowledge.ocr", "value": "off"},
                   headers=headers).status_code == 403
