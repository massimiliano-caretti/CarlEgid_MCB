"""A person's own reading voice (person.json "voice", the owner 2026-11-09: MainProfile speaks with the feminine Chatterbox
voice): /api/config gives it to the interface only when it can speak, else the default voice."""

from __future__ import annotations

import json
from types import SimpleNamespace

from engine.api.routes.system import system
from engine.assistant.speech import cloned_voice
from engine.core import persons


def _setup(tmp_path, voice: str, consent: bool = True):
    folder = persons.persons_root(tmp_path) / "u1" / "Pmain_Test_2026-10-11"
    folder.mkdir(parents=True)
    (folder / persons.IDENTITY_FILE).write_text(json.dumps({"id": "main_profile", "role": "main", "first_name": "MainProfile",
                                                            "last_name": "Test", "owner": "u1", "voice": voice}))
    saved = tmp_path / "voices" / "u1"
    saved.mkdir(parents=True)
    (saved / "main_profile.wav").write_bytes(b"RIFF")
    if consent:
        (saved / "main_profile.json").write_text(json.dumps({"name": "main_profile", "consent_declared_at": "2026-11-09T12:00:00"}))
    services = SimpleNamespace(settings=SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path),
                                                        speech=SimpleNamespace(tts_default_voice="paola")),
                               tts=SimpleNamespace(available_voices=lambda: ["paola", "sara"]))
    return services, SimpleNamespace(user_id="u1")


def test_the_persons_saved_voice_reads_when_it_can(tmp_path, monkeypatch):
    monkeypatch.setattr(cloned_voice.shared_synthesizer(), "_python", tmp_path)     # an existing path: installed
    monkeypatch.setattr(cloned_voice.shared_synthesizer(), "_helper", tmp_path)
    services, access = _setup(tmp_path, "saved:main_profile")
    assert persons.main_of(tmp_path, "u1").voice == "saved:main_profile"
    assert system._reading_voice(services, access) == "saved:main_profile"
    assert system._reading_voice(services, SimpleNamespace(user_id=None)) == "paola"      # no account: default


def test_without_consent_or_with_an_unknown_voice_the_default_reads(tmp_path, monkeypatch):
    monkeypatch.setattr(cloned_voice.shared_synthesizer(), "_python", tmp_path)
    monkeypatch.setattr(cloned_voice.shared_synthesizer(), "_helper", tmp_path)
    services, access = _setup(tmp_path, "saved:main_profile", consent=False)
    assert system._reading_voice(services, access) == "paola"


def test_a_ready_voice_of_the_person(tmp_path):
    services, access = _setup(tmp_path, "sara")
    assert system._reading_voice(services, access) == "sara"
    services.tts.available_voices = lambda: ["paola"]
    assert system._reading_voice(services, access) == "paola"
