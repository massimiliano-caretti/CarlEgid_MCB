"""
UNS-28: the Training page's routes for the other kinds of run, through the real engine (the response-contract guard)
and the fakes of test_training_routes.py: the catalogue lists the kinds (the embedding folders among the models, the
Piper checkpoints and recordings under the training folder, the TTS engines that can be trained, vision on hold), an
embedding plan and a voice start run the chat's own tools, a voice without consent and vision are refused, and a
configuration keeps its kind.
"""

from __future__ import annotations

import json
import wave

import pytest

from engine.domains.science.mlresearch.training import run_record
from engine.domains.science.mlresearch.training.kinds import voice_plan
from tests.unit.api.test_training_routes import page  # noqa: F401
from tests.unit.api.test_web_contracts_owner_devices import _ok
from tests.unit.domains.science.mlresearch.test_ml_train_lora import folders, lora  # noqa: F401


@pytest.fixture
def kinds(page, lora, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(lora, "package_versions", lambda python, names=(): {name: "1.0" for name in names})
    monkeypatch.setattr(voice_plan, "monotonic_built", lambda site: True)
    encoder = page.models / "minilm"
    encoder.mkdir(parents=True)
    (encoder / "config.json").write_text(json.dumps({"model_type": "bert", "hidden_size": 384,
                                                     "num_hidden_layers": 6, "torch_dtype": "float32"}))
    (encoder / "modules.json").write_text("[]")
    (encoder / "model.safetensors").write_bytes(b"\0" * 4096)
    pairs = tmp_path / "pairs"
    pairs.mkdir()
    (pairs / "train.jsonl").write_text("".join(json.dumps({"query": f"q{i}", "positive": f"p{i}"}) + "\n"
                                               for i in range(200)))
    (pairs / "validation.jsonl").write_text(json.dumps({"query": "v", "positive": "w"}) + "\n")
    voices = run_record.training_root(page.settings) / "voices"
    (voices / "base").mkdir(parents=True)
    (voices / "base" / "it_IT-paola.ckpt").write_bytes(b"x")
    recordings = run_record.training_root(page.settings) / "my_recordings"
    (recordings / "wavs").mkdir(parents=True)
    for index in range(25):
        with wave.open(str(recordings / "wavs" / f"c{index}.wav"), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(22050)
            audio.writeframes(b"\0\0" * 22050 * 3)
    (recordings / "metadata.csv").write_text("".join(f"c{i}|frase {i}\n" for i in range(25)), encoding="utf-8")
    page.encoder, page.pairs = encoder, pairs
    page.checkpoint, page.recordings = voices / "base" / "it_IT-paola.ckpt", recordings
    return page


def test_the_catalogue_lists_every_kind_and_vision_as_a_lora(kinds):
    catalog = _ok(kinds.client.get("/api/training/catalog"))
    by_id = {row["id"]: row for row in catalog["kinds"]}
    assert list(by_id) == ["lora", "embedding", "voice", "image", "vision"]
    assert [row["name"] for row in by_id["embedding"]["models"]] == ["minilm"]
    assert by_id["embedding"]["carlegid_model"]["name"] == kinds.settings.memory.embedding_model
    assert [row["path"] for row in by_id["voice"]["checkpoints"]] == [str(kinds.checkpoint)]
    assert [(row["name"], row["clips"]) for row in by_id["voice"]["datasets"]] == [("my_recordings", 25)]
    engines = {row["id"]: row["trainable"] for row in by_id["voice"]["engines"]}
    assert engines == {"piper": True, "qwen3tts": False, "kokoro": False, "chatterbox": False}
    assert by_id["voice"]["consents"] == ["own", "given"] and by_id["vision"] == {"id": "vision", "as": "lora"}


def test_an_embedding_plan_and_a_voice_start_through_the_chats_tools(kinds):
    planned = _ok(kinds.client.post("/api/training/plan", json={"args": {
        "kind": "embedding", "base_model": str(kinds.encoder), "data": str(kinds.pairs)}}))
    assert planned["kind"] == "embedding" and planned["plan"]["ok"] and planned["plan"]["batch_size"] == 64
    voice = {"kind": "voice", "base_model": str(kinds.checkpoint), "data": str(kinds.recordings),
             "voice_language": "it"}
    refused = kinds.client.post("/api/training/start", json={"args": voice, "confirm": True})
    assert refused.status_code == 409 and "declaration of consent" in refused.json()["detail"]
    assert kinds.started == []
    done = _ok(kinds.client.post("/api/training/start", json={"args": {**voice, "consent": "given"}, "confirm": True}))
    assert done["started"]["kind"] == "voice" and "train_kinds.py" in kinds.started[0]["command"]
    state = _ok(kinds.client.get("/api/training/state"))
    assert state["runs"][0]["kind"] == "voice"


def test_a_vision_run_without_its_folders_and_an_unknown_consent_are_refused_before_anything_runs(kinds):
    vision = kinds.client.post("/api/training/start", json={"args": {"kind": "vision", "base_model": "/x",
                                                                     "data": "/y"}, "confirm": True})
    assert vision.status_code in (400, 409) and "on hold" not in vision.json()["detail"]     # FEAT-10: a LoRA
    consent = kinds.client.post("/api/training/config/dump", json={"args": {"kind": "voice", "consent": "maybe"}})
    assert consent.status_code == 400 and "consent: one of own, given" in consent.json()["detail"]
    assert kinds.started == []


def test_a_configuration_keeps_its_kind(kinds):
    args = {"kind": "voice", "consent": "own", "voice_name": "mine", "voice_language": "it", "epochs": 3}
    _ok(kinds.client.post("/api/training/config/save", json={"name": "my-voice", "args": args}))
    assert _ok(kinds.client.get("/api/training/config/my-voice"))["args"] == args
