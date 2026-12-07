"""The reading voice /api/config gives the interface: speech.tts_default_voice for the Entity (storage.legacy_persons
off, the default), whatever a legacy card says. With the switch on (the rollback), a legacy profile's own reading
voice (person.json "voice") when it can speak, else the default voice."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.api.routes.system import system
from engine.assistant.speech import cloned_voice
from engine.core import persons


@pytest.fixture()
def legacy():
    persons.configure(Path("/nonexistent"), legacy=True)
    yield
    persons.configure(Path("/nonexistent"), legacy=False)


def _setup(tmp_path, voice: str, consent: bool = True):
    folder = persons.persons_root(tmp_path) / "u1" / "Someone_Else_2026-10-11"
    folder.mkdir(parents=True)
    (folder / persons.IDENTITY_FILE).write_text(json.dumps({"id": "someone", "role": "main", "first_name": "Someone",
                                                            "last_name": "Else", "owner": "u1", "voice": voice}))
    saved = tmp_path / "voices" / "u1"
    saved.mkdir(parents=True)
    (saved / "mine.wav").write_bytes(b"RIFF")
    if consent:
        (saved / "mine.json").write_text(json.dumps({"name": "mine", "consent_declared_at": "2026-11-09T12:00:00"}))
    services = SimpleNamespace(settings=SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path),
                                                        speech=SimpleNamespace(tts_default_voice="paola")),
                               tts=SimpleNamespace(available_voices=lambda: ["paola", "sara"]))
    return services, SimpleNamespace(user_id="u1")


def _installed(tmp_path, monkeypatch):
    monkeypatch.setattr(cloned_voice.shared_synthesizer(), "_python", tmp_path)     # an existing path: installed
    monkeypatch.setattr(cloned_voice.shared_synthesizer(), "_helper", tmp_path)


def test_the_entity_reads_with_the_default_voice(tmp_path, monkeypatch):
    _installed(tmp_path, monkeypatch)
    persons.configure(tmp_path, legacy=False)
    services, access = _setup(tmp_path, "saved:mine")
    assert persons.main_of(tmp_path, "u1") is None
    assert system._reading_voice(services, access) == "paola"
    assert system._person_of(services.settings, access) == {"assistant_name": "CarlEgid", "person": None}


def test_with_the_switch_on_the_persons_saved_voice_reads_when_it_can(tmp_path, monkeypatch, legacy):
    _installed(tmp_path, monkeypatch)
    services, access = _setup(tmp_path, "saved:mine")
    assert persons.main_of(tmp_path, "u1").voice == "saved:mine"
    assert system._reading_voice(services, access) == "saved:mine"
    assert system._reading_voice(services, SimpleNamespace(user_id=None)) == "paola"      # no account: default
    assert system._person_of(services.settings, access)["person"]["id"] == "someone"


def test_with_the_switch_on_without_consent_or_with_an_unknown_voice_the_default_reads(tmp_path, monkeypatch, legacy):
    _installed(tmp_path, monkeypatch)
    services, access = _setup(tmp_path, "saved:mine", consent=False)
    assert system._reading_voice(services, access) == "paola"


def test_with_the_switch_on_a_ready_voice_of_the_person(tmp_path, legacy):
    services, access = _setup(tmp_path, "sara")
    assert system._reading_voice(services, access) == "sara"
    services.tts.available_voices = lambda: ["paola"]
    assert system._reading_voice(services, access) == "paola"
