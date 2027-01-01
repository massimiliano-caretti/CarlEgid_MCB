"""
The voice studio names no person: the picker, the current voice, the preview buttons and the history show neutral
labels ("Italian · female 1"), checked in headless Chrome with real clicks; the ids stay in voice.json. The newest
generation's audio is in the export menu (wav, mp3 with ffmpeg), handed from the asset store by the service.
"""

from __future__ import annotations

import io
import json
import shutil
import wave

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import voice
from engine.assistant.artifacts.runtime.speech_voices import PREVIEWS
from engine.assistant.artifacts.service import ArtifactService
from engine.assistant.artifacts.store import ArtifactStore
from engine.storage.database import Database
from tests.support.applice_browser import browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

VOICES = [
    {"id": "kokoro:if_sara", "name": "Sara", "engine": "kokoro", "language": "it", "gender": "female"},
    {"id": "kokoro:im_nicola", "name": "Nicola", "engine": "kokoro", "language": "it", "gender": "male"},
    {"id": "piper:paola", "name": "Paola", "engine": "piper", "language": "it", "gender": "female"},
    {"id": "kokoro:af_heart", "name": "Heart", "engine": "kokoro", "language": "en", "gender": "female"},
    {"id": "cloned:my_voice", "name": "My Voice", "engine": "cloned", "language": "multi", "gender": "",
     "engines": ["chatterbox"], "speaks_with": "chatterbox"},
]
PERSONS = ("Sara", "Nicola", "Paola", "Heart", "if_sara", "im_nicola", "af_heart")


def _bridge() -> str:
    info = {"voices": VOICES, "is_owner": True, "can_speak": True, "can_clone": True, "mp3": True, "clone_engines": []}
    return ("window.carlegid = { capabilities: () => Promise.resolve({ role: 'owner' }), publish: () => Promise.resolve({}),"
            " speech: { voices: () => Promise.resolve(" + json.dumps(info) + "),"
            " engines: () => Promise.resolve({engines: []}) } };")


def _wav(seconds: float = 0.2) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x01" * int(16000 * seconds))
    return out.getvalue()


@pytest.mark.parametrize("width", [1280, 390])
def test_the_studio_shows_neutral_voice_labels(tmp_path, width):
    source = {"voice.json": json.dumps({"text": "Ciao.", "voice": "kokoro:if_sara", "history": [
        {"id": "g1", "text": "Ciao.", "voice": "kokoro:im_nicola", "asset_id": "a1", "duration": 2},
        {"id": "g2", "text": "Vecchia.", "voice": "kokoro:bf_gone", "asset_id": "a2", "duration": 1}]})}
    index = render(tmp_path / "page", "voice", source, "Studio")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": width, "height": 800})
            errors = watch_errors(page)
            page.add_init_script(_bridge())
            page.goto(index.as_uri())
            current = page.locator(".vs-current")
            current.click()
            page.wait_for_selector(".vs-voice")
            names = page.locator(".vs-voice .vs-vname").all_inner_texts()
            assert sorted(names) == ["English · female 1", "Italian · female 1", "Italian · female 2",
                                     "Italian · male 1", "My Voice"]
            assert "Italian · female" in current.inner_text()
            labels = page.locator(".vs-voice .vs-preview").evaluate_all("(all) => all.map((b) => b.getAttribute('aria-label'))")
            history = page.locator(".vs-history-list").inner_text()
            assert "Italian · male 1" in history and "English · Female" in history       # a voice no longer here too
            shown = page.locator("body").inner_text() + " ".join(labels)
            assert not [name for name in PERSONS if name in shown], shown
            page.locator(".vs-search").fill("english")
            assert page.locator(".vs-voice .vs-vname").all_inner_texts() == ["English · female 1"]
            assert errors == []
        finally:
            chrome.close()


def test_previews_name_no_one():
    assert all("{name}" not in sentence for sentence in PREVIEWS.values())


def test_the_newest_generation_is_in_the_export_menu(tmp_path):
    database = Database(tmp_path / "main.db")
    try:
        service = ArtifactService(ArtifactStore(database, tmp_path / "artifacts"))
        made = service.create("u1", "Studio", [], kind="voice")
        assert service.export(made["id"], "u1", "wav")["ok"] is False                    # nothing generated yet
        old = service.add_asset(made["id"], "u1", "old.wav", _wav(0.1), "audio/wav")
        new = service.add_asset(made["id"], "u1", "new.wav", _wav(0.3), "audio/wav")
        history = [{"id": "g2", "text": "b", "asset_id": new["id"], "format": "wav"},
                   {"id": "g1", "text": "a", "asset_id": old["id"], "format": "wav"}]
        service.publish(made["id"], "u1", [{"path": "voice.json", "content": json.dumps({"text": "b", "history": history})}])
        answer = service.export(made["id"], "u1", "wav")
        assert answer["ok"] and answer["filename"] == "Studio.wav" and answer["media_type"] == "audio/wav"
        import base64
        assert base64.b64decode(answer["base64"]) == _wav(0.3)
        assert {"wav", "mp3"} <= set(answer["formats"])
        mp3 = service.export(made["id"], "u1", "mp3")
        if shutil.which("ffmpeg"):
            assert mp3["ok"] and mp3["media_type"] == "audio/mpeg"
        else:
            assert not mp3["ok"] and "ffmpeg" in mp3["message"]
    finally:
        database.close()
    assert kinds.export("voice", "wav", {"voice.json": "{}"}).ok is False
    assert voice.audio_assets({"voice.json": json.dumps({"history": [{"asset_id": "x1"}]})}) == ("x1",)
