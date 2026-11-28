"""
The owner's samples for the voice studio's "Upload a file" (engine/assistant/artifacts/runtime/speech_samples.py)
through the real engine, under the response-contract guard (helpers of test_artifact_speech_routes.py):
  - a recording of "Record" is kept in data/voices/<user>/recordings/ (checked like a clone sample);
  - the listing: his voices' WAVs and his recordings, newest first, with the length; engine caches, the trash and
    another user's folder never appear;
  - reading one gives its WAV; an odd id (a path, another kind) is 404;
  - only the artifact's owner (a shared viewer 403, a private artifact of another user 404, undeclared 403);
  - limits: the rate of recordings (429) and a full recordings folder (409).
"""

from __future__ import annotations

import os

from engine.assistant.artifacts.runtime import speech_samples
from engine.assistant.speech import voice_store
from tests.unit.api.routes.files.test_artifact_speech_routes import BASE, SHARE, _engine, _ok, tone


def _keep(client, artifact, headers, data=None, kind="audio/wav"):
    return client.post(f"{BASE.format(artifact)}/speech/samples", headers=headers,
                       files={"file": ("sample.wav", data if data is not None else tone(6.0), kind)})


def _limits(monkeypatch, per_minute=50):
    monkeypatch.setattr(speech_samples, "RECORD_LIMITER", speech_samples.AskLimiter(per_minute, 500))


def test_recordings_are_kept_and_listed_with_the_voices_newest_first(isolated_settings, tmp_path, monkeypatch):
    _limits(monkeypatch)
    with _engine(tmp_path, monkeypatch) as (local, network, as_alice, core, fake, alice, services):
        core.add("art1", alice["id"], {"speech": True})
        voices = services.settings.paths.data_dir / "voices"
        mine = voices / alice["id"]
        mine.mkdir(parents=True)
        (mine / "main_profile.wav").write_bytes(tone(7.0))
        os.utime(mine / "main_profile.wav", (1_000_000, 1_000_000))                       # the oldest
        (mine / "main_profile.qwen3tts.wav").write_bytes(tone(1.0))                        # an engine's cache: not a sample
        (mine / ".trash").mkdir()
        (mine / ".trash" / "old.wav").write_bytes(tone(6.0))
        (voices / "someone-else").mkdir()
        (voices / "someone-else" / "secret.wav").write_bytes(tone(6.0))
        assert _ok(local.get(f"{BASE.format('art1')}/speech/samples", headers=as_alice))["total"] == 1
        kept = _ok(_keep(local, "art1", as_alice))
        assert kept["kind"] == "recording" and kept["seconds"] == 6.0 and kept["id"].startswith("recording:")
        from engine.assistant.speech import voice_store                          # a new one: his account's folder
        saved = list((voice_store.folder(services.settings.paths.data_dir, alice["id"]) / "recordings").glob("*.wav"))
        assert len(saved) == 1 and saved[0].read_bytes().startswith(b"RIFF")
        listed = _ok(local.get(f"{BASE.format('art1')}/speech/samples", headers=as_alice))
        assert [row["id"] for row in listed["samples"]] == [kept["id"], "voice:main_profile"] and listed["total"] == 2
        main_profile = listed["samples"][1]
        assert main_profile["kind"] == "voice" and main_profile["name"] == "MainProfile" and main_profile["seconds"] == 7.0 and main_profile["created"]
        # reading one: its WAV; anything outside his folder is unknown
        read = local.get(f"{BASE.format('art1')}/speech/samples/voice:main_profile", headers=as_alice)
        assert read.status_code == 200 and read.content == (mine / "main_profile.wav").read_bytes()
        assert read.headers["content-type"].startswith("audio/wav")
        again = local.get(f"{BASE.format('art1')}/speech/samples/{kept['id']}", headers=as_alice)
        assert again.status_code == 200 and again.content == saved[0].read_bytes()
        for odd in ("voice:secret", "voice:..%2Fsomeone-else%2Fsecret", "voice:main_profile.qwen3tts", "trash:old", "main_profile",
                    "recording:missing"):
            assert local.get(f"{BASE.format('art1')}/speech/samples/{odd}", headers=as_alice).status_code == 404, odd


def test_samples_are_the_owners_only(isolated_settings, tmp_path, monkeypatch):
    _limits(monkeypatch)
    with _engine(tmp_path, monkeypatch) as (local, network, as_alice, core, fake, alice, services):
        core.add("plain", alice["id"], {"db": True})
        core.add("private", alice["id"], {"speech": True})
        core.add("shared", alice["id"], {"speech": True}, visibility="shared", share_token="tok-123")
        mine = services.settings.paths.data_dir / "voices" / alice["id"]
        mine.mkdir(parents=True)
        (mine / "main_profile.wav").write_bytes(tone(7.0))
        assert local.get(f"{BASE.format('plain')}/speech/samples", headers=as_alice).status_code == 403
        assert network.get(f"{BASE.format('private')}/speech/samples").status_code == 404
        assert network.get(f"{BASE.format('shared')}/speech/samples", headers=SHARE).status_code == 403
        assert network.get(f"{BASE.format('shared')}/speech/samples/voice:main_profile", headers=SHARE).status_code == 403
        assert _keep(network, "shared", SHARE).status_code == 403
        assert not (mine / "recordings").exists()


def test_recordings_are_checked_and_limited(isolated_settings, tmp_path, monkeypatch):
    _limits(monkeypatch)
    with _engine(tmp_path, monkeypatch) as (local, network, as_alice, core, fake, alice, services):
        core.add("art1", alice["id"], {"speech": True})
        assert _keep(local, "art1", as_alice, data=tone(2.0)).status_code == 400         # too short
        assert _keep(local, "art1", as_alice, data=b"not audio" * 100).status_code == 415
        monkeypatch.setattr(speech_samples, "MAX_RECORDINGS", 1)
        _ok(_keep(local, "art1", as_alice))
        assert _keep(local, "art1", as_alice).status_code == 409                          # full: nothing removed
        monkeypatch.setattr(speech_samples, "MAX_RECORDINGS", 500)
        _limits(monkeypatch, per_minute=0)
        assert _keep(local, "art1", as_alice).status_code == 429
        folder = voice_store.folder(services.settings.paths.data_dir, alice["id"]) / "recordings"
        assert len(list(folder.glob("*.wav"))) == 1
