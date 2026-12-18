"""
The one picture a look sends (engine/agents/loop/visual_sheet.py) and the looks at videos, pages and documents through
the visual check's hook (visual_check.py, a fake vision model): the contact sheet's layout and frames, the frames chosen
where the picture changes (evenly spaced without a cut), the video's note (the subject's frames, what happens), the
repair asked below the score only for a tool that can be run again (the first video kept), the honest note when no
vision model has room or the answer is no verdict twice, a disagreement with the tool's own measurement said, an
AppliCE's repair through its versions, a document's first pages. The live case (2026-12-17): a 3D video "of a horse"
with no visible horse was told as a success.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from engine.agents.loop import visual_check as vc
from engine.agents.loop import visual_sheet as vs
from engine.tools.framework.base import ToolResult

REQUEST = "fammi un video 3D di un cavallo che pascola in un prato"
TOOLS = {"create_3d_scene": ("video", True), "resize_video": ("video", False), "artifact_publish": ("page", True),
         "create_document": ("document", True), "run_python": ("any", True)}


class Trace:
    def __init__(self):
        self.events = []

    def event(self, kind, text="", problem=True, **data):
        self.events.append((kind, text, problem, data))


def _loop(answers=(), vision=True):
    sent, notes = [], []
    answers = list(answers)

    async def chat(model, messages, tools=None, think=None, options=None, format=None, **kwargs):
        sent.append({"messages": messages, "format": format, "options": options})
        return {"content": answers.pop(0) if answers else ""}

    async def status(text):
        return None
    agent = SimpleNamespace(visual_check=True, visual_check_min_score=4, visual_check_timeout_s=5.0,
                            visual_check_max_tokens=200, visual_check_image_side=512, visual_check_max_looks=4)
    services = SimpleNamespace(settings=SimpleNamespace(agent=agent), residency=None, vision=None,
                               ollama=SimpleNamespace(chat=chat, gpu=SimpleNamespace(generation_busy=False)))
    loop = SimpleNamespace(
        _services=services, _config=SimpleNamespace(model=SimpleNamespace(name="vl", has_vision=vision),
                                                    stream_to_user=True),
        _ctx=SimpleNamespace(plan_mode=False, status=status), _trace=Trace(), echo_request=REQUEST, _request_text="",
        _last_request=([{"role": "user", "content": REQUEST}], {}), _tool_schemas=lambda: [],
        _think_mode=lambda: None, add_note=notes.append, _hidden_tools={},
        _tools={name: SimpleNamespace(visual_output=o, visual_repair=r) for name, (o, r) in TOOLS.items()})
    return loop, sent, notes


def _video_verdict(score, frames, happens="Un cavallo marrone cammina, poi bruca.", description="Un prato con un cavallo."):
    return json.dumps({"description": description, "subject": "cavallo", "subject_frames": frames,
                       "happens": happens, "score": score, "shows_request": bool(frames), "defects":
                       [] if frames else ["il cavallo non si vede"], "fix": "avvicina la camera al cavallo"})


def _picture(colour=(40, 120, 40), size=(64, 36)):
    return Image.new("RGB", size, colour)


def _fake_sheet(monkeypatch, frames=(2.3, 7.0, 9.9, 11.7, 13.4, 17.0)):
    async def video_sheet(path, side):
        sheet = vs.tiled([_picture() for _ in frames], [f"{n}" for n in range(1, len(frames) + 1)], side)
        return vs.Sheet(vs._png64(sheet, side), f"a contact sheet of {len(frames)} frames of the video {path.name}",
                        list(frames), 20.0)
    monkeypatch.setattr(vs, "video_sheet", video_sheet)


def _mp4(folder: Path, name="scene3d_forest_wide.mp4") -> Path:
    path = folder / name
    path.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    return path


# --------------------------------------------------------------------------- #
# The sheet
# --------------------------------------------------------------------------- #

def test_the_contact_sheet_layout_is_bounded_and_keeps_the_frames_big():
    assert vs.grid(6, 1280, 720, 1024)[:2] == (2, 3)                  # landscape frames: two columns
    assert vs.grid(6, 720, 1280, 1024)[:2] == (3, 2)                  # portrait frames: three columns
    assert vs.grid(1, 1280, 720, 1024) == (1, 1, 1024)
    sheet = vs.tiled([_picture(size=(1280, 720)) for _ in range(6)], [f"{n}  0:0{n}.0" for n in range(1, 7)], 1024)
    assert max(sheet.size) <= 1024 and sheet.size[0] > 1000
    corner = {sheet.getpixel((x, y)) for x in range(60) for y in range(40)}
    assert (0, 0, 0) in corner and (255, 255, 0) in corner              # the label sits on the first tile
    image = Image.open(io.BytesIO(base64.b64decode(vs._png64(sheet, 512))))
    assert max(image.size) == 512


def test_the_frames_are_chosen_where_the_picture_changes(monkeypatch, tmp_path):
    from engine.tools.media import video_watch

    async def cuts(path, workspace, threshold, scratch, timeout_s=0):
        return [4.0, 12.0]
    monkeypatch.setattr(video_watch, "scene_cuts", cuts)
    chosen = asyncio.run(vs.moments(tmp_path / "v.mp4", 20.0, tmp_path, 6))
    assert chosen == [1.0, 3.0, 6.0, 10.0, 14.0, 18.0]                # inside the shots 0-4, 4-12, 12-20

    async def none(*args, **kwargs):
        return []
    monkeypatch.setattr(video_watch, "scene_cuts", none)
    assert asyncio.run(vs.moments(tmp_path / "v.mp4", 12.0, tmp_path, 6)) == [1.0, 3.0, 5.0, 7.0, 9.0, 11.0]
    assert asyncio.run(vs.moments(tmp_path / "v.mp4", 0.5, tmp_path, 6)) == [0.25]   # a flash: one frame
    assert asyncio.run(vs.moments(tmp_path / "v.mp4", 600.0, tmp_path, 6)) == vs.even(600.0, 6)   # too long to search


# --------------------------------------------------------------------------- #
# A video
# --------------------------------------------------------------------------- #

def test_a_video_is_looked_at_on_one_sheet_and_its_subject_told_across_time(monkeypatch, tmp_path):
    _fake_sheet(monkeypatch)
    video = _mp4(tmp_path)
    loop, sent, notes = _loop([_video_verdict(5, [1, 2, 3, 4, 5, 6])])
    poster = tmp_path / "scene3d_forest_wide_poster.png"
    _picture().save(poster)
    asyncio.run(vc.after_call(loop, {"name": "create_3d_scene"}, ToolResult("ok", files=[video, poster])))
    assert len(sent) == 1 and len(sent[0]["messages"][-1]["images"]) == 1 and sent[0]["format"]["required"][1] == "subject"
    prompt = sent[0]["messages"][-1]["content"]
    assert "frames are numbered 1 to 6" in prompt and "cavallo" in prompt and "contact sheet of 6 frames" in prompt
    assert len(notes) == 1 and notes[0].startswith("[Visual check] scene3d_forest_wide.mp4, looked at:")
    assert "visible in frames 1, 2, 3, 4, 5, 6 of 6" in notes[0] and "cammina, poi bruca" in notes[0]
    assert "the video shows" in notes[0] and "repair round" not in notes[0]
    state = vc.state_of(loop)
    assert state.looks[0].kind == "video" and state.handled == {"scene3d_forest_wide.mp4"}
    assert any("prepare_s" in data for _, _, _, data in loop._trace.events)


def test_a_video_without_its_subject_asks_one_repair_and_keeps_the_first(monkeypatch, tmp_path):
    _fake_sheet(monkeypatch)
    video = _mp4(tmp_path)
    loop, sent, notes = _loop([_video_verdict(2, []), _video_verdict(4, [3, 4, 5])])
    result = ToolResult("ok", files=[video], structured={"seen": {"subject": "horse", "in_frame": 1.0, "seen": 1.0}})
    asyncio.run(vc.after_call(loop, {"name": "create_3d_scene"}, result))
    assert "NOT clearly visible in any of the 6 frames" in notes[0] and "Fix: avvicina la camera" in notes[0]
    assert "scene3d_forest_wide_first.mp4" in notes[0] and "Make it again" in notes[0]
    assert "DISAGREE" in notes[0] and "horse in the frame on 100%" in notes[0] and "in 0 of the 6" in notes[0]
    assert (tmp_path / "scene3d_forest_wide_first.mp4").is_file() and vc.take_repair(loop) is True
    second = _mp4(tmp_path, "scene3d_forest_wide_2.mp4")
    asyncio.run(vc.after_call(loop, {"name": "create_3d_scene"}, ToolResult("ok", files=[second])))
    assert "The first video scored 2/5, the repaired one 4/5: present scene3d_forest_wide_2.mp4" in notes[1]


def test_a_tool_that_cannot_repair_gets_the_honest_note_only(monkeypatch, tmp_path):
    _fake_sheet(monkeypatch)
    loop, _, notes = _loop([_video_verdict(1, [])])
    asyncio.run(vc.after_call(loop, {"name": "resize_video"}, ToolResult("ok", files=[_mp4(tmp_path, "small.mp4")])))
    assert "small.mp4, looked at" in notes[0] and "repair round" not in notes[0] and vc.take_repair(loop) is False
    assert not (tmp_path / "small_first.mp4").exists()


def test_no_verdict_twice_or_no_vision_is_never_a_description(monkeypatch, tmp_path):
    _fake_sheet(monkeypatch)
    loop, sent, notes = _loop(["it looks nice", json.dumps({"description": "x", "score": 4})])   # no subject_frames
    asyncio.run(vc.after_call(loop, {"name": "create_3d_scene"}, ToolResult("ok", files=[_mp4(tmp_path)])))
    assert len(sent) == 2 and "could NOT be looked at (the vision model gave no verdict)" in notes[0]
    again, sent, notes = _loop(["oops", _video_verdict(4, [2])])
    asyncio.run(vc.after_call(again, {"name": "create_3d_scene"}, ToolResult("ok", files=[_mp4(tmp_path)])))
    assert len(sent) == 2 and "visible in frames 2 of 6" in notes[0]                    # the retry answered
    blind, sent, notes = _loop([_video_verdict(5, [1])], vision=False)
    asyncio.run(vc.after_call(blind, {"name": "create_3d_scene"}, ToolResult("ok", files=[_mp4(tmp_path)])))
    assert sent == [] and "could NOT be looked at (no vision model with room" in notes[0]
    assert vc.state_of(blind).unseen == ["scene3d_forest_wide.mp4"]

    async def broken(path, side):
        return "ffmpeg is not installed here"
    monkeypatch.setattr(vs, "video_sheet", broken)
    plain, sent, notes = _loop([_video_verdict(5, [1])])
    asyncio.run(vc.after_call(plain, {"name": "run_python"}, ToolResult("ok", files=[_mp4(tmp_path, "anim.gif")])))
    assert sent == [] and "anim.gif could NOT be looked at (ffmpeg is not installed here)" in notes[0]


def test_the_measurement_and_the_look_agree_or_the_note_says_so():
    look = vc.Look("v.mp4", 4, True, kind="video", frames=[1.0, 2.0, 3.0], subject="horse", subject_frames=[1, 2])
    measured = ToolResult("ok", structured={"seen": {"subject": "horse", "in_frame": 0.9}})
    assert vc.disagreement(measured, look) == ""
    hidden = ToolResult("ok", structured={"seen": {"subject": "horse", "in_frame": 0.0}})
    assert "on 0% of its checked frames, the look saw it in 2 of the 3" in vc.disagreement(hidden, look)
    assert vc.disagreement(ToolResult("ok"), look) == ""                   # nothing measured: the look alone


# --------------------------------------------------------------------------- #
# A page and a document
# --------------------------------------------------------------------------- #

def test_an_applice_is_screenshot_and_repaired_through_its_versions(monkeypatch, tmp_path):
    shots = []

    async def page_sheet(loop, item, side):
        shots.append(item)
        return vs.Sheet(vs._png64(_picture((255, 255, 255)), side), f"a screenshot of the page {item.name}")
    monkeypatch.setattr(vs, "page_sheet", page_sheet)
    verdict = json.dumps({"description": "Una pagina bianca vuota.", "score": 1, "shows_request": False,
                          "defects": ["pagina vuota"], "fix": "mostra il menu del forno"})
    loop, sent, notes = _loop([verdict])
    card = {"kind": "artifact", "id": "a1", "title": "Forno Rossi", "version": 2}
    asyncio.run(vc.after_call(loop, {"name": "artifact_publish"}, ToolResult("Created", cards=[card])))
    assert shots[0].artifact == card and "screenshot" in sent[0]["messages"][-1]["content"]
    assert "Forno Rossi (version 2), looked at: Una pagina bianca vuota." in notes[0] and "the page shows" in notes[0]
    assert "Publish it again with a change that fixes this (version 2 stays in its history)" in notes[0]


def test_a_document_is_looked_at_by_its_first_pages(monkeypatch, tmp_path):
    async def prepared_document(*args, **kwargs):
        return vs.Sheet(vs._png64(_picture((250, 250, 250)), 256), "the document report.pdf, its first 2 pages side by side")
    monkeypatch.setattr(vs, "_document", lambda path, side: asyncio.run(prepared_document()))
    pdf = tmp_path / "report.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    verdict = json.dumps({"description": "Un titolo e due grafici.", "score": 5, "shows_request": True,
                          "defects": [], "fix": ""})
    loop, sent, notes = _loop([verdict])
    asyncio.run(vc.after_call(loop, {"name": "create_document"}, ToolResult("ok", files=[pdf])))
    assert "first 2 pages side by side" in sent[0]["messages"][-1]["content"]
    assert notes[0].startswith("[Visual check] report.pdf, looked at: Un titolo e due grafici.")
    assert "the document shows" in notes[0]


def test_a_coding_turn_looks_only_when_its_task_asks_for_a_picture_or_a_video(tmp_path):
    video = _mp4(tmp_path)
    loop, _, _ = _loop()
    loop._config.coding = True
    loop.echo_request = "scrivi uno script che genera un'animazione gif di una palla"
    assert vc.images_to_check(loop, {"name": "run_python"}, ToolResult("ok", files=[video])) == [video]
    loop.echo_request = "refactor the parser and run the tests"
    assert vc.images_to_check(loop, {"name": "run_python"}, ToolResult("ok", files=[video])) == []
    assert vc.asks_visual("make a short video of the sunset") and vc.asks_visual("fammi un video")


def test_an_applice_page_is_read_from_its_version_for_its_owner_only(monkeypatch, tmp_path):
    from engine.tools.artifacts import common

    class Store:
        def manifest(self, artifact_id, number):
            return {"index.html": {}, "app.js": {}} if number == 2 else {}

        def read_file(self, artifact_id, number, path):
            return (f"{artifact_id}/{number}/{path}".encode(), {})

    class Service:
        store = Store()

        def get(self, artifact_id, viewer):
            if viewer != "owner":
                raise LookupError("not found")
            return {"id": artifact_id, "current_version": 3}
    monkeypatch.setattr(common, "service_of", lambda context: Service())
    monkeypatch.setattr(common, "viewer_of", lambda context: context.viewer)
    loop = SimpleNamespace(_ctx=SimpleNamespace(viewer="owner"))
    files = vs.artifact_files(loop, {"id": "a1", "version": 2})
    assert files == {"index.html": b"a1/2/index.html", "app.js": b"a1/2/app.js"}       # the version published
    assert vs.artifact_files(SimpleNamespace(_ctx=SimpleNamespace(viewer="guest")), {"id": "a1"}) == \
        "the AppliCE could not be opened"
    page = tmp_path / "site" / "index.html"
    page.parent.mkdir()
    page.write_text("<h1>x</h1>")
    (page.parent / "style.css").write_text("h1{}")
    assert sorted(vs.folder_files(page)) == ["index.html", "style.css"]
