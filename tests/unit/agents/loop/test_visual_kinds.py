"""
What a turn made for the eye (engine/agents/loop/visual_kinds.py, owner 2026-12-18: videos, pages and documents are
looked at too): the declarations of the real tools, what of a result each kind takes, the zero-cost path of every
other call (a seeded run over many tool and result shapes), and the final answer's claims about a video checked
against the look (visual_claims.py: the live 2026-12-18 answer told "the horse runs" while it walks, then grazes).
"""

from __future__ import annotations

import asyncio
import random
import time
from pathlib import Path
from types import SimpleNamespace

from engine.agents.loop import visual_check as vc
from engine.agents.loop import visual_claims, visual_kinds as vk, visual_look, visual_sheet
from engine.agents.loop.visual_check import VisualState
from engine.agents.loop.visual_look import Look
from engine.tools.framework.base import ToolResult

DECLARED = {"run_python": ("any", True), "python_session": ("any", True), "generate_image": ("image", True),
            "edit_image": ("image", True), "create_diagram": ("image", True), "create_svg": ("image", True),
            "generate_video": ("video", True), "extend_video": ("video", True), "create_3d_scene": ("video", True),
            "add_audio_to_video": ("video", False), "resize_video": ("video", False),
            "artifact_publish": ("page", True), "create_document": ("document", True),
            "compile_latex": ("document", True)}


def test_the_real_tools_declare_what_they_make():
    from tests.support.registered_tools import unique_tools

    tools = unique_tools()
    for name, (output, repair) in DECLARED.items():
        assert (tools[name].visual_output, tools[name].visual_repair) == (output, repair), name
    others = {name for name, tool in tools.items() if tool.visual_output}
    assert others == set(DECLARED)                     # nothing else is looked at (a new one: add it here on purpose)
    for tool in tools.values():
        assert tool.visual_output in ("", *vk.EXTENSIONS, vk.ANY)


def _loop(**tools):
    return SimpleNamespace(_tools={name: SimpleNamespace(visual_output=o, visual_repair=r)
                                   for name, (o, r) in tools.items()}, _hidden_tools={})


def test_what_each_declaration_takes_from_a_result(tmp_path):
    files = [tmp_path / name for name in ("a.png", "clip.mp4", "anim.GIF", "page.html", "r.pdf", "s.pptx", "d.csv",
                                          "scene.glb")]
    result = ToolResult("ok", files=files, cards=[{"kind": "artifact", "id": "x1", "title": "Forno", "version": 3}])
    assert [m.kind for m in vk.made("any", result)] == ["image", "video", "video", "page", "document", "document",
                                                         "page"]
    assert [m.name for m in vk.made("video", result)] == ["clip.mp4", "anim.GIF"]   # the poster and the glb: not
    assert [m.name for m in vk.made("image", result)] == ["a.png"]
    assert [m.name for m in vk.made("page", result)] == ["page.html", "Forno (version 3)"]
    assert vk.made("page", result)[-1].artifact["id"] == "x1"
    assert vk.made("document", ToolResult("ok", files=[tmp_path / "t.xlsx"])) == []
    loop = _loop(create_3d_scene=("video", True), resize_video=("video", False))
    assert vk.declared(loop, "create_3d_scene") == ("video", True) and vk.declared(loop, "resize_video") == ("video", False)
    assert vk.declared(loop, "read_file") == ("", False) and vk.declared(SimpleNamespace(), "run_python") == ("", False)


def test_each_kind_has_its_question():
    video = vk.rubric("video", detail="a contact sheet of 6 frames", made="Blender", request="un cavallo", count=6)
    assert "1 to 6" in video and "subject_frames" in video and "un cavallo" in video and "EVERY frame" in video
    assert video.startswith("[Visual check by the system")
    assert "screenshot" in vk.rubric("page", detail="x", made="y", request="z")
    assert "first pages" in vk.rubric("document", detail="x", made="y", request="z")
    assert vk.schema("video")["required"][:4] == ["description", "subject", "subject_frames", "happens"]
    assert vk.schema("image") is visual_look.VERDICT_SCHEMA


# --------------------------------------------------------------------------- #
# The zero-cost path: a seeded run over many tool and result shapes
# --------------------------------------------------------------------------- #

NAMES = ["read_file", "write_file", "run_shell", "web_search", "fetch_webpage", "show_to_user", "upscale_image",
         "convert_graphic", "play_media", "analyze_video", "pdf_ops", "graphics_animate", "mcp_x_tool", "ask_user"]
SUFFIXES = [".png", ".jpg", ".svg", ".mp4", ".gif", ".webm", ".html", ".pdf", ".pptx", ".docx", ".csv", ".txt", ".wav",
            ".glb", ""]


def test_a_call_that_made_nothing_visual_costs_nothing(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("a look was prepared for a call that made nothing to look at")
    monkeypatch.setattr(visual_look, "judge", forbidden)
    monkeypatch.setattr(visual_sheet, "prepared", forbidden)
    monkeypatch.setattr(Path, "is_file", forbidden)                 # not even a stat
    rng = random.Random(1218)
    declared = {name: SimpleNamespace(visual_output=output, visual_repair=repair)
                for name, (output, repair) in DECLARED.items()}
    undeclared = {name: SimpleNamespace() for name in NAMES}
    agent = SimpleNamespace(visual_check=True, visual_check_max_looks=4)
    calls = 0
    for _ in range(3000):
        notes = []
        loop = SimpleNamespace(_tools={**declared, **undeclared}, _hidden_tools={}, add_note=notes.append,
                               _services=SimpleNamespace(settings=SimpleNamespace(agent=agent)),
                               _config=SimpleNamespace(stream_to_user=True, coding=False),
                               _ctx=SimpleNamespace(plan_mode=False))
        files = [tmp_path / f"f{index}{rng.choice(SUFFIXES)}" for index in range(rng.randint(0, 4))]
        cards = [{"kind": rng.choice(["artifact", "arena", "choices"]), "id": "a"}] if rng.random() < 0.3 else None
        shape = rng.random()
        if shape < 0.5:                       # a tool that declares nothing, whatever it returns
            name, result = rng.choice(NAMES), ToolResult("x", ok=rng.random() < 0.8, files=files, cards=cards)
        elif shape < 0.75:                    # a declared tool that failed
            name, result = rng.choice(list(DECLARED)), ToolResult.failure("no")
            result.files, result.cards = files, cards
        else:                                 # a declared tool whose result holds nothing of its kind
            name = rng.choice(list(DECLARED))
            output = DECLARED[name][0]
            plain = [path for path in files if not vk.kind_of(path) or (output not in ("any", vk.kind_of(path)))]
            result = ToolResult("x", files=plain, cards=None if output in ("page", "any") else cards)
        asyncio.run(vc.after_call(loop, {"name": name}, result))
        assert notes == [] and vc.state_of(loop) is None
        calls += 1
    loop = SimpleNamespace(_tools=undeclared, _hidden_tools={})
    result = ToolResult("x", files=[tmp_path / "a.png", tmp_path / "b.mp4"])
    started = time.perf_counter()
    for _ in range(20000):
        assert vc.to_look(loop, {"name": "read_file"}, result) == []
    assert (time.perf_counter() - started) / 20000 < 50e-6 and calls == 3000     # microseconds, not milliseconds


# --------------------------------------------------------------------------- #
# The answer about a video, checked against the look
# --------------------------------------------------------------------------- #

def _claims_loop(*looks):
    agent = SimpleNamespace(visual_claims_check=True, visual_check_min_score=4)
    loop = SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=agent)), _trace=None)
    loop._visual_check = VisualState(looks=list(looks))
    return loop


def _video_look(subject_frames, happens, description="Un prato verde con abeti e montagne innevate sullo sfondo.",
                score=4):
    return Look("scene3d.mp4", score, True, [], "", description, "video", [2.3, 7.0, 9.9, 11.7, 13.4, 17.0],
                "un cavallo", list(subject_frames), happens, 20.0)


def test_a_motion_no_look_saw_is_withdrawn_at_once():
    walks = _claims_loop(_video_look([1, 2, 3, 4, 5, 6], "Un cavallo marrone cammina verso destra, poi bruca l'erba."))
    note = visual_claims.note(walks, "Ecco il video: il cavallo corre nel prato tra gli abeti.")
    assert "running" in note and "the video shows" in note and "visible in frames 1, 2, 3, 4, 5, 6 of 6" in note
    assert visual_claims.note(walks, "Ecco il video: il cavallo cammina nel prato, poi bruca l'erba.") == ""
    image = _claims_loop(Look("a.png", 5, True, [], "", "Un prato verde con abeti."))
    assert visual_claims.note(image, "Ecco il prato con gli abeti, che corre fino alla valle.") == ""   # a picture


def test_a_subject_seen_in_no_frame_cannot_be_told():
    absent = _claims_loop(_video_look([], "Nulla si muove; nessun cavallo è visibile.", score=2))
    note = visual_claims.note(absent, "Ecco il video del cavallo nel prato con gli abeti.")
    assert "living" in note and "NOT visible in any of the 6 frames" in note
    honest = "Nel video non si vede il cavallo: solo il prato con gli abeti e le montagne innevate."
    assert visual_claims.note(absent, honest) == ""                  # a clause that denies claims nothing
    assert visual_claims.note(absent, "Il cavallo pascola, non si vede bene.") != ""   # the first clause claims it
    assert visual_claims.note(absent, "Ecco il prato con gli abeti e le montagne innevate.") == ""
