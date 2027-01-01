"""The shared cloned-voice worker uses the interpreter of the setting speech.voice_python."""

from pathlib import Path


def test_shared_synthesizer_reads_the_voice_python_setting(monkeypatch, isolated_settings):
    from engine.assistant.speech import cloned_voice

    isolated_settings.speech.voice_python = "/opt/voice-env/bin/python"
    monkeypatch.setattr(cloned_voice, "_shared", {})
    worker = cloned_voice.shared_synthesizer()
    assert worker._python == Path("/opt/voice-env/bin/python")
