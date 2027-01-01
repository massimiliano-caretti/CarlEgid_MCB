"""
The animated explanation's narration (kinds/explainer.py, assets/explainer_narrate.js, assets/explainer.js): 'say:'
lines read and written back; narration.json kept only for the steps whose text is still the one said; the owner's
panel, in headless Chrome with real clicks over a fake bridge (no voice model runs), lists the voices by neutral labels,
sends the steps as one job of the voice studio's queue, can cancel it, and saves narration.json; a reader gets no
panel, and the player says each step's part and holds the step at least as long; the MP4 carries the narration as its
sound track where Chrome and ffmpeg are installed, and says honestly when ffmpeg is missing.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import numpy as np
import pytest

from engine.assistant.artifacts import kinds, rendering
from engine.assistant.artifacts.kinds import explainer, page_media
from engine.assistant.artifacts.kinds.explainer_text import parse, to_markdown
from engine.assistant.artifacts.kinds.page_media import missing_browser
from engine.assistant.artifacts.runtime.speech_audio import encode, info
from tests.support.applice_browser import browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

SOURCE = """# Rain
box: Cloud
box: Ground

1. Cloud | Droplets grow.
   say: Inside the cloud, tiny droplets grow and join.
2. Cloud -> Ground [rain] | They fall as rain.
3. Ground -> Cloud
4. Ground | The ground soaks it up.
"""
VOICES = [{"id": "kokoro:if_sara", "name": "Sara", "engine": "kokoro", "language": "it", "gender": "female"},
          {"id": "kokoro:af_heart", "name": "Heart", "engine": "kokoro", "language": "en", "gender": "female"},
          {"id": "piper:paola", "name": "Paola", "engine": "piper", "language": "it", "gender": "female"}]
OWNER = """window.__speak = []; window.__published = []; window.__cancel = []; window.__played = [];
const realPlay = HTMLMediaElement.prototype.play;
HTMLMediaElement.prototype.play = function () {
  window.__played.push({ src: this.src, at: this.currentTime, rate: this.playbackRate, time: performance.now() });
  return realPlay.call(this).catch(() => null); };
let polls = 0;
window.carlegid = { capabilities: () => Promise.resolve({ role: '%s' }),
  publish: (change) => { window.__published.push(JSON.parse(JSON.stringify(change))); return Promise.resolve({ version: 2 }); },
  refresh: () => {},
  speech: { voices: () => Promise.resolve(%s),
    speak: (params) => { window.__speak.push(params); polls = 0;
      return Promise.resolve({ job_id: 'j' + window.__speak.length, status: 'queued', done: 0, total: 3, position: 1, error: '', result: null }); },
    job: (id) => { polls += 1;
      if (window.__cancel.indexOf(id) >= 0) return Promise.resolve({ job_id: id, status: 'failed', done: 1, total: 3, position: 0, error: 'Cancelled', result: null });
      if (polls < 3) return Promise.resolve({ job_id: id, status: 'running', done: polls, total: 3, position: 0, error: '', result: null });
      return Promise.resolve({ job_id: id, status: 'done', done: 3, total: 3, position: 0, error: '',
        result: { asset_id: 'a9', format: 'wav', duration: 9.5, created: '2026-12-16T10:00:00Z', paragraphs: [[0, 3.2], [3.8, 5.6], [6.2, 9.5]] } }); },
    cancel: (id) => { window.__cancel.push(id); return Promise.resolve({ job_id: id, status: 'failed' }); } } };"""
LISTED = {"voices": VOICES, "is_owner": True, "can_speak": True, "can_clone": False, "mp3": False, "clone_engines": []}


def _bridge(role="owner"):
    return OWNER % (role, json.dumps(LISTED))


def _tone(seconds, rate=24000):
    times = np.arange(int(seconds * rate)) / rate
    return encode((0.3 * np.sin(2 * np.pi * 220 * times)).astype(np.float32), rate)


def _narration(steps):
    return json.dumps({"voice": "kokoro:if_sara", "asset_id": "a9", "format": "wav", "duration": 9.5, "steps": steps})


def test_say_lines_are_read_and_written_back():
    data = parse(SOURCE)
    assert [step["say"] for step in data["steps"]] == ["Inside the cloud, tiny droplets grow and join.", "", "", ""]
    assert parse(to_markdown(data)) == data and "   say: Inside the cloud" in to_markdown(data)
    assert explainer.narration_texts(data) == ["Inside the cloud, tiny droplets grow and join.", "They fall as rain.", "",
                                               "The ground soaks it up."]
    assert parse("# T\nsay: before any step\nbox: A\n1. A | x\nnarration: y\n")["steps"][0]["say"] == "y"


def test_a_step_whose_text_changed_is_not_narrated_and_the_export_names_the_audio():
    texts = explainer.narration_texts(parse(SOURCE))
    steps = [{"text": texts[0], "start": 0, "end": 3.2}, {"text": "An old caption.", "start": 3.8, "end": 5.6}, None,
             {"text": texts[3], "start": 6.2, "end": 9.5}]
    files = {explainer.ENTRY: SOURCE, explainer.NARRATION: _narration(steps)}
    found = explainer.narration(files, parse(SOURCE))
    assert found == {"asset_id": "a9", "voice": "kokoro:if_sara", "spans": [[0, 3.2], None, None, [6.2, 9.5]]}
    assert explainer.audio_assets(files) == ("a9",)
    manifest = {path: {"text": text} for path, text in files.items()}
    assert rendering.export_assets("explainer", "mp4", manifest, lambda path, entry: entry["text"].encode()) == ("a9",)
    assert rendering.export_assets("explainer", "svg", manifest, lambda path, entry: entry["text"].encode()) == ()
    assert explainer.narration({**files, explainer.NARRATION: "{broken"}, parse(SOURCE)) is None
    times = explainer.timings(parse(SOURCE), found["spans"])
    assert times[0] >= 3.2 + explainer.NARRATION_GAP and times[3] >= 3.3 + explainer.NARRATION_GAP
    assert times[1:3] == explainer.timings(parse(SOURCE))[1:3]
    html = explainer.render_page(files, "Rain")
    payload = json.loads(html.split('id="ex-data">')[1].split("</script>")[0])
    assert payload["narration"] == {"src": "a9", "steps": [[0, 3.2], None, None, [6.2, 9.5]]}
    assert 'class="ex-voice"' in html and 'aria-pressed="true"' in html
    assert "narration" not in explainer.render_page({explainer.ENTRY: SOURCE}, "Rain").split('id="ex-data">')[1][:400]
    assert kinds.KINDS["explainer"].capabilities == {"speech": True}


def test_the_owner_generates_cancels_and_saves_the_narration(tmp_path):
    index = render(tmp_path / "page", "explainer", {explainer.ENTRY: SOURCE}, "Rain")
    html = index.read_text(encoding="utf-8")
    assert "explainer_narrate" not in html and "CarlEgidVoiceLabels" not in html          # only the boot for readers
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 1280, "height": 900})
            errors = watch_errors(page)
            page.add_init_script(_bridge())
            page.goto(index.as_uri())
            panel = page.locator(".exn")
            panel.wait_for()
            assert "Not narrated yet" in panel.inner_text()
            options = panel.locator("select option").all_inner_texts()
            assert options == ["Italian · female 2", "English · female 1", "Italian · female 1"]
            assert not [name for name in ("Sara", "Heart", "Paola") if name in panel.inner_text()]
            assert panel.locator("select").input_value() == "kokoro:af_heart"            # the page's language first
            go = panel.get_by_role("button", name="Generate narration")
            go.click()
            page.wait_for_function("() => window.__speak.length === 1")
            panel.get_by_role("button", name="Cancel").click()
            page.wait_for_function("() => document.querySelector('.exn-status').textContent === 'Cancelled'")
            assert page.evaluate("() => window.__cancel") == ["j1"] and page.evaluate("() => window.__published") == []
            panel.locator("select").select_option("kokoro:if_sara")
            go.click()
            page.wait_for_function("() => window.__published.length === 1", timeout=8000)
            sent = page.evaluate("() => window.__speak[1]")
            change = page.evaluate("() => window.__published[0]")
            assert "Narrated: 3 of 4 steps" in panel.inner_text() and "Narration saved" in panel.inner_text()
            assert errors == []
        finally:
            chrome.close()
    assert sent == {"text": "Inside the cloud, tiny droplets grow and join.\n\nThey fall as rain.\n\nThe ground soaks it up.",
                    "voice": "kokoro:if_sara", "format": "wav", "language": ""}
    saved = json.loads(change["files"]["narration.json"])
    assert saved["asset_id"] == "a9" and saved["voice"] == "kokoro:if_sara"
    assert saved["steps"][2] is None and saved["steps"][3] == {"text": "The ground soaks it up.", "start": 6.2, "end": 9.5}
    found = explainer.narration({explainer.ENTRY: SOURCE, **change["files"]}, parse(SOURCE))
    assert found["spans"] == [[0, 3.2], [3.8, 5.6], None, [6.2, 9.5]]


def test_a_reader_hears_each_step_and_the_step_waits_for_its_voice(tmp_path):
    texts = explainer.narration_texts(parse(SOURCE))
    steps = [{"text": texts[0], "start": 0.5, "end": 4.5}, {"text": texts[1], "start": 5, "end": 6}, None,
             {"text": texts[3], "start": 7, "end": 8}]
    index = render(tmp_path / "page", "explainer", {explainer.ENTRY: SOURCE, explainer.NARRATION: _narration(steps)}, "Rain")
    (tmp_path / "page" / "_assets").mkdir()
    (tmp_path / "page" / "_assets" / "a9").write_bytes(_tone(9.0))
    with playwright.sync_playwright() as p:
        chrome = browser(p, ("--autoplay-policy=no-user-gesture-required",))
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 1280, "height": 900})
            errors = watch_errors(page)
            page.add_init_script(_bridge("viewer"))
            page.goto(index.as_uri())
            page.wait_for_timeout(300)
            assert page.locator(".exn").count() == 0                                     # no panel for a reader
            page.locator(".ex-speed").select_option("2.0")
            page.locator(".ex-play").click()
            page.wait_for_timeout(1700)            # its own time at 2x is about 1.6 s; its voice lasts 2 s at 2x
            assert page.locator(".ex-count").inner_text() == "1 / 4"
            page.wait_for_function("() => document.querySelector('.ex-count').textContent === '2 / 4'", timeout=3000)
            played = page.evaluate("() => window.__played")
            assert played[0]["src"].endswith("/_assets/a9") and played[0]["at"] == 0.5 and played[0]["rate"] == 2
            assert played[1]["at"] == 5
            page.locator(".ex-voice").click()                                            # the voice off
            assert page.locator(".ex-voice").get_attribute("aria-pressed") == "false"
            page.locator(".ex-play").click()
            page.locator(".ex-next").click()
            assert len(page.evaluate("() => window.__played")) == 2
            assert errors == []
        finally:
            chrome.close()


def test_without_ffmpeg_the_narrated_video_says_so(monkeypatch):
    texts = explainer.narration_texts(parse(SOURCE))
    files = {explainer.ENTRY: SOURCE, "_assets/a9": _tone(2.0),
             explainer.NARRATION: _narration([{"text": texts[0], "start": 0, "end": 1}, None, None, None])}
    monkeypatch.setattr(page_media, "_browser", lambda: "/usr/bin/chrome")
    monkeypatch.setattr(page_media, "_playwright", lambda: object())
    monkeypatch.setattr(page_media, "_ffmpeg", lambda: None)
    result = kinds.export("explainer", "mp4", files, "Rain")
    assert not result.ok and "ffmpeg" in result.message
    long = [{"text": text, "start": 0, "end": 100} if text else None for text in texts]
    result = kinds.export("explainer", "mp4", {**files, explainer.NARRATION: _narration(long)}, "Rain")
    assert not result.ok and "at most 180" in result.message


@pytest.mark.skipif(missing_browser() is not None or not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
                    reason="the video needs Chrome, ffmpeg and ffprobe")
def test_the_narrated_mp4_carries_the_voice():
    texts = explainer.narration_texts(parse(SOURCE))
    steps = [{"text": texts[0], "start": 0, "end": 3.0}, {"text": texts[1], "start": 3.5, "end": 4.5}, None, None]
    files = {explainer.ENTRY: SOURCE, explainer.NARRATION: _narration(steps), "_assets/a9": _tone(5.0)}
    result = kinds.export("explainer", "mp4", files, "Rain")
    assert result.ok, result.message
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration", "-of", "json",
                            "-"], input=result.content, capture_output=True, check=True)
    found = json.loads(probe.stdout)
    assert sorted(stream["codec_type"] for stream in found["streams"]) == ["audio", "video"]
    spans = explainer.narration(files, parse(SOURCE))["spans"]
    assert float(found["format"]["duration"]) == pytest.approx(explainer.video_seconds(parse(SOURCE), spans), abs=0.6)
    sound = subprocess.run(["ffmpeg", "-v", "error", "-i", "-", "-f", "s16le", "-ac", "1", "-ar", "8000", "-"],
                           input=result.content, capture_output=True, check=True).stdout
    level = np.abs(np.frombuffer(sound, dtype="<i2").astype(np.float32))
    times = explainer.timings(parse(SOURCE), spans)

    def loud(start, end):
        return float(level[int(start * 8000):int(end * 8000)].mean())

    intro = explainer.INTRO_SECONDS
    assert loud(0, intro - 0.1) < 50 and loud(intro + 0.2, intro + 2.8) > 1000       # silent, then the first step speaks
    third = intro + times[0] + times[1]
    assert loud(third + 0.1, third + times[2] - 0.1) < 50                             # a step without narration: silence
    assert info(_tone(1.0))[0] == pytest.approx(1.0)


def test_long_videos_get_a_longer_time_budget():
    """A 180 s narrated video (the owner's cap, 2026-12-16) must not hit the fixed 150 s capture limit."""
    assert explainer.MAX_NARRATED_SECONDS == 180.0
    assert page_media.time_budget(None) == page_media.TIMEOUT_S == page_media.time_budget(10)
    assert page_media.time_budget(180) >= 1.4 * 180
