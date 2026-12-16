"""
The `speech` capability of an artifact (engine/assistant/artifacts/runtime/speech.py) through the real engine, under the
response-contract guard, with the artifacts core of tests/support/fakes/artifact_core.py and a FAKE synthesizer (a
tone per piece: no voice model is loaded):
  - undeclared capability 403; another user's private artifact 404;
  - the voices: Piper files on disk, the cached Kokoro voices, the owner's saved voices only for the owner;
  - speak: a queued job polled to its end, the audio kept in the asset store with duration and waveform;
  - a shared viewer generates only after the owner's "speech:shared", never with a cloned voice;
  - clone: owner only, consent required, the sample checked (type, signature, 5-60 s), saved like save_voice;
  - delete moves the voice to its trash; limits: characters (413), rate (429); the download of a generation.
"""

from __future__ import annotations

import io
import json
import time
import wave
from contextlib import contextmanager

import numpy as np
from fastapi.testclient import TestClient

from engine.assistant.artifacts.runtime import speech
from engine.assistant.artifacts.runtime import speech_voices as catalogue
from engine.assistant.artifacts.runtime.speech_audio import encode
from engine.assistant.speech import voice_store
from tests.support.fakes.artifact_core import FakeArtifactCore

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
BASE = "/api/artifacts/{}/runtime"
SHARE = {"X-CarlEgid-Share": "tok-123"}


def tone(seconds: float, rate: int = 24000, level: float = 0.3) -> bytes:
    times = np.arange(int(seconds * rate)) / rate
    return encode((level * np.sin(2 * np.pi * 220 * times)).astype(np.float32), rate)


class FakeSynthesizer:
    def __init__(self):
        self.calls: list = []

    def kokoro_installed(self) -> bool:
        return True

    def cloning_available(self) -> bool:
        return True

    async def speak(self, voice, text, options):
        self.calls.append((voice.id, text, options))
        return tone(0.05 + 0.01 * len(text))


def _ok(response):
    assert response.status_code == 200, (response.request.url, response.status_code, response.text[:300])
    return response.json()


@contextmanager
def _engine(tmp_path, monkeypatch):
    from engine.main import create_app

    piper = tmp_path / "it_IT-paola-medium.onnx"
    piper.write_bytes(b"onnx")
    fake = FakeSynthesizer()
    monkeypatch.setattr(speech, "SYNTHESIZER", lambda services, opened: fake)
    monkeypatch.setattr(catalogue, "kokoro_cached_codes", lambda roots=None: ["af_heart", "if_sara", "im_nicola"])
    monkeypatch.setattr(speech, "SPEAK_LIMITER", speech.AskLimiter(50, 500))
    monkeypatch.setattr(speech, "CLONE_LIMITER", speech.AskLimiter(50, 500))
    speech.JOBS.clear()
    speech.PREVIEW_CACHE.clear()
    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        services = app.state.services
        services.settings.speech.tts_voices = {"paola": piper}
        services.settings.speech.kokoro_voices = {"sara": "if_sara", "nicola": "im_nicola"}
        core = FakeArtifactCore()
        services.artifacts = core
        alice = services.users.register("alice", "correct-horse-1", "Alice")
        bob = services.users.register("bob", "correct-horse-2", "Bob")
        as_alice = {"Authorization": f"Bearer {services.users.create_session(alice['id'])}"}
        network = TestClient(app, client=LAN)
        network.portal = local.portal          # the same event loop: a job outlives the request that queued it
        network.headers["Authorization"] = f"Bearer {services.users.create_session(bob['id'])}"
        yield local, network, as_alice, core, fake, alice, services


def _speak(client, artifact, voice="kokoro:if_sara", text="Ciao. Come stai?", headers=None, **extra):
    return client.post(f"{BASE.format(artifact)}/speech/speak", headers=headers or {},
                       json={"text": text, "voice": voice, **extra})


def _finished(client, artifact, job, headers=None):
    deadline = time.monotonic() + 10
    while job["status"] in ("queued", "running") and time.monotonic() < deadline:
        time.sleep(0.02)
        job = _ok(client.get(f"{BASE.format(artifact)}/speech/jobs/{job['job_id']}", headers=headers or {}))
    return job


def _clone(client, artifact, headers, name="mia voce", consent=True, data=None, kind="audio/wav"):
    return client.post(f"{BASE.format(artifact)}/speech/voices", headers=headers,
                       data={"name": name, "consent": "true" if consent else "false"},
                       files={"file": ("sample.wav", data if data is not None else tone(8.0), kind)})


def test_undeclared_and_private_are_refused(isolated_settings, tmp_path, monkeypatch):
    with _engine(tmp_path, monkeypatch) as (local, network, as_alice, core, fake, alice, services):
        core.add("plain", alice["id"], {"db": True})
        core.add("art1", alice["id"], {"speech": True})
        assert local.get(f"{BASE.format('plain')}/speech/voices", headers=as_alice).status_code == 403
        assert _speak(local, "plain", headers=as_alice).status_code == 403
        assert network.get(f"{BASE.format('art1')}/speech/voices").status_code == 404     # bob: not his, private
        assert _speak(network, "art1").status_code == 404 and not fake.calls


def test_voices_and_a_generation_kept_in_the_asset_store(isolated_settings, tmp_path, monkeypatch):
    with _engine(tmp_path, monkeypatch) as (local, network, as_alice, core, fake, alice, services):
        core.add("art1", alice["id"], {"speech": True})
        listed = _ok(local.get(f"{BASE.format('art1')}/speech/voices", headers=as_alice))
        ids = [voice["id"] for voice in listed["voices"]]
        assert ids[:3] == ["piper:paola", "kokoro:im_nicola", "kokoro:if_sara"]          # Italian first
        assert "kokoro:af_heart" in ids and listed["is_owner"] and listed["can_speak"] and listed["can_clone"]
        sara = next(voice for voice in listed["voices"] if voice["id"] == "kokoro:if_sara")
        assert sara == {"id": "kokoro:if_sara", "name": "Sara", "engine": "kokoro", "language": "it",
                        "gender": "female", "preview": sara["preview"]} and "Sara" not in sara["preview"]
        job = _ok(_speak(local, "art1", text="Prima frase. Seconda frase!\n\nUn altro paragrafo 😀.", headers=as_alice,
                         speed=1.3, format="wav"))
        assert job["status"] in ("queued", "running", "done") and job["total"] == 2    # paragraphs, then sentences
        done = _finished(local, "art1", job, as_alice)
        assert done["status"] == "done" and done["done"] == 2, done
        result = done["result"]
        assert result["format"] == "wav" and result["duration"] > 0 and len(result["peaks"]) == 160
        assert [call[1] for call in fake.calls] == ["Prima frase. Seconda frase!", "Un altro paragrafo ."]
        assert fake.calls[0][2].speed == 1.3
        stored = core.assets[-1]
        assert stored["content_type"] == "audio/wav" and stored["data"].startswith(b"RIFF")
        download = local.get(f"{BASE.format('art1')}/speech/audio/{result['asset_id']}", headers=as_alice)
        assert download.status_code == 200 and download.content == stored["data"]
        assert download.headers["content-type"].startswith("audio/wav")
        # a bare name of the simple source ("sara") is the same voice; an unknown one is refused
        assert _ok(_speak(local, "art1", voice="Sara", headers=as_alice))["total"] == 1
        assert _speak(local, "art1", voice="nobody", headers=as_alice).status_code == 400
        assert _speak(local, "art1", text="  😀  ", headers=as_alice).status_code == 400


def test_one_paragraph_is_said_again_and_spliced_into_the_audio(isolated_settings, tmp_path, monkeypatch):
    with _engine(tmp_path, monkeypatch) as (local, network, as_alice, core, fake, alice, services):
        core.add("art1", alice["id"], {"speech": True})
        whole = _finished(local, "art1", _ok(_speak(local, "art1", text="Uno.\n\nDue e tre.\n\nQuattro!",
                                                       headers=as_alice)), as_alice)["result"]
        spans = whole["paragraphs"]
        assert len(spans) == 3 and spans[0][0] == 0 and spans[2][1] == whole["duration"]
        fake.calls.clear()
        job = _ok(_speak(local, "art1", text="Due e tre, detto meglio e più a lungo.", headers=as_alice,
                         base=whole["asset_id"], paragraphs=spans, paragraph=1))
        again = _finished(local, "art1", job, as_alice)["result"]
        assert [call[1] for call in fake.calls] == ["Due e tre, detto meglio e più a lungo."]   # only that paragraph
        grown = 0.05 + 0.01 * len("Due e tre, detto meglio e più a lungo.") - (spans[1][1] - spans[1][0])
        assert abs(again["duration"] - (whole["duration"] + grown)) < 0.01
        moved = again["paragraphs"]
        assert moved[0] == spans[0] and abs(moved[2][0] - (spans[2][0] + grown)) < 0.002
        base, new = core.assets[-2]["data"], core.assets[-1]["data"]
        edge = 44 + int(spans[1][0] * 24000) * 2                                   # 16-bit mono at 24 kHz
        assert new[44:edge] == base[44:edge] and again["asset_id"] != whole["asset_id"]
        bad = _speak(local, "art1", text="x", headers=as_alice, base=whole["asset_id"], paragraphs=spans, paragraph=7)
        assert bad.status_code == 400
        gone = _speak(local, "art1", text="x", headers=as_alice, base="nope", paragraphs=spans, paragraph=0)
        assert gone.status_code == 404


def test_preview_is_spoken_once_and_cached(isolated_settings, tmp_path, monkeypatch):
    with _engine(tmp_path, monkeypatch) as (local, network, as_alice, core, fake, alice, services):
        core.add("art1", alice["id"], {"speech": True})
        first = _ok(local.post(f"{BASE.format('art1')}/speech/preview", headers=as_alice, json={"voice": "piper:paola"}))
        again = _ok(local.post(f"{BASE.format('art1')}/speech/preview", headers=as_alice, json={"voice": "piper:paola"}))
        assert first == again and first["audio"].startswith("data:audio/wav;base64,") and len(fake.calls) == 1
        assert not core.assets                                     # a preview never fills the asset store


def test_shared_viewers_need_the_owners_grant_and_never_get_cloned_voices(isolated_settings, tmp_path, monkeypatch):
    with _engine(tmp_path, monkeypatch) as (local, network, as_alice, core, fake, alice, services):
        core.add("art2", alice["id"], {"speech": True}, visibility="shared", share_token="tok-123")
        _ok(_clone(local, "art2", as_alice))
        seen = _ok(network.get(f"{BASE.format('art2')}/speech/voices", headers=SHARE))
        assert not seen["is_owner"] and not seen["can_speak"] and not seen["can_clone"]
        assert not [voice for voice in seen["voices"] if voice["engine"] == "cloned"]
        assert _speak(network, "art2", headers=SHARE).status_code == 403                  # not allowed yet
        assert network.put(f"{BASE.format('art2')}/permissions/speech", headers=SHARE,
                           json={"allowed": True}).status_code == 403                   # only the owner decides
        decided = _ok(local.put(f"{BASE.format('art2')}/permissions/speech", headers=as_alice, json={"allowed": True}))
        assert decided == {"capability": "speech:shared", "state": "allowed"}
        job = _ok(_speak(network, "art2", headers=SHARE))
        assert _finished(network, "art2", job, SHARE)["status"] == "done"
        assert _speak(network, "art2", voice="cloned:mia_voce", headers=SHARE).status_code == 403
        assert local.get(f"{BASE.format('art2')}/speech/jobs/{job['job_id']}", headers=as_alice).status_code == 404
        # the network viewer's character limit (server.network_tts_max_chars)
        services.settings.server.network_tts_max_chars = 10
        assert _speak(network, "art2", text="x" * 11, headers=SHARE).status_code == 413


def test_clone_owner_only_with_consent_and_a_checked_sample(isolated_settings, tmp_path, monkeypatch):
    with _engine(tmp_path, monkeypatch) as (local, network, as_alice, core, fake, alice, services):
        core.add("art1", alice["id"], {"speech": True}, visibility="shared", share_token="tok-123")
        assert _clone(network, "art1", SHARE).status_code == 403                        # not the owner
        assert _clone(local, "art1", as_alice, consent=False).status_code == 400        # no consent
        assert _clone(local, "art1", as_alice, data=tone(2.0)).status_code == 400       # too short
        assert _clone(local, "art1", as_alice, data=tone(8.0, level=0.0)).status_code == 400   # silent
        assert _clone(local, "art1", as_alice, data=b"not audio at all" * 100).status_code == 415
        assert _clone(local, "art1", as_alice, kind="text/plain").status_code == 415
        made = _ok(_clone(local, "art1", as_alice))
        assert made["voice"]["id"] == "cloned:mia_voce" and made["sample_seconds"] == 8.0
        folder = voice_store.folder(services.settings.paths.data_dir, alice["id"])
        record = json.loads((folder / "mia_voce.json").read_text(encoding="utf-8"))
        assert record["consent_declared_at"] and record["user_id"] == alice["id"]
        with wave.open(io.BytesIO((folder / "mia_voce.wav").read_bytes())) as saved:
            assert saved.getframerate() == 24000 and saved.getnchannels() == 1
        listed = _ok(local.get(f"{BASE.format('art1')}/speech/voices", headers=as_alice))["voices"]
        assert listed[0]["id"] == "cloned:mia_voce" and listed[0]["engine"] == "cloned"
        job = _ok(_speak(local, "art1", voice="cloned:mia_voce", headers=as_alice, exaggeration=0.8, cfg=0.3,
                         language="en"))
        assert _finished(local, "art1", job, as_alice)["status"] == "done"
        options = fake.calls[-1][2]
        assert (options.exaggeration, options.cfg, options.language) == (0.8, 0.3, "en")
        # deleting it: the owner only, moved to the trash of the voices
        assert network.delete(f"{BASE.format('art1')}/speech/voices/mia_voce", headers=SHARE).status_code == 403
        assert _ok(local.delete(f"{BASE.format('art1')}/speech/voices/cloned:mia_voce", headers=as_alice))["deleted"]
        assert not (folder / "mia_voce.wav").exists() and list((folder / ".trash").glob("*/mia_voce.wav"))
        assert local.delete(f"{BASE.format('art1')}/speech/voices/mia_voce", headers=as_alice).status_code == 404


def test_rate_and_queue_limits(isolated_settings, tmp_path, monkeypatch):
    with _engine(tmp_path, monkeypatch) as (local, network, as_alice, core, fake, alice, services):
        core.add("art1", alice["id"], {"speech": True})
        monkeypatch.setattr(speech, "SPEAK_LIMITER", speech.AskLimiter(1, 10))
        _finished(local, "art1", _ok(_speak(local, "art1", headers=as_alice)), as_alice)
        assert _speak(local, "art1", headers=as_alice).status_code == 429
        monkeypatch.setattr(speech, "SPEAK_LIMITER", speech.AskLimiter(50, 500))
        monkeypatch.setattr(speech, "MAX_QUEUED_PER_VIEWER", 0)
        assert _speak(local, "art1", headers=as_alice).status_code == 429


def test_pause_markers_are_silence_and_the_pages_words_are_said_its_way(isolated_settings, tmp_path, monkeypatch):
    with _engine(tmp_path, monkeypatch) as (local, network, as_alice, core, fake, alice, services):
        core.add("art1", alice["id"], {"speech": True})
        words = [{"word": "CNR", "say": "ci enne erre", "whole_word": True, "match_case": True, "on": True},
                 {"word": "Po", "say": "pò", "on": False},                                # switched off: kept, unused
                 {"word": "x", "say": ""}, {"word": "(a)+", "say": "no", "regex": True}]  # incomplete, a pattern: left out
        job = _ok(_speak(local, "art1", text="Il CNR, non il cnr. [pause 2s] Il Po.\n\n[pause 500ms]\n\nFine.",
                         headers=as_alice, pronunciation=words))
        done = _finished(local, "art1", job, as_alice)
        assert done["status"] == "done", done
        said = [call[1] for call in fake.calls]
        assert said == ["Il ci enne erre, non il cnr.", "Il Po.", "Fine."]               # no marker is ever read
        result = done["result"]
        lengths = [0.05 + 0.01 * len(text) for text in said]
        assert abs(result["duration"] - (sum(lengths) + 2.0 + 0.6 + 0.5)) < 0.02
        first, second = result["paragraphs"]                     # the 2 s pause stays inside its paragraph
        assert abs(first[1] - first[0] - (lengths[0] + 2.0 + lengths[1])) < 0.02
        assert abs(second[0] - first[1] - 1.1) < 0.02            # the paragraph's pause and the lone marker's


def test_a_job_is_cancelled_waiting_or_running(isolated_settings, tmp_path, monkeypatch):
    import asyncio

    with _engine(tmp_path, monkeypatch) as (local, network, as_alice, core, fake, alice, services):
        core.add("art1", alice["id"], {"speech": True})
        slow = fake.speak

        async def speak(voice, text, options):
            await asyncio.sleep(0.15)
            return await slow(voice, text, options)

        monkeypatch.setattr(fake, "speak", speak)
        text = " ".join(f"Frase numero {n}." for n in range(8)).replace(". ", ".\n\n")
        running = _ok(_speak(local, "art1", text=text, headers=as_alice))
        waiting = _ok(_speak(local, "art1", text="Non la dico.", headers=as_alice))
        stopped = _ok(local.delete(f"{BASE.format('art1')}/speech/jobs/{waiting['job_id']}", headers=as_alice))
        assert stopped["status"] == "failed" and stopped["error"] == "Cancelled"
        deadline = time.monotonic() + 5
        while not fake.calls and time.monotonic() < deadline:
            time.sleep(0.02)
        _ok(local.delete(f"{BASE.format('art1')}/speech/jobs/{running['job_id']}", headers=as_alice))
        ended = _finished(local, "art1", running, as_alice)
        assert ended["status"] == "failed" and ended["error"] == "Cancelled" and ended["done"] < 8
        time.sleep(0.4)
        assert "Non la dico." not in [call[1] for call in fake.calls] and not core.assets
        assert network.delete(f"{BASE.format('art1')}/speech/jobs/{running['job_id']}").status_code == 404
