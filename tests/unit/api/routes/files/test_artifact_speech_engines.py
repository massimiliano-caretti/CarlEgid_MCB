"""
The saved-voice engines through the `speech` routes (engine/assistant/artifacts/runtime/speech.py), with the fake
synthesizer of test_artifact_speech_routes.py:
  - the owner's listing carries clone_engines (with the reason WhisperSpeech is missing), a shared viewer gets none;
  - clone for WhisperSpeech refused when it is missing, recorded in the voice's .json when it is there;
  - consent is still required whatever the engine; speak / preview go to the engine asked or the voice's own.
"""

from __future__ import annotations

import json

from engine.assistant.speech import clone_engines
from engine.assistant.speech import voice_store
from tests.unit.api.routes.files.test_artifact_speech_routes import BASE, SHARE, _clone, _engine, _finished, _ok, \
    _speak


def _rows(whisperspeech: str):
    return lambda: [{"id": "chatterbox", "available": True, "reason": "", "best_for": ""},
                    {"id": "whisperspeech", "available": not whisperspeech, "reason": whisperspeech, "best_for": "en"}]


def _clone_for(client, artifact, headers, engine, consent=True):
    from tests.unit.api.routes.files.test_artifact_speech_routes import tone
    return client.post(f"{BASE.format(artifact)}/speech/voices", headers=headers,
                       data={"name": "english", "consent": "true" if consent else "false", "engine": engine},
                       files={"file": ("sample.wav", tone(8.0), "audio/wav")})


def test_listing_says_which_engines_are_here(isolated_settings, tmp_path, monkeypatch):
    with _engine(tmp_path, monkeypatch) as (local, network, as_alice, core, fake, alice, services):
        core.add("art1", alice["id"], {"speech": True})
        fake.engine_status = _rows(clone_engines.MODELS)
        listed = _ok(local.get(f"{BASE.format('art1')}/speech/voices", headers=as_alice))
        rows = {row["id"]: row for row in listed["clone_engines"]}
        assert rows["chatterbox"]["available"] and not rows["whisperspeech"]["available"]
        assert rows["whisperspeech"]["reason"] == "models" and rows["whisperspeech"]["best_for"] == "en"
        core.add("art2", alice["id"], {"speech": True}, visibility="shared", share_token="tok-123")
        seen = _ok(network.get(f"{BASE.format('art2')}/speech/voices", headers=SHARE))
        assert seen["clone_engines"] == []                         # never told to a shared viewer


def test_clone_for_whisperspeech_and_speak_with_either(isolated_settings, tmp_path, monkeypatch):
    with _engine(tmp_path, monkeypatch) as (local, network, as_alice, core, fake, alice, services):
        core.add("art1", alice["id"], {"speech": True})
        fake.engine_status = _rows(clone_engines.ENVIRONMENT)
        assert _clone_for(local, "art1", as_alice, "whisperspeech").status_code == 400      # not on this computer
        fake.engine_status = _rows("")
        assert _clone_for(local, "art1", as_alice, "whisperspeech", consent=False).status_code == 400   # consent
        made = _ok(_clone_for(local, "art1", as_alice, "whisperspeech"))
        assert made["voice"]["speaks_with"] == "whisperspeech"
        folder = voice_store.folder(services.settings.paths.data_dir, alice["id"])
        record = json.loads((folder / "english.json").read_text(encoding="utf-8"))
        assert record["engine"] == "whisperspeech" and record["consent_declared_at"]
        job = _ok(_speak(local, "art1", voice="cloned:english", headers=as_alice, text="Hello there."))
        assert _finished(local, "art1", job, as_alice)["status"] == "done"
        job = _ok(_speak(local, "art1", voice="cloned:english", headers=as_alice, text="Ciao.", engine="chatterbox"))
        assert _finished(local, "art1", job, as_alice)["status"] == "done"
        assert [call[2].engine for call in fake.calls] == ["whisperspeech", "chatterbox"]
        _ok(local.post(f"{BASE.format('art1')}/speech/preview", headers=as_alice,
                       json={"voice": "cloned:english", "engine": "chatterbox"}))
        assert fake.calls[-1][2].engine == "chatterbox"
        fake.engine_status = _rows(clone_engines.ENVIRONMENT)       # WhisperSpeech removed later: refused if asked
        assert _speak(local, "art1", voice="cloned:english", headers=as_alice, engine="whisperspeech").status_code \
            == 400
        cache = folder / "english.whisperspeech.npy"
        cache.write_bytes(b"embedding")
        assert _ok(local.delete(f"{BASE.format('art1')}/speech/voices/english", headers=as_alice))["deleted"]
        assert not cache.exists() and list((folder / ".trash").glob("*/english.whisperspeech.npy"))


def _with_qwen(qwen: str):
    return lambda: [clone_engines.row("qwen3tts", qwen), clone_engines.row("chatterbox", ""),
                    clone_engines.row("whisperspeech", clone_engines.MODELS)]


def test_a_new_voice_is_made_for_qwen3tts_when_it_is_here(isolated_settings, tmp_path, monkeypatch):
    from tests.unit.api.routes.files.test_artifact_speech_routes import tone

    def clone(client, headers, name):
        return client.post(f"{BASE.format('art1')}/speech/voices", headers=headers,
                           data={"name": name, "consent": "true"}, files={"file": ("s.wav", tone(8.0), "audio/wav")})

    with _engine(tmp_path, monkeypatch) as (local, network, as_alice, core, fake, alice, services):
        core.add("art1", alice["id"], {"speech": True})
        fake.engine_status = _with_qwen("")
        listed = _ok(local.get(f"{BASE.format('art1')}/speech/voices", headers=as_alice))
        first = listed["clone_engines"][0]
        assert first["id"] == "qwen3tts" and first["default"] and not first["experimental"]
        assert _ok(clone(local, as_alice, "nuova"))["voice"]["speaks_with"] == "qwen3tts"
        folder = voice_store.folder(services.settings.paths.data_dir, alice["id"])
        assert json.loads((folder / "nuova.json").read_text(encoding="utf-8"))["engine"] == "qwen3tts"
        fake.engine_status = _with_qwen(clone_engines.ENVIRONMENT)       # not on this computer: the next engine
        assert _ok(clone(local, as_alice, "altra"))["voice"]["speaks_with"] == "chatterbox"
        for suffix in (".qwen3tts.wav", ".qwen3tts.txt"):
            (folder / f"nuova{suffix}").write_bytes(b"made from it")
        assert _ok(local.delete(f"{BASE.format('art1')}/speech/voices/nuova", headers=as_alice))["deleted"]
        assert sorted(path.name for path in (folder / ".trash").glob("*/nuova*")) == \
            ["nuova.json", "nuova.qwen3tts.txt", "nuova.qwen3tts.wav", "nuova.wav"]
