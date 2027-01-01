"""
UNS-21: the /v1 endpoints beyond chat (completions, embeddings, images, audio) against OpenAI's request and response
shapes (OpenAI API spec 2.3.0), with plain httpx (the TestClient) since the openai package is not installed here. No
model, ComfyUI, voice or Ollama runs: the agent turn, OllamaClient.embed, the ComfyUI workflow, the voices and
Ollama's HTTP answers are fakes.
"""

from __future__ import annotations

import base64
import io
import json
import struct
import time
import wave
from array import array

import httpx
import pytest

from engine.storage import ai_mark
from tests.unit.llm.catalogue.test_api_compat import LOCAL_MODEL, app_client, fake_agent  # noqa: F401 - fixture

PROMPT = "a secret prompt that must never be kept"


def sse_data(text: str) -> list:
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ") and line[6:] != "[DONE]"]


def openai_error(response, param: str | None = None):
    body = response.json()["error"]
    assert set(body) == {"message", "type", "param", "code"} and body["type"] == "invalid_request_error"
    if param is not None:
        assert body["param"] == param
    return body


def fake_ollama_http(monkeypatch, handler):
    """Every httpx.AsyncClient answered by `handler` (the forwarded requests to Ollama's OpenAI routes)."""
    real = httpx.AsyncClient
    seen = []

    def recorded(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **k: real(transport=httpx.MockTransport(recorded)))
    return seen


# --------------------------------------------------------------------------- #
# /v1/completions
# --------------------------------------------------------------------------- #

def test_completions_with_the_agent_follow_the_text_completion_shape(app_client, monkeypatch):
    seen = []
    fake_agent(app_client.app_ref, monkeypatch, pieces=("Hello ", "world"), seen=seen)
    answer = app_client.post("/v1/completions", json={"model": "carlegid", "prompt": "Say hello"})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["object"] == "text_completion" and body["id"].startswith("cmpl-") and body["model"] == "carlegid"
    assert body["choices"][0]["text"].endswith("Hello world") and body["choices"][0]["finish_reason"] == "stop"
    assert set(body["choices"][0]) == {"text", "index", "logprobs", "finish_reason"}
    assert set(body["usage"]) == {"prompt_tokens", "completion_tokens", "total_tokens"}
    assert seen[-1].message == "Say hello"


def test_completions_stream_with_echo_ends_with_done(app_client, monkeypatch):
    fake_agent(app_client.app_ref, monkeypatch, pieces=("A", "B"))
    answer = app_client.post("/v1/completions", json={"model": "carlegid", "prompt": "Go: ", "stream": True, "echo": True})
    assert answer.headers["content-type"].startswith("text/event-stream")
    assert answer.text.rstrip().endswith("data: [DONE]")
    chunks = sse_data(answer.text)
    assert all(c["object"] == "text_completion" for c in chunks)
    assert chunks[0]["choices"][0]["text"] == "Go: " and chunks[-1]["choices"][0]["finish_reason"] == "stop"
    assert "".join(c["choices"][0]["text"] for c in chunks).endswith("AB")


def test_completions_of_a_local_model_go_to_ollama_as_sent(app_client, monkeypatch):
    reply = {"id": "cmpl-1", "object": "text_completion", "created": 1, "model": LOCAL_MODEL,
             "choices": [{"text": " there", "index": 0, "logprobs": None, "finish_reason": "stop"}],
             "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}}
    seen = fake_ollama_http(monkeypatch, lambda request: httpx.Response(200, json=reply))
    answer = app_client.post("/v1/completions", json={"model": LOCAL_MODEL, "prompt": ["Hi"], "max_tokens": 5})
    assert answer.json() == reply
    assert str(seen[-1].url).endswith("/v1/completions")
    assert json.loads(seen[-1].content) == {"model": LOCAL_MODEL, "prompt": "Hi", "max_tokens": 5}
    assert no_shared_use_left(app_client.app_ref.state.services.ollama.gpu)                 # the shared use ended


def no_shared_use_left(gpu, wait_s: float = 3.0) -> bool:
    """True once no shared GPU use is in progress. The app's own background work (likely the tool embeddings warm-up,
    which logs a failed connection) may hold one for a moment while this test asserts: wait for it; a leak still fails.
    The bare assertion failed about 1 run in 6 under load, also before G:001.0631."""
    deadline = time.monotonic() + wait_s
    while gpu.requests_in_progress and time.monotonic() < deadline:
        time.sleep(0.02)
    return gpu.requests_in_progress == 0


def test_completions_stream_of_a_local_model_is_relayed(app_client, monkeypatch):
    stream = b'data: {"choices":[{"text":"x","index":0}]}\n\ndata: [DONE]\n\n'
    fake_ollama_http(monkeypatch, lambda request: httpx.Response(200, stream=httpx.ByteStream(stream),
                                                                  headers={"content-type": "text/event-stream"}))
    answer = app_client.post("/v1/completions", json={"model": LOCAL_MODEL, "prompt": "Hi", "stream": True})
    assert answer.content == stream


def test_completions_refuse_what_the_spec_does_not_allow_here(app_client):
    assert openai_error(app_client.post("/v1/completions", json={"prompt": "x"}), "model")
    assert openai_error(app_client.post("/v1/completions", json={"model": "carlegid", "prompt": [1, 2]}), "prompt")
    assert openai_error(app_client.post("/v1/completions", json={"model": "carlegid", "prompt": ["a", "b"]}), "prompt")


# --------------------------------------------------------------------------- #
# /v1/embeddings
# --------------------------------------------------------------------------- #

@pytest.fixture()
def embed_calls(app_client, monkeypatch):
    calls = []

    async def embed(model, texts):
        calls.append((model, list(texts)))
        return [[0.5, -0.25, float(len(text))] for text in texts]

    monkeypatch.setattr(app_client.app_ref.state.services.ollama, "embed", embed)
    return calls


def test_embeddings_use_carlegids_model_in_the_openai_shape(app_client, embed_calls):
    own = app_client.app_ref.state.services.settings.memory.embedding_model
    for name in ("carlegid", "text-embedding-3-small", own):
        body = app_client.post("/v1/embeddings", json={"model": name, "input": ["one", "three"]}).json()
        assert body["object"] == "list" and body["model"] == own
        assert body["data"] == [{"object": "embedding", "index": 0, "embedding": [0.5, -0.25, 3.0]},
                                {"object": "embedding", "index": 1, "embedding": [0.5, -0.25, 5.0]}]
        assert body["usage"]["prompt_tokens"] == body["usage"]["total_tokens"] > 0
    assert {model for model, _ in embed_calls} == {own}


def test_embeddings_in_base64_are_little_endian_float32(app_client, embed_calls):
    body = app_client.post("/v1/embeddings", json={"model": "carlegid", "input": "ab", "encoding_format": "base64"}).json()
    raw = base64.b64decode(body["data"][0]["embedding"])
    assert list(struct.unpack("<3f", raw)) == [0.5, -0.25, 2.0]
    assert array("f", raw).tolist() == [0.5, -0.25, 2.0]


def test_embeddings_refusals(app_client, embed_calls):
    assert openai_error(app_client.post("/v1/embeddings", json={"model": "carlegid", "input": [[1, 2]]}), "input")
    assert openai_error(app_client.post("/v1/embeddings", json={"model": "carlegid", "input": ["", "x"]}), "input")
    assert openai_error(app_client.post("/v1/embeddings", json={"model": "carlegid", "input": "x",
                                                                "encoding_format": "int8"}), "encoding_format")
    assert openai_error(app_client.post("/v1/embeddings", json={"model": "carlegid", "input": "x",
                                                                "dimensions": 2}), "dimensions")
    unknown = app_client.post("/v1/embeddings", json={"model": "no-such-embedder", "input": "x"})
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "model_not_found"
    own = app_client.app_ref.state.services.settings.memory.embedding_model
    mine = [call for call in embed_calls if call[1] == ["x"]]   # (the engine embeds its tool list meanwhile)
    assert mine == [(own, ["x"])]                            # only the dimensions check reached the model


def test_embeddings_failure_is_a_server_error(app_client, monkeypatch):
    async def embed(model, texts):
        raise RuntimeError("embeddings paused after a timeout")

    monkeypatch.setattr(app_client.app_ref.state.services.ollama, "embed", embed)
    answer = app_client.post("/v1/embeddings", json={"model": "carlegid", "input": "x"})
    assert answer.status_code == 503 and answer.json()["error"]["type"] == "server_error"


# --------------------------------------------------------------------------- #
# /v1/images/generations
# --------------------------------------------------------------------------- #

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


@pytest.fixture()
def comfy_runs(app_client, monkeypatch, tmp_path):
    from engine.tools.media import generation

    runs = []

    async def run_comfy_workflow(context, workflow, start_image=None, uploads=None):
        runs.append((context.conversation_id, workflow))
        path = tmp_path / f"image_{len(runs)}.png"
        path.write_bytes(PNG)
        return [path]

    services = app_client.app_ref.state.services
    monkeypatch.setattr(generation, "run_comfy_workflow", run_comfy_workflow)
    if services.comfy is None:
        monkeypatch.setattr(services, "comfy", object())
        monkeypatch.setattr(services, "comfy_server", object())
    return runs


def test_images_answer_b64_json_and_data_urls(app_client, comfy_runs):
    body = app_client.post("/v1/images/generations", json={"prompt": "a red fox", "n": 2, "size": "512x768",
                                                           "response_format": "b64_json"}).json()
    marked = ai_mark.mark_bytes(PNG, "png")                    # LC-1: the "AI-generated" mark, nothing else changed
    assert marked != PNG and [base64.b64decode(item["b64_json"]) for item in body["data"]] == [marked, marked]
    assert body["data"][0]["revised_prompt"] == "a red fox" and isinstance(body["created"], int)
    workflow = comfy_runs[-1][1]
    sizes = [node["inputs"] for node in workflow.values() if node["class_type"] == "EmptySD3LatentImage"]
    assert (sizes[0]["width"], sizes[0]["height"]) == (512, 768) and len(comfy_runs) == 2
    assert comfy_runs[0][0] == "v1-images"
    url = app_client.post("/v1/images/generations", json={"prompt": "a fox"}).json()["data"][0]["url"]
    assert url.startswith("data:image/png;base64,") and base64.b64decode(url.split(",", 1)[1]) == marked


def test_images_refusals(app_client, comfy_runs):
    assert openai_error(app_client.post("/v1/images/generations", json={}), "prompt")
    assert openai_error(app_client.post("/v1/images/generations", json={"prompt": "x", "n": 9}), "n")
    assert openai_error(app_client.post("/v1/images/generations", json={"prompt": "x", "size": "huge"}), "size")
    assert openai_error(app_client.post("/v1/images/generations", json={"prompt": "x", "response_format": "file"}),
                        "response_format")
    assert comfy_runs == []


def test_images_without_the_media_feature_are_unavailable(app_client, monkeypatch):
    monkeypatch.setattr(app_client.app_ref.state.services, "comfy", None)
    answer = app_client.post("/v1/images/generations", json={"prompt": "x"})
    assert answer.status_code == 503 and answer.json()["error"]["type"] == "server_error"


# --------------------------------------------------------------------------- #
# /v1/audio/speech and /v1/audio/transcriptions
# --------------------------------------------------------------------------- #

def wav_bytes(frames: int = 160) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(b"\x00\x01" * frames)
    return buffer.getvalue()


class FakeTts:
    def __init__(self):
        self.calls = []

    def available_voices(self):
        return ["paola", "nicola"]

    def synthesize(self, text, voice=None, speed=1.0, pitch=1.0, **_):
        self.calls.append((text, voice, speed))
        return wav_bytes()


class FakeStt:
    def __init__(self, on_disk=True):
        self.on_disk = on_disk
        self.calls = []

    def fast_model_on_disk(self):
        return self.on_disk

    def model_name(self, quality="fast"):
        return "large-v3" if quality == "accurate" else "small"

    def model_available(self, quality="fast"):
        return quality == "fast"

    def transcribe(self, data, language=None, quality="fast"):
        self.calls.append(("text", len(data), language, quality))
        return "hello there"

    def transcribe_segments(self, data, language=None, quality="fast"):
        self.calls.append(("segments", len(data), language, quality))
        return [(0.0, 1.25, "hello"), (1.25, 3661.5, "there")]

    def transcribe_words(self, data, language=None, quality="fast"):
        self.calls.append(("words", len(data), language, quality))
        return [(0.0, 1.0, "hello", [(0.0, 1.0, " hello")])]


def test_speech_reads_with_an_installed_voice_or_the_default(app_client, monkeypatch):
    tts = FakeTts()
    monkeypatch.setattr(app_client.app_ref.state.services, "tts", tts)
    answer = app_client.post("/v1/audio/speech", json={"model": "tts-1", "input": "Ciao", "voice": "nicola",
                                                      "response_format": "wav", "speed": 1.5})
    assert answer.status_code == 200 and answer.headers["content-type"] == "audio/wav"
    assert answer.content == ai_mark.mark_bytes(wav_bytes(), "wav") and answer.headers["x-voice"] == "nicola"
    answer = app_client.post("/v1/audio/speech", json={"model": "tts-1", "input": "Hi", "voice": "alloy",
                                                      "response_format": "wav"})
    assert answer.headers["x-voice"] == "default"
    assert tts.calls == [("Ciao", "nicola", 1.5), ("Hi", None, 1.0)]


def test_speech_converts_through_ffmpeg(app_client, monkeypatch):
    from engine.api.compat import audio_formats

    async def convert(wav, audio_format):
        return b"MP3:" + wav[:4]

    monkeypatch.setattr(app_client.app_ref.state.services, "tts", FakeTts())
    monkeypatch.setattr(audio_formats, "convert", convert)
    answer = app_client.post("/v1/audio/speech", json={"model": "tts-1", "input": "Hi", "voice": "x"})
    assert answer.headers["content-type"] == "audio/mpeg" and answer.content == ai_mark.mark_bytes(b"MP3:RIFF", "mp3")
    assert answer.content.endswith(b"MP3:RIFF")                 # an ID3 tag in front of the converted audio


def test_speech_refusals(app_client, monkeypatch):
    monkeypatch.setattr(app_client.app_ref.state.services, "tts", FakeTts())
    post = lambda **fields: app_client.post("/v1/audio/speech", json={"model": "tts-1", "voice": "x", **fields})  # noqa: E731
    assert openai_error(post(), "input")
    assert openai_error(post(input="x" * 4097), "input")
    assert openai_error(post(input="x", speed=5), "speed")
    assert openai_error(post(input="x", response_format="ogg"), "response_format")
    assert openai_error(post(input="x", stream_format="sse"), "stream_format")


def transcribe(app_client, headers=None, **fields):
    files = {"file": ("clip.wav", wav_bytes(), "audio/wav")}
    data = {"model": "whisper-1", **fields}
    return app_client.post("/v1/audio/transcriptions", files=files, data=data, headers=headers or {})


def test_transcriptions_in_every_response_format(app_client, monkeypatch):
    stt = FakeStt()
    monkeypatch.setattr(app_client.app_ref.state.services, "stt", stt)
    assert transcribe(app_client).json() == {"text": "hello there"}
    assert transcribe(app_client, response_format="text").text == "hello there"
    srt = transcribe(app_client, response_format="srt").text
    assert srt.startswith("1\n00:00:00,000 --> 00:00:01,250\nhello\n") and "01:01:01,500" in srt
    vtt = transcribe(app_client, response_format="vtt")
    assert vtt.text.startswith("WEBVTT\n\n00:00:00.000 --> 00:00:01.250\nhello") and "text/vtt" in vtt.headers["content-type"]
    verbose = transcribe(app_client, response_format="verbose_json", language="it").json()
    assert verbose["task"] == "transcribe" and verbose["language"] == "it" and verbose["duration"] == 3661.5
    assert verbose["text"] == "hello there" and [s["id"] for s in verbose["segments"]] == [0, 1]
    assert "words" not in verbose
    words = transcribe(app_client, response_format="verbose_json", **{"timestamp_granularities[]": "word"}).json()
    assert words["words"] == [{"word": "hello", "start": 0.0, "end": 1.0}]
    assert {call[3] for call in stt.calls} == {"fast"} and stt.calls[4][2] == "it"


def test_transcriptions_never_download_the_model(app_client, monkeypatch):
    monkeypatch.setattr(app_client.app_ref.state.services, "stt", FakeStt(on_disk=False))
    answer = transcribe(app_client)
    assert answer.status_code == 503 and "download" in answer.json()["error"]["message"]


def _off_the_event_loop() -> bool:
    import asyncio

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return True
    return False


def test_the_blocking_voice_and_model_lookups_run_off_the_event_loop(app_client, monkeypatch):
    """Staging check 2026-12-01: the first voice listing ran `python -c "import kokoro"` on the event loop (the
    engine stalled for the whole first /v1/audio/speech call); the model lookup imported faster-whisper there."""
    seen = []

    class Tts(FakeTts):
        def available_voices(self):
            seen.append(("voices", _off_the_event_loop()))
            return super().available_voices()

    class Stt(FakeStt):
        def fast_model_on_disk(self):
            seen.append(("on_disk", _off_the_event_loop()))
            return True

        def model_name(self, quality="fast"):
            seen.append(("quality", _off_the_event_loop()))
            return super().model_name(quality)

    monkeypatch.setattr(app_client.app_ref.state.services, "tts", Tts())
    monkeypatch.setattr(app_client.app_ref.state.services, "stt", Stt())
    spoken = app_client.post("/v1/audio/speech", json={"model": "tts-1", "input": "Hi", "voice": "nicola",
                                                      "response_format": "wav"})
    assert spoken.status_code == 200 and spoken.headers["x-voice"] == "nicola"
    assert transcribe(app_client).json() == {"text": "hello there"}
    assert {name for name, _ in seen} == {"voices", "on_disk", "quality"} and all(off for _, off in seen)


def test_transcriptions_refuse_web_pages_and_missing_files(app_client, monkeypatch):
    monkeypatch.setattr(app_client.app_ref.state.services, "stt", FakeStt())
    assert transcribe(app_client, headers={"Origin": "https://example.org"}).status_code == 403
    assert openai_error(transcribe(app_client, response_format="docx"), "response_format")
    no_file = app_client.post("/v1/audio/transcriptions", files={"other": ("a", b"x")}, data={"model": "whisper-1"})
    assert openai_error(no_file, "file")
    # other /v1 routes still take JSON only
    assert app_client.post("/v1/embeddings", files={"file": ("a", b"x")}).status_code == 415


def test_the_new_routes_need_the_key_like_every_v1_route(app_client):
    from tests.unit.llm.catalogue.test_api_compat import set_api_key

    set_api_key(app_client.app_ref, "s3cret")
    try:
        for path in ("/v1/completions", "/v1/embeddings", "/v1/images/generations", "/v1/audio/speech"):
            assert app_client.post(path, json={}).status_code == 401, path
        assert transcribe(app_client).status_code == 401
    finally:
        set_api_key(app_client.app_ref, "")



def test_project_keys_open_only_the_agent_on_the_new_routes(app_client, monkeypatch, embed_calls):
    from tests.unit.security.auth.test_keys_api_keys import bearer, new_key

    fake_agent(app_client.app_ref, monkeypatch)
    project = app_client.post("/api/projects", json={"name": "Thesis"}).json()
    key = bearer(new_key(app_client, scope="project", target=project["id"])["key"])
    for path, body in (("/v1/completions", {"model": LOCAL_MODEL, "prompt": "x"}),
                       ("/v1/embeddings", {"model": "carlegid", "input": "x"}),
                       ("/v1/images/generations", {"prompt": "x"}),
                       ("/v1/audio/speech", {"model": "tts-1", "input": "x", "voice": "x"})):
        assert app_client.post(path, json=body, headers=key).status_code == 403, path
    assert transcribe(app_client, headers=key).status_code == 403
    assert app_client.post("/v1/completions", json={"model": "carlegid", "prompt": "x"}, headers=key).status_code == 200
    assert not [call for call in embed_calls if call[1] == ["x"]]


def test_a_network_users_key_has_the_speech_limits(app_client, monkeypatch):
    from fastapi.testclient import TestClient

    from tests.unit.security.auth.test_keys_api_keys import bearer

    monkeypatch.setattr(app_client.app_ref.state.services, "tts", FakeTts())
    lan = TestClient(app_client.app_ref, client=("192.168.1.50", 50001))
    token = lan.post("/api/auth/register", json={"username": "lan_user", "password": "segreta123-test-passphrase"}).json()["token"]
    created = lan.post("/api/api-keys", json={"name": "k", "scope": "full"}, headers={"Authorization": f"Bearer {token}"})
    assert created.status_code == 200, created.text
    monkeypatch.setattr(app_client.app_ref.state.services.settings.server, "network_tts_max_chars", 3, raising=False)
    long = lan.post("/v1/audio/speech", json={"model": "tts-1", "input": "four", "voice": "x", "response_format": "wav"},
                    headers=bearer(created.json()["key"]))
    assert long.status_code == 413
    short = lan.post("/v1/audio/speech", json={"model": "tts-1", "input": "abc", "voice": "x", "response_format": "wav"},
                     headers=bearer(created.json()["key"]))
    assert short.status_code == 200
