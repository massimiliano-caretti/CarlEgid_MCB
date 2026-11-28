"""
WhisperSpeech, the second engine of the saved voices (engine/assistant/speech/clone_engines.py, the helper
engine/sandbox/helpers/whisperspeech_tts.py), without loading any model:
  - the helper's arguments: language (two letters, unknown -> English), speaking rate, usage, answers on their own line;
  - missing environment / helper / models -> WhisperSpeech not offered, with the reason;
  - the engine a voice speaks with: asked (only if available here), else the voice's own, else Chatterbox;
  - the saved voices list the engines; one worker at a time (exclusive); speak_with_voice picks the voice's engine.
"""

from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path

import pytest

from engine.assistant.artifacts.runtime import speech
from engine.assistant.artifacts.runtime import speech_voices as catalogue
from engine.assistant.artifacts.runtime.access import RuntimeRefused
from engine.assistant.speech import clone_engines, cloned_voice
from engine.sandbox.helpers import whisperspeech_tts as helper


def test_helper_language_rate_and_usage(monkeypatch, capsys):
    assert helper.pick_language("it") == "it" and helper.pick_language("EN-us") == "en"
    assert helper.pick_language("xx") == "en" and helper.pick_language(None) == "en"
    assert helper.pick_cps("nan") == helper.DEFAULT_CPS and helper.pick_cps("bad") == helper.DEFAULT_CPS
    assert helper.pick_cps(100) == 25.0 and helper.pick_cps(1) == 8.0
    assert helper.split_text("One. Two!") == ["One. Two!"]           # Chatterbox's own sentence grouping
    with pytest.raises(SystemExit):
        helper.main(["whisperspeech_tts.py", "only-one-argument"])


def test_helper_answers_start_on_a_line_of_their_own(monkeypatch):
    out = io.StringIO()
    out.write("progress bar without a newline 100%")
    monkeypatch.setattr(helper, "RESULTS", out)
    helper.answer({"ok": True})
    lines = out.getvalue().splitlines()
    assert lines[-1] == helper.RESULT_PREFIX + '{"ok": true}'


def test_engine_and_helper_name_the_same_models():
    names = {name for _, name in clone_engines.WHISPERSPEECH_FILES}
    assert helper.T2S_REF.split(":")[1] in names and helper.S2A_REF.split(":")[1] in names
    assert clone_engines.WHISPERSPEECH_HELPER.name == "whisperspeech_tts.py"


def _cache(root: Path, skip: str = "") -> Path:
    for folder, name in clone_engines.WHISPERSPEECH_FILES:
        if name != skip:
            target = root / folder / "snapshots" / "abc" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"model")
    return root


def test_missing_environment_or_models_is_said(tmp_path):
    python = tmp_path / "python"
    extra = tmp_path / "encodec.th"
    assert clone_engines.whisperspeech_missing(python, [tmp_path], (extra,)) == clone_engines.ENVIRONMENT
    python.write_text("")
    assert clone_engines.whisperspeech_missing(python, [tmp_path], (extra,)) == clone_engines.MODELS
    roots = [_cache(tmp_path / "hub")]
    assert clone_engines.whisperspeech_missing(python, roots, (extra,)) == clone_engines.MODELS     # encodec missing
    extra.write_bytes(b"x")
    assert clone_engines.whisperspeech_missing(python, roots, (extra,)) == ""
    assert clone_engines.missing_models([_cache(tmp_path / "other", skip="s2a-v1.9-base-7lang.model")], (extra,)) \
        == ["s2a-v1.9-base-7lang.model"]


def test_setting_and_defaults(isolated_settings):
    assert clone_engines.whisperspeech_python(isolated_settings) == clone_engines.WHISPERSPEECH_PYTHON
    isolated_settings.speech.whisperspeech_python = "/opt/ws/bin/python"
    assert clone_engines.whisperspeech_python(isolated_settings) == Path("/opt/ws/bin/python")
    assert clone_engines.clean("WhisperSpeech") == "whisperspeech" and clone_engines.clean("other") == "chatterbox"


def _saved(folder: Path, name: str, engine: str | None = None, consent: bool = True) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.wav").write_bytes(b"RIFF")
    record = {"name": name, "consent_declared_at": "2026-11-15T10:00:00Z" if consent else ""}
    if engine:
        record["engine"] = engine
    (folder / f"{name}.json").write_text(json.dumps(record), encoding="utf-8")


def test_saved_voices_list_their_engines(tmp_path):
    folder = tmp_path / "voices" / "alice"
    _saved(folder, "old")                                   # saved before this change: Chatterbox
    _saved(folder, "english", "whisperspeech")
    _saved(folder, "nope", "whisperspeech", consent=False)  # never listed
    assert clone_engines.preferred(folder, "old") == "chatterbox"
    both = {v.code: v for v in catalogue.cloned_voices(tmp_path, "alice", ("chatterbox", "whisperspeech"))}
    assert set(both) == {"old", "english"}
    assert both["english"].speaks_with == "whisperspeech" and both["old"].speaks_with == "chatterbox"
    assert both["english"].public()["engines"] == ["chatterbox", "whisperspeech"]
    only = {v.code: v for v in catalogue.cloned_voices(tmp_path, "alice", ("chatterbox",))}
    assert only["english"].speaks_with == "chatterbox"      # WhisperSpeech missing now: Chatterbox speaks it
    kokoro = catalogue.Voice("kokoro:if_sara", "Sara", "kokoro", "it")
    assert "engines" not in kokoro.public() and "speaks_with" not in kokoro.public()


def test_engine_selection():
    voice = catalogue.Voice("cloned:me", "Me", "cloned", "multi", code="me", engines=("chatterbox", "whisperspeech"),
                            speaks_with="whisperspeech")
    assert speech.options_of({}, voice).engine == "whisperspeech"
    assert speech.options_of({"engine": "chatterbox"}, voice).engine == "chatterbox"
    alone = catalogue.Voice("cloned:me", "Me", "cloned", "multi", code="me", engines=("chatterbox",),
                            speaks_with="chatterbox")
    with pytest.raises(RuntimeRefused) as refused:
        speech.options_of({"engine": "whisperspeech"}, alone)
    assert refused.value.status == 400
    kokoro = catalogue.Voice("kokoro:if_sara", "Sara", "kokoro", "it")
    assert speech.options_of({"engine": "whisperspeech"}, kokoro).engine == "chatterbox"   # not a saved voice


def test_one_engine_worker_at_a_time(monkeypatch):
    class Worker:
        def __init__(self):
            self.running, self.stopped = True, 0

        async def shutdown(self):
            self.stopped += 1
            self.running = False

    chatterbox, whisper = Worker(), Worker()
    monkeypatch.setattr(cloned_voice, "_shared", {"chatterbox": chatterbox, "whisperspeech": whisper})
    assert asyncio.run(cloned_voice.exclusive("whisperspeech")) is whisper
    assert chatterbox.stopped == 1 and whisper.stopped == 0


def test_worker_reports_the_missing_engine(tmp_path):
    worker = cloned_voice.ClonedVoiceSynthesizer(python=tmp_path, helper=tmp_path, engine="whisperspeech",
                                                 missing=lambda: clone_engines.MODELS)
    assert not worker.installed
    with pytest.raises(cloned_voice.ClonedVoiceError, match="whisperspeech"):
        asyncio.run(worker.synthesize("Hello", tmp_path / "me.wav"))


def test_speak_with_voice_uses_the_voices_engine(tmp_path, monkeypatch, isolated_settings):
    from engine.tools.media import voices

    folder = tmp_path / "voices"
    _saved(folder, "english", "whisperspeech")
    _saved(folder, "plain")
    context = type("Context", (), {"services": type("Services", (), {"settings": isolated_settings})()})()
    monkeypatch.setattr(clone_engines, "whisperspeech_missing", lambda python, *a, **k: "")
    python, helper_path, extra = voices.SpeakWithVoiceTool._engine(context, folder, "english")
    assert helper_path == clone_engines.WHISPERSPEECH_HELPER and extra == [str(folder / "english.whisperspeech.npy")]
    assert voices.SpeakWithVoiceTool._engine(context, folder, "plain")[1] == voices.HELPER
    monkeypatch.setattr(clone_engines, "whisperspeech_missing", lambda python, *a, **k: clone_engines.ENVIRONMENT)
    assert voices.SpeakWithVoiceTool._engine(context, folder, "english")[1] == voices.HELPER      # not installed
