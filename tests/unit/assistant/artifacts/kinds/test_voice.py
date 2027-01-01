"""The voice kind (engine/assistant/artifacts/kinds/voice.py): voice.json or a simple script.txt, the studio page, the
blank, the exports, and the `speech` capability every voice artifact declares."""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts import examples, kinds
from engine.assistant.artifacts.kinds import voice
from engine.assistant.artifacts.service import ArtifactService
from engine.assistant.artifacts.store import ArtifactStore
from engine.storage.database import Database
from tests.support.kind_pages import whole


def test_a_script_with_header_lines_becomes_voice_json():
    files, folded = kinds.render_parts("voice", {"script.txt": "voce: Sara\nvelocità: 1,2\nformato: mp3\n\nCiao.\n\n"
                                                               "Secondo paragrafo."}, "Storia")
    data = json.loads(files["voice.json"])
    assert folded == ["script.txt"] and data["voice"] == "Sara" and data["text"] == "Ciao.\n\nSecondo paragrafo."
    assert data["settings"]["speed"] == 1.2 and data["settings"]["format"] == "mp3" and data["history"] == []
    page = whole(files)                                                    # its kind code inline
    assert "vs-text" in page and "Ciao." in page and '"carlegid-texts"' in page and "CarlEgidOffice" in page


def test_voice_json_is_cleaned_and_repaired_never_refused():
    source = {"voice.json": json.dumps({"text": "x", "voice": "kokoro:if_sara<script>", "settings": {"speed": 9},
                                        "history": [{"asset_id": "a1", "peaks": [2, -1, 0.5], "format": "ogg"},
                                                    {"text": "no asset"}, "junk"]})}
    data = voice.load(source)
    assert data["voice"] == "kokoro:if_sarascript" and data["settings"]["speed"] == 2.0
    assert len(data["history"]) == 1 and data["history"][0]["peaks"] == "z0i"          # packed, one char a bar
    assert voice.pack_peaks("a!Z9") == "az9" and voice.pack_peaks(None) == ""
    assert data["history"][0]["format"] == "wav"
    assert voice.load({"voice.json": "Solo del testo da leggere."})["text"] == "Solo del testo da leggere."
    assert voice.load({"voice.json": '{"text": "rotto", "voice": "paola",}'})["voice"] == "paola"
    assert kinds.kind("voice").validate({"notes.md": "x"})                       # nothing to read: said


def test_blank_example_exports_and_the_declared_capability(tmp_path):
    blank = kinds.blank("voice", "Nuova")
    assert json.loads(blank["voice.json"])["voice"] == voice.DEFAULT_VOICE
    assert kinds.declared("voice", None) == {"speech": True}
    assert kinds.declared("voice", ["db"]) == {"speech": True, "db": True}
    assert kinds.declared("mermaid", ["db"]) == ["db"]
    story = next(example for example in examples.EXAMPLES if example.kind == "voice")
    assert voice.load(examples.source(story.name))["voice"] == "sara"
    assert kinds.export("voice", "txt", {"script.txt": "voice: sara\nCiao"}).content == b"Ciao"
    database = Database(tmp_path / "main.db")
    try:
        service = ArtifactService(ArtifactStore(database, tmp_path / "artifacts"))
        made = service.create("u1", "Studio", [], kind="voice")
        assert made["capabilities"] == {"speech": True}
        again = service.publish(made["id"], "u1", [{"path": "voice.json", "content": "Testo nuovo"}],
                                capabilities=["db"])
        assert again["capabilities"] == {"speech": True, "db": True}
    finally:
        database.close()


@pytest.mark.parametrize("text", ["", "voice: paola\n", "\n\nvoice: sara\nspeed: abc\nCiao"])
def test_odd_scripts(text):
    data = voice.from_script(text)
    assert isinstance(data["text"], str) and data["settings"]["speed"] == 1.0
