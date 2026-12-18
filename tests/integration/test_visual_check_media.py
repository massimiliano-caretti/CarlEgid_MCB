"""
Look before describing, on real files (engine/agents/loop/visual_check.py, visual_sheet.py): a short mp4 made here by
ffmpeg (two seconds of colour bars, then a red square moving on blue: one picture change) is looked at on ONE contact
sheet whose frames fall on both sides of the change, and a small html page with its stylesheet beside it is looked at
through the offline headless browser of the PNG export. The vision model is a fake that reads the picture it is sent.
Skipped where ffmpeg, or the browser and Playwright, are not installed.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest
from PIL import Image

from engine.agents.loop import visual_check as vc
from engine.tools.framework.base import ToolResult


def _loop(verdict: str):
    seen, notes = [], []

    async def chat(model, messages, tools=None, think=None, options=None, format=None, **kwargs):
        seen.append(messages[-1])
        return {"content": verdict}

    async def status(text):
        return None
    agent = SimpleNamespace(visual_check=True, visual_check_min_score=3, visual_check_timeout_s=30.0,
                            visual_check_max_tokens=200, visual_check_image_side=1024, visual_check_max_looks=4)
    loop = SimpleNamespace(
        _services=SimpleNamespace(settings=SimpleNamespace(agent=agent), residency=None, vision=None,
                                  ollama=SimpleNamespace(chat=chat, gpu=SimpleNamespace(generation_busy=False))),
        _config=SimpleNamespace(model=SimpleNamespace(name="vl", has_vision=True), stream_to_user=True),
        _ctx=SimpleNamespace(plan_mode=False, status=status), _trace=SimpleNamespace(event=lambda *a, **k: None),
        echo_request="a red square moving across a blue screen", _request_text="",
        _last_request=([{"role": "user", "content": "x"}], {}), _tool_schemas=lambda: [], _think_mode=lambda: None,
        add_note=notes.append, _hidden_tools={}, _tools={"run_python": SimpleNamespace(visual_output="any",
                                                                                       visual_repair=True)})
    return loop, seen, notes


def _picture(message) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(message["images"][0]))).convert("RGB")


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg is not installed")
def test_a_real_video_is_looked_at_on_one_contact_sheet(tmp_path):
    video = tmp_path / "square.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:d=2:r=24",
                    "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=2:r=24", "-f", "lavfi",
                    "-i", "color=c=red:s=40x40:d=2:r=24", "-filter_complex",
                    "[1][2]overlay=x='t*120':y=100[b];[0][b]concat=n=2:v=1:a=0,format=yuv420p", str(video)],
                   check=True, timeout=60)
    verdict = json.dumps({"description": "Colour bars, then a red square on blue.", "subject": "red square",
                          "subject_frames": [4, 5, 6], "happens": "the square moves right", "score": 4,
                          "shows_request": True, "defects": [], "fix": ""})
    loop, seen, notes = _loop(verdict)
    asyncio.run(vc.after_call(loop, {"name": "run_python"}, ToolResult("ok", files=[video])))
    assert len(seen) == 1 and "contact sheet of" in seen[0]["content"] and "the whole video" in seen[0]["content"]
    look = vc.state_of(loop).looks[0]
    assert 4 <= len(look.frames) <= 6 and look.duration == pytest.approx(4.0, abs=0.2)
    assert min(look.frames) < 2.0 < max(look.frames)                   # both sides of the picture change
    sheet = _picture(seen[0])
    assert max(sheet.size) <= 1024
    blues = sum(1 for x in range(0, sheet.size[0], 8) for y in range(0, sheet.size[1], 8)
                if sheet.getpixel((x, y))[2] > 200 and sheet.getpixel((x, y))[0] < 60)
    assert blues > 50                                                  # the blue frames are on the sheet
    assert "visible in frames 4, 5, 6" in notes[0] and "square moves right" in notes[0]


@pytest.mark.skipif(shutil.which("google-chrome") is None and shutil.which("chromium") is None,
                    reason="no Chrome or Chromium")
def test_a_real_page_is_looked_at_in_the_offline_browser(tmp_path):
    pytest.importorskip("playwright")
    folder = tmp_path / "site"
    folder.mkdir()
    (folder / "style.css").write_text("body { background: rgb(200, 30, 30); margin: 0 } h1 { color: white }")
    page = folder / "index.html"
    page.write_text('<!doctype html><link rel="stylesheet" href="style.css"><h1>Forno Rossi</h1>', encoding="utf-8")
    verdict = json.dumps({"description": "A red page with a white title.", "score": 4, "shows_request": True,
                          "defects": [], "fix": ""})
    loop, seen, notes = _loop(verdict)
    asyncio.run(vc.after_call(loop, {"name": "run_python"}, ToolResult("ok", files=[page])))
    assert len(seen) == 1 and "screenshot of the page index.html" in seen[0]["content"]
    shot = _picture(seen[0])
    assert shot.getpixel((shot.size[0] - 5, shot.size[1] - 5)) == pytest.approx((200, 30, 30), abs=3)  # its css
    assert notes[0].startswith("[Visual check] index.html, looked at: A red page")
