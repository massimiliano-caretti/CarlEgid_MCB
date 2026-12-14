"""
The audio summary kind (kinds/audiosummary.py, audiosummary_text.py): the script read leniently by one narrator (the
labels of a dialogue removed), the page with the AI-voice notice always shown, the transcript and chapters written in
its HTML, the audio's state (none, in step, an earlier script), the exports, and the Showcase example (its audio
marked as AI-generated).
"""

from __future__ import annotations

import json

from engine.assistant.artifacts import examples, kinds
from engine.assistant.artifacts.kinds import audiosummary
from engine.assistant.artifacts.kinds.audiosummary_text import (CHAPTER_PAUSE, MAX_CHARS, PARAGRAPH_PAUSE,
                                                                SENTENCE_PAUSE, parse, pauses, sentences, signature,
                                                                timing, to_markdown)
from engine.storage.ai_mark_formats import MARKER

SCRIPT = """```markdown
# Water, briefly
source: https://example.org/water
fonte: the course notes; chapter 3
language: en

## The Sun starts it
The Sun **heats** the sea. Vapour rises [into the air](https://example.org/air)!

- Plants give off vapour too.

## Clouds
Vapour cools. It makes clouds.
```"""


def _source(script: str = SCRIPT, **more) -> dict:
    return {"audiosummary.md": script, **more}


def _timed(data: dict, audio: str = "summary.mp3", sig: str = "") -> str:
    cues = [[index * 2.0, index * 2.0 + 1.5] for index in range(len(sentences(data)))]
    return json.dumps({"sig": sig or signature(data), "audio": audio, "duration": len(cues) * 2.0, "cues": cues,
                       "peaks": [0.2, 0.9, 0.4]})


def test_the_script_is_read_leniently_and_written_back():
    data = parse(SCRIPT)
    assert data["title"] == "Water, briefly" and data["language"] == "en" and not data["dialogue"]
    assert data["sources"] == ["https://example.org/water", "the course notes", "chapter 3"]
    assert [chapter["title"] for chapter in data["chapters"]] == ["The Sun starts it", "Clouds"]
    assert sentences(data) == ["The Sun heats the sea.", "Vapour rises into the air!", "Plants give off vapour too.",
                               "Vapour cools.", "It makes clouds."]
    assert pauses(data) == [SENTENCE_PAUSE, PARAGRAPH_PAUSE, CHAPTER_PAUSE, SENTENCE_PAUSE, CHAPTER_PAUSE]
    assert parse(to_markdown(data)) == data


def test_a_dialogue_becomes_one_narrator_and_a_lone_label_stays_text():
    dialogue = parse("# Talk\nHost: Welcome. Today, water.\nGuest: Thanks. It moves.\n**Host:** Where?\n"
                     "Guest: Everywhere.\n")
    assert dialogue["dialogue"] is True
    assert sentences(dialogue) == ["Welcome.", "Today, water.", "Thanks.", "It moves.", "Where?", "Everywhere."]
    assert not any(":" in sentence for sentence in sentences(dialogue))
    narrated = parse("Narrator: The sea is warm.\nNote: it is salty.\n")
    assert sentences(narrated) == ["The sea is warm.", "Note: it is salty."]


def test_the_page_always_says_the_voice_is_ai_and_reads_without_audio():
    page = audiosummary.render(_source())["index.html"].decode("utf-8")
    assert 'class="as-ai" role="note"' in page and "AI-generated voice" in page and "marked as AI-generated" in page
    assert "Not spoken yet" in page and "<audio" not in page
    assert page.count('class="as-s"') == 5 and '<nav class="as-toc"' in page
    assert '<a href="https://example.org/water" rel="noopener noreferrer"' in page
    hostile = audiosummary.render(_source("# <script>x</script>\nA <b>bold</b> claim.\n"))["index.html"].decode()
    assert "<script>x</script>" not in hostile and "&lt;b&gt;bold&lt;/b&gt;" in hostile


def test_the_audio_plays_in_step_and_an_earlier_script_is_said():
    data = parse(SCRIPT)
    synced = _source(**{"audiosummary.json": _timed(data), "summary.mp3": b"ID3" + MARKER})
    page = audiosummary.render(synced)["index.html"].decode("utf-8")
    assert '<audio class="as-audio" src="summary.mp3"' in page and 'data-state="synced"' in page
    assert '"cues":[[0.0,1.5]' in page and 'class="as-tick"' in page and "AI-generated voice" in page
    assert audiosummary.render(synced)["summary.mp3"].startswith(b"ID3")           # the audio is kept as given
    stale = _source(SCRIPT.replace("It makes clouds.", "It makes rain."),
                    **{"audiosummary.json": _timed(data), "summary.mp3": b"ID3"})
    page = audiosummary.render(stale)["index.html"].decode("utf-8")
    assert 'data-state="stale"' in page and "The text changed after the audio was made" in page
    assert '"cues":[]' in page                     # no sentence lit when the audio reads another text
    missing = _source(**{"audiosummary.json": _timed(data, audio="summary.wav")})
    assert audiosummary.recording(missing, data)[2] == "none"
    assert timing({"cues": [[1, "x"], "bad"], "audio": "../x.mp3", "peaks": [5, -1]})["audio"] == ""


def test_validation_and_exports():
    assert audiosummary.validate(_source()) == []
    assert "needs audiosummary.md" in audiosummary.validate({})[0]
    assert "at most" in audiosummary.validate(_source("# Long\n" + "Water moves on. " * (MAX_CHARS // 10)))[0]
    assert audiosummary.validate(_source(kinds.blank("audiosummary", "T")["audiosummary.md"])) == []
    data = parse(SCRIPT)
    source = _source(**{"audiosummary.json": _timed(data), "summary.mp3": b"ID3" + MARKER})
    md = kinds.export("audiosummary", "md", source, "Water")
    assert md.ok and md.content.decode().startswith("# Water, briefly")
    txt = kinds.export("audiosummary", "txt", source, "Water").content.decode()
    assert "The Sun heats the sea. Vapour rises into the air!" in txt and "**" not in txt
    dumped = json.loads(kinds.export("audiosummary", "json", source, "Water").content)
    assert dumped["timing"]["audio"] == "summary.mp3" and len(dumped["timing"]["cues"]) == 5
    mp3 = kinds.export("audiosummary", "mp3", source, "Water")
    assert mp3.ok and mp3.filename == "Water.mp3" and mp3.media_type == "audio/mpeg"
    assert not kinds.export("audiosummary", "wav", source, "Water").ok
    assert "audiosummary.md" in kinds.blank("audiosummary", "Notes")


def test_the_showcase_example_is_spoken_and_marked():
    files = examples.source("water_cycle_audio")
    assert isinstance(files["summary.mp3"], bytes) and MARKER in files["summary.mp3"]
    data = parse(files["audiosummary.md"])
    assert audiosummary.recording(files, data)[2] == "synced"
    listed = next(item for item in examples.listing() if item["name"] == "water_cycle_audio")
    audio = next(item for item in listed["files"] if item["path"] == "summary.mp3")
    assert "content" not in audio and audio["base64"]
