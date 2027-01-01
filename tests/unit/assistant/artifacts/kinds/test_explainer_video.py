"""
The animated explanation as a video (the mp4 export): the recording page plays every step by itself, each for the
time the kind gives it (long enough for its caption, the whole capped), checked in headless Chrome on Playwright's
clock; the export makes an H.264 MP4 of that length (ffprobe reads it) where Chrome and ffmpeg are installed.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import explainer
from engine.assistant.artifacts.kinds.page_media import missing_browser
from tests.support.applice_browser import browser, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

SHORT = """# Rain
box: Cloud
box: Ground

1. Cloud | Droplets grow inside the cloud.
2. Cloud -> Ground [rain] | They fall as rain.
3. Ground | The ground soaks it up.
"""


def test_each_step_has_a_readable_time_and_the_whole_is_capped():
    data = explainer.read({explainer.ENTRY: SHORT})[0]
    times = explainer.timings(data)
    low, high = explainer.STEP_SECONDS
    assert len(times) == 3 and all(low <= value <= high for value in times)
    assert explainer.video_seconds(data) == pytest.approx(explainer.INTRO_SECONDS + sum(times) + explainer.END_SECONDS)
    long = "# Long\nbox: A\nbox: B\n" + "".join(f"{n}. A -> B | " + "word " * 30 + "\n" for n in range(1, 41))
    many = explainer.read({explainer.ENTRY: long})[0]
    assert len(many["steps"]) == 40
    assert explainer.video_seconds(many) <= explainer.MAX_VIDEO_SECONDS
    assert min(explainer.timings(many)) >= explainer.MIN_STEP_SECONDS
    assert not kinds.export("explainer", "mp4", {explainer.ENTRY: "# Empty\n"}, "Empty").ok


def test_the_recording_page_plays_every_step_with_its_caption(tmp_path):
    page_file = tmp_path / "index.html"
    page_file.write_text(explainer.render_page({explainer.ENTRY: SHORT}, "Rain", recording=True), encoding="utf-8")
    data = explainer.read({explainer.ENTRY: SHORT})[0]
    times = explainer.timings(data)
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(viewport={"width": 1280, "height": 720}, locale="en-US")
            context.clock.install(time=0)
            page = context.new_page()
            errors = watch_errors(page)
            page.goto(page_file.as_uri())
            page.clock.pause_at(int(page.evaluate("Date.now()")))
            assert page.locator(".ex-bar").is_hidden() and page.locator(".ex-list").is_hidden()
            seen = []
            elapsed = 0
            for wanted in [explainer.INTRO_SECONDS] + times:
                page.clock.run_for(int(wanted * 1000) - 50 if seen else int(wanted * 1000) + 50)
                elapsed += wanted
                seen.append((page.locator(".ex-count").inner_text(), page.locator(".ex-say").inner_text()))
                page.clock.run_for(100)
            assert [count for count, _ in seen[:3]] == ["1 / 3", "2 / 3", "3 / 3"]
            assert [say for _, say in seen[:3]] == ["Droplets grow inside the cloud.", "They fall as rain.",
                                                    "The ground soaks it up."]
            assert page.locator(".ex-wide .ex-s.ex-on").count() == 2 and errors == []
        finally:
            chrome.close()


@pytest.mark.skipif(missing_browser() is not None or not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
                    reason="the video needs Chrome, ffmpeg and ffprobe")
def test_the_mp4_export_is_a_video_of_every_step():
    data = explainer.read({explainer.ENTRY: SHORT})[0]
    result = kinds.export("explainer", "mp4", {explainer.ENTRY: SHORT}, "Rain")
    assert result.ok, result.message
    assert result.filename == "Rain.mp4" and result.media_type == "video/mp4"
    probe = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_entries",
                            "format=duration:stream=codec_name,width,height", "-"], input=result.content,
                           capture_output=True, timeout=60, check=True)
    found = json.loads(probe.stdout)
    stream = found["streams"][0]
    assert stream["codec_name"] in ("h264", "mpeg4") and (stream["width"], stream["height"]) == (1280, 720)
    assert float(found["format"]["duration"]) == pytest.approx(explainer.video_seconds(data), abs=0.3)
