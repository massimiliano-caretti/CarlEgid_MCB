"""A63-11 direct audio input: validation, routing, the context builder hook, the wire parts and /v1/responses."""

from __future__ import annotations

import asyncio
import base64
import shutil
import subprocess
from dataclasses import replace

import pytest

from engine.api.compat import responses_audio
from engine.api.compat.responses import to_ollama_messages
from engine.core.settings.voice import AudioSettings
from engine.llm.backends.llamacpp.openai_bridge import to_openai_messages
from engine.llm.backends.openai_compatible.wire import request_payload
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.context import audio_input
from engine.llm.context.audio_input import NATIVE, TRANSCRIPT, AudioInput, AudioRejected, probe, route
from engine.llm.context.context_builder import ContextBuilder

pytestmark = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg missing")

# The fixed set (tiny, made here): speech-like tone, silence, two overlapping voices (tones), background noise
SOURCES = {
    "tone": ["-f", "lavfi", "-i", "sine=frequency=440:duration=1"],
    "silence": ["-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", "1"],
    "overlap": ["-f", "lavfi", "-i", "sine=frequency=220:duration=1", "-f", "lavfi", "-i",
                "sine=frequency=330:duration=1", "-filter_complex", "amix=inputs=2"],
    "noise": ["-f", "lavfi", "-i", "anoisesrc=d=1:c=pink:a=0.2"],
}


def _make(folder, name: str, suffix: str = ".wav", source: str = "tone") -> str:
    path = folder / f"{name}{suffix}"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *SOURCES[source], "-ar", "16000", "-ac", "1", str(path)],
                   check=True, capture_output=True)
    return str(path)


def _on(**changes) -> AudioSettings:
    return replace(AudioSettings(native_input=True, native_input_models=["omni@llamacpp"]), **changes)


LOCAL = ModelInfo(name="omni@llamacpp", source="llamacpp")
OLLAMA = ModelInfo(name="qwen3.5:4b", source="ollama")
CLOUD = ModelInfo(name="gpt-audio@openrouter", source="remote", provider="openai_compatible")


@pytest.mark.parametrize("source", sorted(SOURCES))
@pytest.mark.parametrize("suffix", [".wav", ".flac", ".ogg", ".mp3"])
def test_the_fixed_set_is_probed_with_its_decoded_duration(tmp_path, source, suffix):
    meta = probe(_make(tmp_path, source, suffix, source), max_s=10, max_mb=5)
    assert 0.9 <= meta["duration_s"] <= 1.2
    assert meta["format"] == audio_input.AUDIO_FORMATS[suffix]


def test_wrong_type_renamed_file_and_limits_are_refused(tmp_path):
    with pytest.raises(AudioRejected, match="type"):
        probe(tmp_path / "x.aac", 10, 5)
    fake = tmp_path / "fake.wav"
    fake.write_bytes(b"not audio at all" * 10)
    with pytest.raises(AudioRejected):
        probe(fake, 10, 5)
    flac = _make(tmp_path, "renamed", ".flac")
    renamed = tmp_path / "renamed.mp3"
    shutil.copy(flac, renamed)
    with pytest.raises(AudioRejected, match="decodes as"):
        probe(renamed, 10, 5)
    with pytest.raises(AudioRejected, match="limit"):
        probe(_make(tmp_path, "long"), max_s=0.5, max_mb=5)
    with pytest.raises(AudioRejected, match="MB"):
        probe(_make(tmp_path, "big"), max_s=10, max_mb=0.001)


def test_route_never_guesses_and_never_sends_outward_unallowed():
    assert route(AudioSettings(), LOCAL)[0] == TRANSCRIPT                  # off by default
    assert route(_on(), LOCAL) == (NATIVE, "configured audio-capable model")
    assert route(_on(native_input_models=[]), LOCAL)[0] == TRANSCRIPT     # not listed by the owner
    assert route(_on(native_input_models=["qwen3.5:4b"]), OLLAMA)[0] == TRANSCRIPT   # Ollama takes no audio
    cloud = _on(native_input_models=[CLOUD.name])
    assert "off this computer" in route(cloud, CLOUD)[1]
    assert route(replace(cloud, native_input_cloud=True), CLOUD)[0] == NATIVE
    on_machine = ModelInfo(name="omni@vllm", source="remote", stays_local=True)
    assert route(_on(native_input_models=[on_machine.name]), on_machine)[0] == NATIVE


def _stored(path: str) -> dict:
    return {"role": "user", "content": "what is in it?",
            "attachments": [{"id": "a1", "kind": "audio", "name": "clip.wav", "path": path}]}


def test_builder_off_is_unchanged_and_on_sends_native_parts(tmp_path):
    clip = _make(tmp_path, "clip", source="overlap")
    builder = ContextBuilder(4096)
    before = asyncio.run(builder._convert(_stored(clip), LOCAL, set()))
    assert "audio" not in before

    builder.audio_input = AudioInput(lambda: _on())
    stored = _stored(clip)
    native = asyncio.run(builder._convert(stored, LOCAL, set()))
    assert native["audio"][0]["format"] == "wav" and 0.9 <= native["audio"][0]["duration_s"] <= 1.2
    assert native["content"].startswith(before["content"]) and "heard directly" in native["content"]
    assert stored["attachments"][0]["input_path"] == NATIVE
    assert audio_input.input_path_of(stored) == NATIVE

    stored = _stored(clip)
    kept = asyncio.run(builder._convert(stored, OLLAMA, set()))
    assert kept == before                                               # the transcription path, exactly as before
    assert audio_input.input_path_of(stored) == TRANSCRIPT

    stored = _stored(clip)
    builder.audio_input = AudioInput(lambda: _on(native_input_max_s=0.1))
    assert asyncio.run(builder._convert(stored, LOCAL, set())) == before   # too long: transcript, with the reason
    assert "limit" in stored["attachments"][0]["input_reason"]


def test_wire_and_bridge_add_input_audio_parts_only_when_present():
    plain = [{"role": "user", "content": "hi"}]
    assert to_openai_messages(plain) == [{"role": "user", "content": "hi"}]
    assert request_payload("m", plain, None, None, stream=False)["messages"] == [{"role": "user", "content": "hi"}]
    with_audio = [{"role": "system", "content": "s"},
                  {"role": "user", "content": "hi", "audio": [{"data": "QUJD", "format": "wav", "duration_s": 1}]}]
    expected = [{"type": "text", "text": "hi"}, {"type": "input_audio", "input_audio": {"data": "QUJD", "format": "wav"}}]
    assert to_openai_messages(with_audio)[1]["content"] == expected
    assert request_payload("m", with_audio, None, None, stream=False)["messages"][1]["content"] == expected


def _body(data: str, fmt: str = "wav") -> dict:
    return {"model": "omni@llamacpp", "input": [{"type": "message", "role": "user", "content": [
        {"type": "input_text", "text": "listen"}, {"type": "input_audio", "input_audio": {"data": data, "format": fmt}}]}]}


def test_responses_input_audio(tmp_path):
    data = base64.b64encode(open(_make(tmp_path, "noise", source="noise"), "rb").read()).decode("ascii")
    body = _body(data)
    messages = to_ollama_messages(body)
    asyncio.run(responses_audio.attach(body, messages, AudioSettings(), LOCAL))        # off: ignored as before
    assert messages == [{"role": "user", "content": "listen"}]
    asyncio.run(responses_audio.attach(body, messages, _on(), LOCAL))
    assert messages[0]["audio"][0]["format"] == "wav" and messages[0]["audio"][0]["duration_s"] > 0.9
    with pytest.raises(responses_audio.AudioInputError, match="/v1/audio/transcriptions"):
        asyncio.run(responses_audio.attach(body, to_ollama_messages(body), _on(), OLLAMA))
    with pytest.raises(responses_audio.AudioInputError, match="base64"):
        asyncio.run(responses_audio.attach(_body("@@@"), to_ollama_messages(_body("@@@")), _on(), LOCAL))
    with pytest.raises(responses_audio.AudioInputError, match="format"):
        asyncio.run(responses_audio.attach(_body(data, "aac"), to_ollama_messages(_body(data)), _on(), LOCAL))



def test_vision_endpoint_keeps_audio_and_images_together():
    messages = [{"role": "user", "content": "hi", "images": ["iVBORw0KGgo="],
                 "audio": [{"data": "QUJD", "format": "wav", "duration_s": 1}]}]
    kinds = [part["type"] for part in request_payload("m", messages, None, None, stream=False, vision=True)
             ["messages"][0]["content"]]
    assert kinds == ["text", "input_audio", "image_url"]


def test_the_path_used_is_stored_once_on_the_message(tmp_path):
    clip = _make(tmp_path, "clip", source="silence")
    calls = []
    hook = AudioInput(lambda: _on(), record=lambda message_id, attachments: calls.append((message_id, attachments)))
    stored = {**_stored(clip), "id": "m1"}
    asyncio.run(hook.apply({"role": "user", "content": "x"}, stored, LOCAL))
    assert calls and calls[0][0] == "m1" and calls[0][1][0]["input_path"] == NATIVE
    asyncio.run(hook.apply({"role": "user", "content": "x"}, stored, LOCAL))
    assert len(calls) == 1                                              # unchanged: not written again


def test_history_audio_is_probed_once(tmp_path, monkeypatch):
    clip = _make(tmp_path, "clip", source="tone")
    calls = []
    real = audio_input.probe
    monkeypatch.setattr(audio_input, "probe", lambda *args: calls.append(args) or real(*args))
    hook = AudioInput(lambda: _on())
    for _ in range(3):
        asyncio.run(hook.apply({"role": "user", "content": "x"}, _stored(clip), LOCAL))
    assert len(calls) == 1
