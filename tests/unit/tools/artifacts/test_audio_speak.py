"""
The audio summary's speech step (engine/tools/artifacts/audio_speak.py, run by kind_steps.py in artifact_publish):
every sentence spoken by the text-to-speech (a fake one here: the real code path, no model), joined, ALWAYS marked as
AI-generated (refused when the mark is missing), timed for the page; a summary of news is spoken only from the
headlines read in the chat (refused without them, held to them with them); the audio of the other format goes.
"""

from __future__ import annotations

import asyncio
import base64
import json
from types import SimpleNamespace

import numpy as np
import pytest

from engine.assistant import faithful_news
from engine.assistant.artifacts.kinds.audiosummary_text import parse, sentences, signature
from engine.assistant.artifacts.runtime.speech_audio import encode
from engine.storage import ai_mark
from engine.storage.ai_mark_formats import MARKER
from engine.tools.artifacts import audio_speak, kind_steps
from engine.tools.artifacts.artifact_publish import ArtifactPublishTool
from engine.tools.framework.base import ToolContext
from tests.unit.tools.artifacts.test_artifact_publish_lenient import svc  # noqa: F401  (the fixture)

SCRIPT = "# Water\nsource: notes\n\n## One\nThe sea is warm. Vapour rises.\n\n## Two\nClouds form.\n"


class FakeTTS:
    """A voice that says each text as a tone as long as the text (0.02 s a character)."""

    def __init__(self):
        self.calls: list[tuple[str, str | None]] = []

    def synthesize(self, text, voice_name=None, speed=1.0, pitch=1.0):
        self.calls.append((text, voice_name))
        rate = 16000
        seconds = 0.02 * len(text)
        tone = np.sin(np.linspace(0, seconds * 2 * np.pi * 200, int(rate * seconds))) * 0.3
        return encode(tone.astype(np.float32), rate)


def _settings(voices: dict | None = None, default: str = "paola"):
    return SimpleNamespace(speech=SimpleNamespace(tts_voices=voices or {}, tts_default_voice=default),
                           media=SimpleNamespace(ai_mark=True))


def _context(tts=None, request: str = "", chat: str = "chat-audio", settings=None):
    services = SimpleNamespace(tts=tts if tts is not None else FakeTTS(), settings=settings or _settings())
    return SimpleNamespace(services=services, conversation_id=chat, status=None,
                           delegation=SimpleNamespace(request_text=request) if request else None)


def _spoken(script: str = SCRIPT, context=None, current=()):
    files = [{"path": "audiosummary.md", "content": script}]
    return asyncio.run(kind_steps.prepared("audiosummary", files, context or _context(), list(current)))


def test_every_sentence_is_spoken_marked_and_timed():
    context = _context()
    files, note = _spoken(context=context)
    by_path = {item["path"]: item for item in files}
    audio_path = "summary.mp3" if "summary.mp3" in by_path else "summary.wav"
    audio = base64.b64decode(by_path[audio_path]["base64"])
    assert MARKER in audio                                        # the AI-generated mark, always
    found = json.loads(by_path["audiosummary.json"]["content"])
    data = parse(SCRIPT)
    assert found["sig"] == signature(data) and found["audio"] == audio_path
    assert len(found["cues"]) == len(sentences(data)) == 3 and len(found["peaks"]) == 160
    first, second = found["cues"][0], found["cues"][1]
    assert first[0] == 0.0 and second[0] >= first[1] + 0.29     # the pause between sentences
    assert [text for text, _ in context.services.tts.calls] == sentences(data)
    assert "AI-generated" in note and "3 sentences" in note


def test_the_wav_when_there_is_no_ffmpeg_and_the_other_format_goes(monkeypatch):
    from engine.assistant.artifacts.runtime import speech_audio
    monkeypatch.setattr(speech_audio, "convert", lambda *args, **kwargs: None)
    files, _ = _spoken(current=["audiosummary.md", "summary.mp3", "audiosummary.json"])
    by_path = {item["path"]: item for item in files}
    assert MARKER in base64.b64decode(by_path["summary.wav"]["base64"])
    assert by_path["summary.mp3"] == {"path": "summary.mp3", "content": None}       # the earlier audio removed


def test_an_unmarked_audio_is_never_published(monkeypatch):
    monkeypatch.setattr(ai_mark, "mark_bytes", lambda data, suffix: data)
    with pytest.raises(kind_steps.Refused, match="could not be marked as AI-generated"):
        _spoken()


def test_news_without_headlines_is_refused_and_with_them_held_to_them():
    with pytest.raises(kind_steps.Refused, match="none was read"):
        _spoken(context=_context(request="fammi un riassunto audio delle notizie di oggi", chat="chat-no-news"))
    headline = faithful_news.Headline("Il fiume Arno supera il livello di guardia a valle della città", "Agenzia",
                                      "oggi", "https://example.org/arno")
    faithful_news.remember("chat-news-audio", [headline])
    from engine.tools.artifacts import news_check
    context = _context(request="un riassunto audio delle notizie di oggi", chat="chat-news-audio")
    script = ("# Notizie\n\n## Oggi\nIl fiume Arno supera il livello di guardia a valle della città, e la "
              "Prefettura di Borgalto ordina di evacuare tre quartieri entro sera.\n\nSecondo voci, la Tessiture "
              "Valserena ha chiuso la fabbrica di Montefosco.\n")
    checked, _ = news_check.checked([{"path": "audiosummary.md", "content": script}], context)
    asyncio.run(kind_steps.prepared("audiosummary", checked, context))
    spoken = " ".join(text for text, _ in context.services.tts.calls)
    assert "Borgalto" not in spoken and "Valserena" not in spoken and "Montefosco" not in spoken
    assert "Il fiume Arno supera il livello di guardia" in spoken and "link" not in spoken


def test_a_dialogue_is_read_by_one_voice_of_the_scripts_language(tmp_path):
    voice = tmp_path / "en_US-calm-medium.onnx"
    voice.write_bytes(b"x")
    context = _context(settings=_settings({"paola": tmp_path / "it_IT-x.onnx", "calm": voice}))
    _, note = _spoken("# Talk\nlanguage: en\nHost: Water moves.\nGuest: It does.\nHost: Always.\nGuest: Yes.\n",
                      context)
    assert {name for _, name in context.services.tts.calls} == {"calm"}
    assert [text for text, _ in context.services.tts.calls] == ["Water moves.", "It does.", "Always.", "Yes."]
    assert "one narrator" in note
    only_italian = _context(settings=_settings({"paola": tmp_path / "it_IT-x.onnx"}))
    _, note = _spoken("# Water\nlanguage: en\nWater moves.\n", only_italian)
    assert {name for _, name in only_italian.services.tts.calls} == {"paola"}
    assert "No voice speaks 'en' here" in note                  # said, so the model tells the user


def test_no_tts_too_long_and_a_failing_voice_are_refused():
    with pytest.raises(kind_steps.Refused, match="not available"):
        _spoken(context=SimpleNamespace(services=SimpleNamespace(tts=None, settings=_settings()),
                                        conversation_id="c", status=None, delegation=None))
    with pytest.raises(kind_steps.Refused, match="more than"):
        _spoken("# Long\n" + "Water moves on and on. " * 400)

    class Broken(FakeTTS):
        def synthesize(self, *args, **kwargs):
            raise OSError("voice file missing")
    with pytest.raises(kind_steps.Refused, match="voice file missing"):
        _spoken(context=_context(tts=Broken()))
    assert _spoken("# Only a title\n") == ([{"path": "audiosummary.md", "content": "# Only a title\n"}], "")


def test_artifact_publish_speaks_the_summary_and_stores_the_audio(svc):  # noqa: F811
    svc.tts = FakeTTS()
    svc.settings.speech = _settings().speech

    async def emit(event):
        return None

    context = ToolContext(conversation_id="d" * 32, model_name="m", services=svc, emit=emit, user_id="u1")
    made = asyncio.run(ArtifactPublishTool().run({"title": "Water", "kind": "audiosummary", "content": SCRIPT},
                                                 context))
    assert made.ok, made.output
    assert "marked as AI-generated" in made.output
    record = svc.artifacts.list("u1")[0]
    version = int(record["current_version"])
    manifest = svc.artifacts.manifest(record["id"], version)
    assert record["kind"] == "audiosummary"
    assert {"audiosummary.md", "audiosummary.json", "index.html"} <= set(manifest)
    audio = next(path for path in manifest if path.startswith("summary."))
    assert MARKER in svc.artifacts.read_file(record["id"], version, audio)[0]
    page = svc.artifacts.read_file(record["id"], version, "index.html")[0].decode("utf-8")
    assert 'data-state="synced"' in page and "AI-generated voice" in page
    context.delegation = SimpleNamespace(request_text="riassunto audio delle ultime notizie")
    refused = asyncio.run(ArtifactPublishTool().run({"title": "News", "kind": "audiosummary", "content": SCRIPT},
                                                    context))
    assert not refused.ok and "Nothing was published" in refused.output and "none was read" in refused.output
