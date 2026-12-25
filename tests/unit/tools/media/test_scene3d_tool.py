"""
create_3d_scene (engine/tools/media/scene3d.py) on the real engine services, Blender replaced by a fake run that
writes small frames (the real Blender: tests/integration/test_scene3d_blender.py):
  - off by default: not registered, so no prompt changes; on: registered once, keyword-only, never a default tool or a
    semantic extra; offered only by the words of a 3D scene / animation / video or a Blender render, while
    create_3d_model keeps its own words;
  - refused before anything runs: the switch off, a news turn (a made-up video of a real event), a real or named
    person, a length over the limit, an unknown choice, an identity key;
  - a good call: MP4 + poster in outputs/, structured result, status lines; a weak model's spec completed from the
    request's own words (the bowl and the table it left out); glass and water render with Cycles on the GPU, and
    EEVEE draws them when too little GPU memory is free for Cycles; EEVEE with too little GPU memory free, or a
    black frame, is redone with Cycles on the CPU with a note;
  - through `carlegid mcp-serve`: listed only when allow_modifying names it, strict input check, structured output
    conforming to its schema.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.formats.scene3d import runner
from engine.tools.framework.base import ToolContext
from engine.tools.media import scene3d
from engine.tools.media.scene3d import TOOL_NAME, Create3DSceneTool, register_scene3d_tool

KITS = ("beach", "ocean", "sky", "actors", "gulls", "camera", "look")
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")


class FakeBlender:
    """
    run_blender's stand-in: frames written as small PNGs, the events Blender prints (the probe, and the plan it reads
    back from control.json between two frames, as blender_side/main.py does), each passed to the pacer as the runner
    does; a scripted failure first. frame_s: a frame's seconds, or frame_s(frame, plan in force) for a machine whose
    load changes; timeout_after: frames rendered before Blender's time limit ends the run; build_s: the build it says
it took (learned per kind of scene: 6 s and Blender's start are the model's 8 s).
    """

    def __init__(self, fail_first: dict | None = None, frame_s=0.5, first_s: float = 0.5,
                 timeout_after: int = 0, build_s: float = 6.0):
        self.calls: list[dict] = []
        self.fail_first = fail_first
        self.frame_s, self.first_s, self.timeout_after, self.build_s = frame_s, first_s, timeout_after, build_s
        self.controls: list[dict] = []
        self.limits: list[float] = []

    def seconds(self, frame: int, control: dict) -> float:
        if frame == 1:
            return self.first_s
        return self.frame_s(frame, control) if callable(self.frame_s) else self.frame_s

    async def __call__(self, context, blender, plan_path, job_dir, *, timeout_s, gpu, cache_dir, assets_dir="",
                       on_event=None, pace_check=None, pacer=None):
        from PIL import Image

        self.limits.append(timeout_s)
        plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
        self.calls.append({"engine": plan["render"]["engine"], "gpu": gpu, "frames": plan["frame_end"]})
        if self.fail_first and len(self.calls) == 1:
            return runner.BlenderRun(3, [{"event": "start"}, {"event": "frame", "done": 1, "of": 24},
                                         {"event": "error", **self.fail_first}])
        engine = "BLENDER_EEVEE" if plan["render"]["engine"] == "eevee" else "CYCLES"
        events: list[dict] = []

        def say(event: dict) -> str:
            events.append(event)
            if on_event:
                on_event(event)
            return pacer(event) if pacer else ""

        say({"event": "start", "kits": [s["kit"] for s in plan["steps"]]})
        say({"event": "built", "seconds": self.build_s, "engine": engine, "device": "GPU" if gpu else "CPU"})
        frames = Path(job_dir) / "frames"
        frames.mkdir(exist_ok=True)
        total, probe_n = plan["frame_end"], int((plan.get("pace") or {}).get("probe") or 0)
        control = {"seq": 0, **{key: plan["render"][key] for key in ("engine", "device", "samples", "scale", "step",
                                                                     "denoise") if key in plan["render"]}}
        frame, rendered = 1, 0
        while frame <= total:
            Image.new("RGB", (32, 18), (200, 180, 140)).save(frames / f"frame_{frame:04d}.png")
            rendered += 1
            step = int(control.get("step") or 1)
            done = min(total, frame + step - 1)
            reason = say({"event": "frame", "frame": frame, "done": done, "of": total, "ctl": control["seq"],
                          "first": frame == 1, "seconds": self.seconds(frame, control)})
            if not reason and probe_n and rendered == probe_n and total > probe_n:
                reason = say({"event": "probe", "frames": probe_n, "done": done})
            written = Path(job_dir) / "control.json"
            newer = json.loads(written.read_text()) if written.is_file() else {}
            if not reason and newer.get("seq", 0) > control["seq"]:
                self.controls.append(newer)
                control = newer
                if newer.get("redo"):
                    for old in range(1, done + 1):
                        (frames / f"frame_{old:04d}.png").unlink(missing_ok=True)
                    frame = 1
                    continue
            if reason:
                stop = {"event": "error", "kind": "too_slow", "message": f"stopped early, it would not finish in "
                        f"time: {reason}"}
                return runner.BlenderRun(3, events + [stop])
            if self.timeout_after and rendered >= self.timeout_after:
                return runner.BlenderRun(-1, events, "Timed out", 30.0, timed_out=True)
            frame = done + 1
            await asyncio.sleep(0)                            # Blender's lines arrive over time
        events.append({"event": "done", "seconds": 3.0, "rendered": rendered, "skipped": 0})
        return runner.BlenderRun(0, events, "", 3.0)


@pytest.fixture
def on(services, monkeypatch):
    services.settings.scene3d.enabled = True
    services.settings.scene3d.render = "cycles"
    monkeypatch.setattr("engine.formats.mesh3d.programs.find_blender", lambda configured="": "/usr/bin/blender")
    fake = FakeBlender()
    monkeypatch.setattr(runner, "run_blender", fake)
    monkeypatch.setattr("engine.formats.scene3d.plan.available_kits", lambda folder=None: set(KITS))
    return fake


def _context(services, request: str = "fammi un video 3d della spiaggia") -> tuple[ToolContext, list]:
    statuses: list = []

    async def emit(event):
        if event.type == "status":
            statuses.append(event.data)

    context = ToolContext(conversation_id="scene3d-tool", model_name="m", services=services, emit=emit)
    context.delegation = SimpleNamespace(request_text=request)
    return context, statuses


def _run(services, arguments: dict, request: str = "fammi un video 3d della spiaggia"):
    context, statuses = _context(services, request)
    return asyncio.run(Create3DSceneTool().run(arguments, context)), statuses


def test_off_by_default_and_registered_once_when_on(services):
    assert services.settings.scene3d.enabled is False and services.tools.get(TOOL_NAME) is None
    assert register_scene3d_tool(services) is False and services.tools.get(TOOL_NAME) is None
    services.settings.scene3d.enabled = True
    assert register_scene3d_tool(services) and register_scene3d_tool(services)
    assert isinstance(services.tools.get(TOOL_NAME), Create3DSceneTool)
    assert services.permissions.policy_for(TOOL_NAME) == "ask"


@pytest.mark.parametrize("request_text", [
    "fammi un video 3D di maratoneti e ciclisti che corrono sulla spiaggia, mare mosso, sole, nuvole e qualche gabbiano",
    "make a 3D animation of a beach at sunset", "una scena 3d con il mare", "renderizza un video con Blender",
    "une vidéo 3D de la plage", "ein 3D-Video vom Strand", "um vídeo 3D da praia", "做一个3D动画", "3Dアニメを作って"])
def test_offered_only_by_its_words_and_only_while_registered(request_text):
    from engine.agents.tool_choice.tool_selector import ToolSelector, keyword_tool_names

    lowered = request_text.lower()
    assert TOOL_NAME not in keyword_tool_names(lowered)
    on = ToolSelector(SimpleNamespace(get=lambda name: Create3DSceneTool() if name == TOOL_NAME else None), None, "e")
    off = ToolSelector(SimpleNamespace(get=lambda name: None), None, "e")
    assert on.optional_keyword_tools(lowered) == [TOOL_NAME] and off.optional_keyword_tools(lowered) == []


@pytest.mark.parametrize("request_text", [
    "crea un modello 3d da stampare", "3d print a vase", "fammi un video di un gatto", "make a short video clip",
    "stampa 3d di un vaso", "explain the scene in chapter 3", "un video 3d-printed parts review"])
def test_other_requests_never_see_it_and_3d_models_keep_their_tool(request_text):
    from engine.agents.tool_choice.tool_selector import ToolSelector, keyword_tool_names

    on = ToolSelector(SimpleNamespace(get=lambda name: Create3DSceneTool() if name == TOOL_NAME else None), None, "e")
    assert on.optional_keyword_tools(request_text.lower()) == []
    assert "create_3d_model" in keyword_tool_names("crea un modello 3d da stampare")


def test_never_in_the_default_tools_or_a_semantic_extra():
    from engine.agents.tool_choice.tool_selector import CODING_TOOLS, CORE_TOOLS, KEYWORD_ONLY_TOOLS
    from engine.tools.framework.catalogue import TOOLS
    from engine.tools.framework.registry import default_tools

    assert TOOL_NAME in KEYWORD_ONLY_TOOLS and Create3DSceneTool.keyword_only
    assert TOOL_NAME not in CORE_TOOLS and TOOL_NAME not in CODING_TOOLS
    assert not [spec for _, spec in TOOLS if TOOL_NAME in spec]
    assert TOOL_NAME not in {tool.name for tool in default_tools()}


def test_refused_while_off(services):
    result, _ = _run(services, {})
    assert not result.ok and "scene3d.enabled" in result.output


@pytest.mark.parametrize("arguments, request_text, words", [
    ({}, "fammi un video 3d di cosa è successo oggi a Milano", "made-up video of a real event is a fake"),
    ({"people": [{"kind": "runner", "count": 3}]}, "un video 3d con tre corridori identici a Usain Bolt",
     "never a real or named person"),
    ({"seconds": 600}, "un video 3d lungo", "at most 60 s"),
    ({"shot": "drone"}, "un video 3d", "not one of wide, tracking"),
    ({"people": [{"kind": "runner", "name": "Usain Bolt"}]}, "un video 3d", "synthetic"),
    ({"setting": "room", "objects": [{"what": "uomo", "motion": "walk"}]}, "un video 3d di un uomo identico a un vip",
     "never a real or named person"),
    ({"objects": [{"what": "goldfish", "name": "Nemo"}, {"what": "x", "where": "zigzag"}]}, "un video 3d",
     "is not one of on, in, under"),
    ({"objects": [{"count": 2}]}, "un video 3d", "say what the object is"),
])
def test_refusals_come_before_anything_runs(services, on, arguments, request_text, words):
    result, _ = _run(services, arguments, request_text)
    assert not result.ok and words in result.output and on.calls == []


def test_without_blender_it_says_how_to_install(services, on, monkeypatch):
    monkeypatch.setattr("engine.formats.mesh3d.programs.find_blender", lambda configured="": "")
    result, _ = _run(services, {})
    assert not result.ok and "Blender is not installed" in result.output and on.calls == []


@needs_ffmpeg
def test_a_good_call_delivers_the_video_with_its_structured_result(services, on):
    result, statuses = _run(services, {"seconds": 1, "waves": 0.8, "gulls": 5, "shot": "wide",
                                       "people": [{"kind": "cyclist", "count": 2}]})
    assert result.ok, result.output
    data = result.structured
    assert data["frames"] == 24 and data["fps"] == 24 and data["resolution"] == "1280x720"
    assert data["engine"] == "CYCLES" and data["device"] == "CPU" and data["timings"]["per_frame_s"] == 0.5
    assert Path(data["video"]).name == "scene3d_beach_wide.mp4" and Path(data["video"]).is_file()
    assert [Path(f).name for f in data["files"]] == ["scene3d_beach_wide.mp4", "scene3d_beach_wide_poster.png"]
    assert "AI-generated mark" in result.output and "synthetic (MakeHuman)" in result.output
    assert "(route: procedural builder)" in result.output and "not a measurement" in result.output     # OBJ-5
    assert on.calls == [{"engine": "cycles", "gpu": False, "frames": 24}]
    texts = " | ".join(str(status) for status in statuses)
    assert "Building the 3D scene" in texts and "frame 24 of 24" in texts and "Encoding the 3D video" in texts


@needs_ffmpeg
@pytest.mark.parametrize("restricted, switch, marked", [(False, True, True), (False, False, False), (True, False, True)])
def test_the_plan_tells_blender_whether_to_mark_the_blend(services, on, restricted, switch, marked):
    """media.ai_mark off leaves out only the owner's own .blend, and a copy of an earlier run is never delivered."""
    services.settings.media.ai_mark = switch
    context, _ = _context(services)
    context.restricted = restricted
    arguments = {"environment": {"kind": "beach"}, "seconds": 1, "quality": "preview"}
    assert asyncio.run(Create3DSceneTool().run(arguments, context)).ok
    plan_path = next((context.workspace / "scene3d").glob("*/plan.json"))
    assert json.loads(plan_path.read_text(encoding="utf-8"))["ai_mark"] is marked
    (plan_path.parent / "scene.blend").write_bytes(b"left by an earlier run")
    again = asyncio.run(Create3DSceneTool().run(arguments, context))
    assert again.ok and not [path for path in again.files if path.suffix == ".blend"]


@needs_ffmpeg
def test_a_blend_that_cannot_be_marked_is_left_out_with_a_note_and_the_video_is_delivered(services, on, monkeypatch):
    async def render(*args, **kwargs):
        run = await on(*args, **kwargs)
        run.events.append({"event": "dropped", "format": "blend", "reason": "no scene to mark"})
        return run

    monkeypatch.setattr(runner, "run_blender", render)
    result, _ = _run(services, {"seconds": 1, "quality": "preview", "outputs": {"blend": True}})
    assert result.ok and Path(result.structured["video"]).is_file()
    assert not [path for path in result.files if path.suffix == ".blend"]
    assert ".blend copy was NOT delivered" in result.output and "no scene to mark" in result.output


@needs_ffmpeg
def test_the_owners_goldfish_scene_is_composed_and_said(services, on, monkeypatch):
    monkeypatch.setattr("engine.formats.scene3d.plan.available_kits",
                        lambda folder=None: set(KITS) | {"setting", "lighting", "objects", "shot"})
    result, _ = _run(services, {"seconds": 1, "setting": "room", "objects": [
        {"what": "pesce rosso", "where": "in", "of": "acquario sferico", "motion": "swim"},
        {"what": "acquario sferico", "where": "on", "of": "tavolo rotondo"}, {"what": "tavolo rotondo"},
        {"what": "zorblax"}]},
        "un'animazione 3D di un pesce rosso dentro un acquario sferico su un tavolo in una sala")
    assert result.ok, result.output
    assert "Scene (as planned): room, window light; 1 goldfish (swim) in the acquario sferico; 1 fishbowl on the tavolo rotondo"\
        in result.output
    assert "'zorblax' is not in the object library: drawn as a simple shape" in result.output
    assert Path(result.structured["video"]).name == "scene3d_room_tracking.mp4"
    assert "synthetic (MakeHuman)" not in result.output and "mannequins" not in result.output


@needs_ffmpeg
def test_a_weak_models_spec_is_completed_from_the_request(services, on, monkeypatch):
    """The live run of 2026-12-17: qwen3.5:4b gave only the goldfish; the request names the bowl and the table."""
    monkeypatch.setattr("engine.formats.scene3d.plan.available_kits",
                        lambda folder=None: set(KITS) | {"setting", "lighting", "objects", "shot"})
    result, _ = _run(services, {"seconds": 1, "setting": "room", "shot": "orbit",
                                "objects": [{"what": "goldfish", "motion": "swim"}]},
                     "creami un animazione 3d di un pesce rosso che sta dentro un acquario a forma sferica su un "
                     "tavolo in una sala")
    assert result.ok, result.output
    assert "Note: added from your request: fishbowl, table" in result.output
    assert "1 goldfish (swim) in the fishbowl; 1 fishbowl on the table; 1 table" in result.output


@needs_ffmpeg
def test_what_an_object_name_asks_and_is_not_made_reaches_the_result(services, on, monkeypatch):
    monkeypatch.setattr("engine.formats.scene3d.plan.available_kits",
                        lambda folder=None: set(KITS) | {"setting", "lighting", "objects", "shot"})
    result, _ = _run(services, {"seconds": 1, "setting": "room", "objects": [
        {"what": "pesce rosso con tre code"}, {"what": "gatto con il naso blu"}]}, "un pesce rosso e un gatto")
    assert result.ok, result.output
    assert "Note: not made: 'con tre code' (the library's goldfish is drawn in its usual form)" in result.output
    assert "Note: part colours are not supported yet: 'naso blu'" in result.output


@needs_ffmpeg
def test_a_kit_not_installed_is_a_partial_result(services, on, monkeypatch):
    monkeypatch.setattr("engine.formats.scene3d.plan.available_kits", lambda folder=None: set(KITS) - {"actors"})
    result, _ = _run(services, {"seconds": 1, "people": [{"kind": "runner", "count": 4}]})
    assert result.ok and result.structured["partial"] == ["kits"]
    assert "left out: actors; the video was made without them" in result.output
    assert "synthetic (MakeHuman)" not in result.output


@needs_ffmpeg
def test_too_little_gpu_memory_means_cycles_with_a_note(services, on, monkeypatch):
    services.settings.scene3d.render = "auto"
    monkeypatch.setattr(runner, "gpu_usable", lambda: True)

    async def memory():
        return SimpleNamespace(available=True, free_mb=600)

    monkeypatch.setattr("engine.llm.residency.gpu_memory.query_gpu_memory", memory)
    result, _ = _run(services, {"seconds": 1})
    assert result.ok and on.calls == [{"engine": "cycles", "gpu": False, "frames": 24}]
    assert "only 600 MiB of GPU memory free" in result.output and "Cycles on the CPU" in result.output
    assert result.structured["resolution"] == "960x540" and "made at 960x540" in result.output


BOWL = {"seconds": 1, "setting": "room", "objects": [
    {"what": "goldfish", "where": "in", "of": "spherical glass bowl", "motion": "swim"},
    {"what": "spherical glass bowl", "where": "on", "of": "round wooden table"}, {"what": "round wooden table"}]}


def _gpu_with(monkeypatch, free_mb: int) -> None:
    monkeypatch.setattr(runner, "gpu_usable", lambda: True)
    monkeypatch.setattr("engine.formats.scene3d.plan.available_kits",
                        lambda folder=None: set(KITS) | {"setting", "lighting", "objects", "shot"})

    async def memory():
        return SimpleNamespace(available=True, free_mb=free_mb)

    monkeypatch.setattr("engine.llm.residency.gpu_memory.query_gpu_memory", memory)


@needs_ffmpeg
def test_glass_and_water_render_with_cycles_on_the_gpu(services, on, monkeypatch):
    services.settings.scene3d.render = "auto"
    _gpu_with(monkeypatch, 6000)
    result, _ = _run(services, BOWL, "a goldfish in a glass bowl on a round table in a living room")
    assert result.ok and on.calls == [{"engine": "cycles", "gpu": True, "frames": 24}]
    assert "glass and water: rendered with Cycles on the GPU" in result.output
    assert "room dressed as a living room" in result.output


@needs_ffmpeg
def test_too_little_memory_for_cycles_on_the_gpu_means_eevee(services, on, monkeypatch):
    services.settings.scene3d.render = "auto"
    _gpu_with(monkeypatch, 1800)                        # enough for EEVEE (1400 MiB), not for Cycles (2200 MiB)
    result, _ = _run(services, BOWL, "a goldfish in a glass bowl on a round table")
    assert result.ok and on.calls == [{"engine": "eevee", "gpu": True, "frames": 24}]
    assert "only 1800 MiB of GPU memory free" in result.output and "rendered with EEVEE on the GPU" in result.output
    assert "glass and water: rendered with Cycles" not in result.output
    assert result.structured["resolution"] == "1280x720"


@needs_ffmpeg
def test_a_black_frame_on_the_gpu_is_redone_with_cycles(services, monkeypatch):
    services.settings.scene3d.enabled = True
    monkeypatch.setattr("engine.formats.mesh3d.programs.find_blender", lambda configured="": "/usr/bin/blender")
    monkeypatch.setattr(runner, "gpu_usable", lambda: True)

    async def memory():
        return SimpleNamespace(available=True, free_mb=6000)

    monkeypatch.setattr("engine.llm.residency.gpu_memory.query_gpu_memory", memory)
    fake = FakeBlender(fail_first={"kind": "gpu_memory", "message": "frame 2 came out black"})
    monkeypatch.setattr(runner, "run_blender", fake)
    result, _ = _run(services, {"seconds": 1})
    assert result.ok and [call["engine"] for call in fake.calls] == ["eevee", "cycles"]
    assert fake.calls[0]["gpu"] and "came out black" in result.output


def test_a_failed_render_says_nothing_was_saved(services, monkeypatch):
    services.settings.scene3d.enabled = True
    services.settings.scene3d.render = "cycles"
    monkeypatch.setattr("engine.formats.mesh3d.programs.find_blender", lambda configured="": "/usr/bin/blender")
    fake = FakeBlender(fail_first={"message": "KeyError: sky"})
    monkeypatch.setattr(runner, "run_blender", fake)
    result, _ = _run(services, {"seconds": 1})
    assert not result.ok and "NOT rendered: KeyError: sky" in result.output and "No video was saved" in result.output


def test_the_permission_summary_counts_what_will_be_rendered():
    text = Create3DSceneTool().permission_summary({"seconds": 12, "gulls": 4,
                                                   "people": [{"count": 3}, {"count": 2}, "junk"]})
    assert "12 s, beach, 0 objects, 5 people" in text
    text = Create3DSceneTool().permission_summary({"setting": "room", "objects": [
        {"what": "goldfish", "count": 3}, {"what": "fishbowl"}, "table", {"what": "x", "count": "many"}]})
    assert "8 s, room, 6 objects, 0 people" in text


def _validator(schema: dict):
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


@needs_ffmpeg
def test_through_mcp_serve_only_when_named_strict_and_structured(services, on):
    from engine.integrations import mcp_server
    from tests.support.examples import mcp_example

    register_scene3d_tool(services)
    serve = dict(services.settings.integrations.get("mcp_serve") or {})
    services.settings.integrations["mcp_serve"] = {**serve, "allow_modifying": []}
    listed = lambda: [item["name"] for item in mcp_server.describe(mcp_server.exposed_tools(services))]  # noqa: E731
    assert TOOL_NAME not in listed()
    services.settings.integrations["mcp_serve"] = {**serve, "allow_modifying": [TOOL_NAME]}
    assert TOOL_NAME in listed()
    described = next(item for item in mcp_server.describe(mcp_server.exposed_tools(services))
                     if item["name"] == TOOL_NAME)
    assert described["annotations"] == {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False,
                                        "openWorldHint": False}
    services.permissions.set_policy(TOOL_NAME, "auto")              # the client's dialog is not part of this test
    server, written = mcp_example.session(services)
    call = lambda number, arguments: mcp_example.request(  # noqa: E731
        server, written, number, "tools/call", {"name": TOOL_NAME, "arguments": arguments})["result"]
    bad = call(2, {"shot": "drone", "seconds": "long"})
    assert bad["isError"] is True and on.calls == []
    good = call(3, {"seconds": 1, "time_of_day": "sunset", "gulls": 3})
    assert not good.get("isError"), good
    _validator(described["outputSchema"]).validate(good["structuredContent"])
    _validator(described["inputSchema"]).validate({"seconds": 1, "time_of_day": "sunset", "gulls": 3})
    assert good["structuredContent"]["frames"] == 24 and on.calls[-1]["engine"] == "cycles"


def test_the_schema_is_small_and_flat():
    from engine.tools.media.scene3d_schemas import INPUT_SCHEMA, to_spec

    assert len(INPUT_SCHEMA["properties"]) <= 10 and "required" not in INPUT_SCHEMA
    objects = INPUT_SCHEMA["properties"]["objects"]["items"]["properties"]
    assert set(objects) == {"what", "count", "where", "of", "motion"}         # colour, material, size: in the name
    spec = to_spec({"seconds": 4, "waves": 0.9, "people": [{"kind": "runner", "count": 3}], "gulls": 2, "glb": True,
                    "environment": {"sky": {"clouds": 0.2}}, "extra": 1})
    assert spec == {"seconds": 4, "environment": {"sky": {"clouds": 0.2}, "sea": {"waves": 0.9}},
                    "actors": {"groups": [{"kind": "runner", "count": 3}]}, "birds": {"count": 2},
                    "outputs": {"glb": True}, "extra": 1}
    spec = to_spec({"setting": "room", "light": "lamp", "move": "orbit", "objects": [{"what": "cat"}]})
    assert spec == {"environment": {"kind": "room", "light": "lamp"}, "camera": {"move": "orbit"},
                    "objects": [{"what": "cat"}]}
    assert scene3d.scene3d_settings(SimpleNamespace(services=SimpleNamespace(settings=None))).enabled is False


@needs_ffmpeg
def test_the_owners_horse_by_the_lake_is_twenty_seconds_of_landscape(services, on, monkeypatch):
    """Live 2026-12-17 (qwen3.5:4b): asked "forest" (refused then), got 8 s of a flat meadow and a horse running in
    place. Now: the request's 20 s, a forest that opens onto a lake among mountains, the horse's sequence."""
    services.settings.scene3d.render = "auto"
    _gpu_with(monkeypatch, 6000)
    monkeypatch.setattr("engine.formats.scene3d.plan.available_kits",
                        lambda folder=None: set(KITS) | {"setting", "landscape", "lighting", "objects", "shot"})
    result, _ = _run(services, {"seconds": 8, "setting": "forest", "light": "sunset", "objects": [
        {"count": 1, "motion": "run", "of": "horse", "what": "realistic horse running"},
        {"count": 5, "motion": "sway", "of": "trees", "what": "tall trees"}], "shot": "tracking", "move": "follow",
        "quality": "high"},
        "voglio che mi crei un video 3d di 20 secondi renderizzato dove si vede un cavallo che corre in un bosco tra "
        "gli alberi e arriva ad un lago bellissimo tra le montagne e li si ferma a pascolare")
    assert result.ok, result.output
    assert on.calls == [{"engine": "cycles", "gpu": True, "frames": 480}]           # 20 s, Cycles for the lake
    assert "length as your request says: 20 s (not 8)" in result.output
    assert "landscape as your request says: forest with lake, mountains" in result.output
    assert "run to the forest, then run to the lake, then graze" in result.output
    assert "Scene (as planned): forest with lake, mountains, sunset light; 1 horse (run, then graze)" in result.output
    assert "shorter" not in result.output
