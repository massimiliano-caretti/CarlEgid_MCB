"""
The "film" domain agent (engine/domains/arts/film/agent.py), everything mocked (no model, no network):

  - declaration valid and built in; offering on Italian / English triggers, file formats (attached and written),
    "@film"; near-miss sentences with common words never offer it; owner only;
  - ChatRunner multi-turn: an unrelated turn byte-identical to agent.domain_agents off, a film turn offers it with the
    same enum and turn note in every request, the next unrelated turn identical again; network users never;
  - a delegated run: its tools (agent tools and the moved video tools in, delegation out), the playbook with the
    golden rule, a timecode computed by its tool reaching the model;
  - dependencies: install hints for every OS, the per-OS DaVinci Resolve entries, tools answering "not installed: ask
    the user" (AAF, melt, RIFE, DCP-o-matic), PySceneDetect / MediaPipe missing -> the ffmpeg / centre fallback named;
  - main-loop tool keyword-only and owner-only;
  - the tools on small synthetic files made by ffmpeg (skipped when ffmpeg is missing): probe, cuts and cut
    statistics, loudness to -23 LUFS measured before / after, paperwork files, timeline export / inspect / render,
    rough cut, LUT and grade, stabilisation, delivery, titles, ducking; new files only, sources untouched.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.agents.chat.test_workflow_examples import MODEL, call

FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg / ffprobe not installed")

SCRIPT = """Title: La Cena

INT. CUCINA - NOTTE

ANNA entra. [[prop: coltello]]

ANNA
Sei ancora sveglio?

MARCO
Sì, vieni qui.
"""


def _agent():
    from engine.domains.framework import registry

    return registry.get("film")


def _only_film(services):
    """The other built-in domain agents stay out of the ChatRunner tests (their similarity is noise here)."""
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"film"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def _context(services, restricted=False, interactive=False):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation(model=MODEL)
    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          restricted=restricted, interactive=interactive)
    return context, events


def _candidates(restricted=False):
    from engine.domains.framework import registry

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    return [c for c in registry.candidates(settings, restricted=restricted) if c.name == "film"]


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    agent = _agent()
    assert "engine.domains.arts.film.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only and agent.online == ()
    names = {factory.name for factory in agent.agent_tools}
    assert names == {"film_timecode", "film_screenplay", "film_paperwork", "film_media", "film_timeline",
                     "film_process"}
    assert {"generate_video", "extend_video", "add_audio_to_video", "analyze_video", "subtitles", "speakers",
            "media_control", "generate_image"} <= set(agent.tools)
    assert all(factory().read_only for factory in agent.agent_tools if factory.name in agent.auto_tools)
    assert not {"film_paperwork", "film_timeline", "film_process"} & set(agent.auto_tools)


@pytest.mark.parametrize("message", [
    "scrivi la sceneggiatura di un cortometraggio", "fai lo spoglio della sceneggiatura",
    "prepara il piano di lavorazione e il foglio di convocazione", "monta un primo montaggio dai ciak",
    "fai il color grading di questa clip", "stabilizzare il video girato a mano", "monta un videoclip a tempo di musica",
    "write a screenplay for a short film", "make a shot list and a storyboard", "build the call sheet for day 2",
    "export the timeline for DaVinci Resolve", "do a rough cut of the interview", "what is the average shot length?",
    "convert this timecode to frames", "loudness to EBU R128 for the broadcaster",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["film"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "edit this python script to read the file", "write a script that renames my photos",
    "the screen of my phone is cracked", "il direttore del personale ha chiamato", "convert this mp4 to mp3",
    "configure the proxy server", "plot a chart of the sales by month", "regola il contrasto dello schermo",
    "a shot of espresso please", "taglia il file in due parti", "what time is it in Tokyo?",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    vectors = {}

    async def embed(model, texts):                       # orthogonal vectors: no similarity offer
        return [vectors.setdefault(t, [1.0 if i == len(vectors) % 8 else 0.0 for i in range(8)]) for t in texts]

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=embed))
    assert asyncio.run(decide(services, _candidates(), message, files=[])).names == [], message


def test_file_formats_and_mention():
    from engine.domains.framework.on_demand import decide

    for message, files in (("read it", ["La_Cena.fountain"]), ("open the draft.fdx please", []),
                           ("import cut_v3.edl", []), ("check project.fcpxml", []), ("look at edit.otio", []),
                           ("render montage.kdenlive", []), ("apply Kodak.cube to the clip", []),
                           ("what is in A001.mxf", ["A001.mxf"])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["film"] and decision.offered[0].reason == "file", message
    decision = asyncio.run(decide(fake_services(), _candidates(), "@film help me", files=[]))
    assert decision.offered[0].reason == "mention"
    assert _candidates(restricted=True) == []                                        # owner only


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_film_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_film(services)
    services.tool_selector.select = _with_delegation(services)
    unrelated = "tell me about the history of rome please"
    services.settings.agent.domain_agents = False
    off_chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, off_chat, unrelated)
    off = first_request(seen, 0)

    services.settings.agent.domain_agents = True
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    plain = first_request(seen, start)
    ids = (off_chat["id"], chat["id"])
    assert plain["schemas"] == off["schemas"] and _whole(plain, *ids) == _whole(off, *ids)
    assert "film" not in _enum(plain)

    for message in ("fai lo spoglio della sceneggiatura", "export the edit as FCPXML for Resolve", "@film a cut"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("film" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        first = json.dumps(requests[0]["messages"], ensure_ascii=False)
        later = json.dumps(requests[-1]["messages"], ensure_ascii=False)
        assert "- film: domain agent (Film & Video): film and video director and editor" in first
        assert "- film: domain agent (Film & Video)" in later

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_film(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "fai lo spoglio della sceneggiatura", user_id="lan-user", restricted=True,
          computer_access=False)
    request = first_request(seen, 0)
    assert "- film: domain agent" not in json.dumps(request["messages"]) and '"film"' not in request["schemas"]
    context, _events = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("film", "x", context))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("film_timecode", "auto")
    context, _events = _context(services)
    start = len(seen)
    fake.scripts = [call("film_timecode", action="convert", fps="29.97", values=["1800f"], drop_frame=True),
                    {"message": {"content": "00:01:00;02."}, "done": True}]
    report, _ = asyncio.run(run_specialist("film", "1800 frame a 29.97 drop-frame in timecode", context))
    assert report == "00:01:00;02."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"film_timecode", "film_screenplay", "film_paperwork", "film_media", "film_timeline", "film_process",
            "subtitles", "read_file"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools", "arena", "team_task"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Film & Video" agent' in system and "## Method (Film & Video)" in system
    assert "Golden rule" in system and "RELEASE FORMS" in system and "## Tools on this computer" in system
    assert '\\"timecode\\": \\"00:01:00;02\\"' in json.dumps(second["messages"], ensure_ascii=False)


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_every_dependency_has_an_install_hint_per_os():
    from engine.domains.framework import dependencies

    by_key = {dep.key: dep for dep in _agent().dependencies}
    for dep in by_key.values():
        assert dep.licence
        for os_name in dep.oses or ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            assert "is not installed: ask the user" in text and "Do not install it yourself" in text
            assert dependencies.install_command(dep, os_name) or dep.url
    for os_name in ("linux", "windows", "macos"):
        resolve = [d for d in by_key.values() if d.key.startswith("resolve_") and dependencies.applies(d, os_name)]
        assert len(resolve) == 1 and resolve[0].key == f"resolve_{os_name}"
    assert "winget install KDE.Kdenlive" in dependencies.missing_message(by_key["kdenlive"], "windows")
    assert "brew install mlt" in dependencies.missing_message(by_key["melt"], "macos")
    assert {"scenedetect", "opentimelineio", "pyaaf2", "melt", "mediapipe", "noisereduce", "blender", "dcpomatic",
            "rife", "synfig", "opentoonz", "shotcut"} <= set(by_key)


def _missing(monkeypatch, *keys):
    """The dependencies named are reported missing; the others keep their real status."""
    from engine.domains.framework import dependencies

    dependencies.clear_cache()
    real_check = dependencies.check

    def check(deps, settings=None, os_name=None):
        return [dataclasses.replace(s, installed=False, found="") if s.dependency.key in keys else s
                for s in real_check(deps, settings, os_name)]

    monkeypatch.setattr(dependencies, "check", check)


def test_missing_programs_answer_with_the_install_command(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.arts.film.tools import FilmProcessTool, FilmTimelineTool

    _missing(monkeypatch, "melt", "rife", "dcpomatic", "opentimelineio", "otio_aaf")
    context, _events = _context(services)
    clip = tmp_path / "a.mov"
    clip.write_bytes(b"x")
    try:
        result = _run(FilmTimelineTool(), {"action": "export", "fps": "25", "width": 640, "height": 360,
                                           "clips": [{"source": str(clip), "in": 0, "out": "2s"}],
                                           "formats": ["edl", "aaf"]}, context)
        assert result.ok, result.output
        data = json.loads(result.output)
        assert "AAF not written" in data["notes"][0] and "OpenTimelineIO is not installed: ask the user" in \
            data["notes"][0]
        assert [Path(f).suffix for f in data["files"]] == [".edl"]
        melt = _run(FilmTimelineTool(), {"action": "render", "engine": "melt", "fps": "25", "width": 640,
                                         "height": 360, "clips": [{"source": str(clip), "in": 0, "out": "2s"}]},
                    context)
        assert not melt.ok and "MLT (melt) is not installed: ask the user" in melt.output
        dcp = _run(FilmProcessTool(), {"action": "dcp", "path": str(clip)}, context)
        assert not dcp.ok and "DCP-o-matic is not installed" in dcp.output
    finally:
        dependencies.clear_cache()
    assert clip.read_bytes() == b"x"


# --------------------------------------------------------------------------- #
# Main-loop tool
# --------------------------------------------------------------------------- #

def test_main_loop_tool_keyword_only_and_owner_only(services):
    from engine.domains.framework import registry
    from engine.tools.framework.access_guard import check_restricted_call

    registry.install(services)
    tool = services.tools.get("film_timecode")
    assert tool is not None and tool.keyword_only and tool.owner_only
    assert services.tools.get("film_process") is None                          # agent-only tools stay out
    selector = services.tool_selector
    for text in ("quanti frame sono 00:01:30:12 a 25 fps?", "convert this timecode to seconds",
                 "is 01:00:00;00 a drop-frame timecode?", "SMPTE offset between the cameras"):
        assert "film_timecode" in selector._optional_keyword_tools(text.lower()), text
    for text in ("what time is it?", "meeting at 10:30", "set a timer for 5 minutes", "the frame of the bike"):
        assert "film_timecode" not in selector._optional_keyword_tools(text.lower()), text
    assert services.permissions.policy_for("film_timecode") == "auto"
    context, _events = _context(services, restricted=True)
    refusal = asyncio.run(check_restricted_call(tool, {"action": "convert"}, context))
    assert refusal and "reserved to the owner" in refusal


# --------------------------------------------------------------------------- #
# Screenplay and paperwork tools (no programs needed)
# --------------------------------------------------------------------------- #

def test_screenplay_and_paperwork_tools(services, tmp_path):
    from engine.domains.arts.film.tools import FilmPaperworkTool, FilmScreenplayTool

    context, _events = _context(services)
    source = tmp_path / "cena.fountain"
    source.write_text(SCRIPT, encoding="utf-8")
    outline = json.loads(_run(FilmScreenplayTool(), {"action": "outline", "path": str(source)}, context).output)
    assert outline["scenes"][0]["characters"] == ["ANNA", "MARCO"] and outline["title"] == "La Cena"
    scene = _run(FilmScreenplayTool(), {"action": "scene", "path": str(source), "scene": "1"}, context)
    assert scene.output.startswith("INT. CUCINA - NOTTE") and "Sei ancora sveglio?" in scene.output
    first = _run(FilmPaperworkTool(), {"action": "convert_script", "path": str(source)}, context)
    second = _run(FilmPaperworkTool(), {"action": "convert_script", "path": str(source)}, context)
    assert first.ok and second.ok
    outputs = context.workspace / "outputs"
    assert sorted(f.name for f in outputs.glob("*.fdx")) == ["cena.fdx", "cena_2.fdx"]
    back = _run(FilmPaperworkTool(), {"action": "convert_script", "path": str(outputs / "cena.fdx")}, context)
    assert "Sei ancora sveglio?" in (outputs / "cena.fountain").read_text(encoding="utf-8") and back.ok
    sheet = json.loads(_run(FilmPaperworkTool(), {"action": "call_sheet", "path": str(source),
                                                  "info": {"crew_call": "07:00"}}, context).output)
    assert sheet["fields_to_be_decided"] > 0 and any(f.endswith(".pdf") for f in sheet["files"])
    board = _run(FilmPaperworkTool(), {"action": "storyboard", "frames": [{"caption": "Anna enters", "shot": "1A"}]},
                 context)
    assert board.ok and (outputs / "storyboard.pdf").read_bytes()[:5] == b"%PDF-"
    budget = json.loads(_run(FilmPaperworkTool(), {"action": "budget", "lines": [
        {"category": "crew", "item": "sound", "quantity": 1, "units": 3, "rate": 250}]}, context).output)
    assert budget["total"] == 825.0
    assert source.read_text(encoding="utf-8") == SCRIPT


# --------------------------------------------------------------------------- #
# The tools on small synthetic media (ffmpeg)
# --------------------------------------------------------------------------- #

def _make_clip(path: Path, seconds: float = 4.0, colour_change: bool = True, tone: float = 440.0) -> Path:
    video = (f"testsrc2=size=320x180:rate=25:duration={seconds / 2:g}[a];"
             f"color=c=blue:size=320x180:rate=25:duration={seconds / 2:g}[b];[a][b]concat=n=2:v=1:a=0[v]") \
        if colour_change else f"testsrc2=size=320x180:rate=25:duration={seconds:g}[v]"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-filter_complex", video, "-f", "lavfi", "-i",
                    f"sine=frequency={tone:g}:duration={seconds:g}:sample_rate=48000", "-map", "[v]", "-map", "0:a",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)],
                   check=True, capture_output=True, timeout=120)
    return path


@pytest.fixture
def no_sandbox(monkeypatch):
    from engine.tools.media import audio as audio_tools

    monkeypatch.setattr(audio_tools, "ffmpeg_prefix", lambda *args, **kwargs: None)


@needs_ffmpeg
def test_media_tool_measures(services, tmp_path, monkeypatch, no_sandbox):
    from engine.domains.arts.film.tools import FilmMediaTool

    _missing(monkeypatch, "scenedetect")
    context, _events = _context(services)
    clip = _make_clip(tmp_path / "clip.mp4")
    info = json.loads(_run(FilmMediaTool(), {"action": "probe", "path": str(clip)}, context).output)
    assert info["width"] == 320 and info["fps"] == 25.0 and info["has_audio"] and abs(info["duration_s"] - 4) < 0.1
    cuts = json.loads(_run(FilmMediaTool(), {"action": "cuts", "path": str(clip)}, context).output)
    assert "ffmpeg scdet" in cuts["by"] and "PySceneDetect not installed" in cuts["by"]
    assert any(abs(c["time_s"] - 2.0) < 0.1 for c in cuts["cuts"])
    stats = json.loads(_run(FilmMediaTool(), {"action": "cut_stats", "path": str(clip)}, context).output)
    assert stats["shots"] >= 2 and stats["cuts_by"].startswith("ffmpeg scdet")
    loud = json.loads(_run(FilmMediaTool(), {"action": "loudness", "path": str(clip), "target_lufs": -23},
                           context).output)
    assert loud["integrated_lufs"] is not None and loud["gain_needed_db"] == round(-23 - loud["integrated_lufs"], 2)
    colour = json.loads(_run(FilmMediaTool(), {"action": "frame_stats", "path": str(clip), "time_s": 3.0},
                             context).output)
    assert "blue" in colour["cast"]
    assert not list((context.workspace / "outputs").glob("*")) if (context.workspace / "outputs").exists() else True


@needs_ffmpeg
def test_timeline_export_render_and_rough_cut(services, tmp_path, monkeypatch, no_sandbox):
    from engine.domains.arts.film.tools import FilmTimelineTool

    context, _events = _context(services)
    a = _make_clip(tmp_path / "take1.mp4", 3.0, False)
    b = _make_clip(tmp_path / "take2.mp4", 3.0, False, 660)
    result = _run(FilmTimelineTool(), {"action": "export", "name": "cut",
                                       "clips": [{"source": str(a), "in": 0, "out": "1s"},
                                                 {"source": str(b), "in": "00:00:01:00", "out": "00:00:02:12"}],
                                       "formats": ["edl", "fcpxml", "otio", "mlt", "xmeml"], "render": True}, context)
    assert result.ok, result.output
    data = json.loads(result.output)
    assert data["timeline"]["fps"] == 25.0 and data["timeline"]["duration"] == "00:00:02:12"
    assert sorted(Path(f).suffix for f in data["files"]) == [".edl", ".fcpxml", ".mlt", ".mp4", ".otio", ".xml"]
    rendered = next(Path(f) for f in data["files"] if f.endswith(".mp4"))
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                            str(rendered)], capture_output=True, text=True, check=True)
    assert abs(float(probe.stdout.strip()) - 2.48) < 0.1
    inspected = json.loads(_run(FilmTimelineTool(), {"action": "inspect", "path": data["files"][0], "fps": "25"},
                                context).output)
    assert inspected["clips"][1]["in"] == 25 and inspected["overlaps"] == []

    script = tmp_path / "cena.fountain"
    script.write_text(SCRIPT, encoding="utf-8")
    t1 = tmp_path / "take1.srt"
    t1.write_text("1\n00:00:00,500 --> 00:00:01,200\nANNA: Sei ancora sveglio?\n\n"
                  "2\n00:00:01,500 --> 00:00:02,500\nMARCO: Si vieni qui\n", encoding="utf-8")
    t2 = tmp_path / "take2.srt"
    t2.write_text("1\n00:00:00,400 --> 00:00:01,100\nANNA: Sei ancora sveglio?\n", encoding="utf-8")
    cut = _run(FilmTimelineTool(), {"action": "rough_cut", "script": str(script), "formats": ["otio"],
                                    "takes": [{"media": str(a), "transcript": str(t1), "label": "1-1"},
                                              {"media": str(b), "transcript": str(t2), "label": "1-2",
                                               "circled": True}]}, context)
    assert cut.ok, cut.output
    report = json.loads(cut.output)
    assert report["matched"] == 2 and [c["take"] for c in report["choices"]] == ["1-2", "1-1"]
    assert report["missing"] == [] and report["files"][0].endswith(".otio")


@needs_ffmpeg
def test_process_tool_post_production(services, tmp_path, monkeypatch, no_sandbox):
    from engine.domains.arts.film.tools import FilmProcessTool

    _missing(monkeypatch, "mediapipe")
    context, _events = _context(services)
    clip = _make_clip(tmp_path / "shot.mp4", 2.0)
    before = clip.read_bytes()
    tool = FilmProcessTool()
    grade = json.loads(_run(tool, {"action": "grade_lut", "path": str(clip), "warmth": 0.5}, context).output)
    assert [Path(f).suffix for f in grade["files"]] == [".cube", ".mp4"] and grade["mid_grey_out"][0] > 0.5
    converted = json.loads(_run(tool, {"action": "convert_lut", "lut": grade["files"][0]}, context).output)
    assert converted["files"][0].endswith(".3dl") and converted["size"] == 33
    loud = _run(tool, {"action": "loudness", "path": str(clip), "target_lufs": -23}, context)
    assert loud.ok, loud.output
    measured = json.loads(loud.output)
    assert abs(measured["after"]["integrated_lufs"] + 23) < 1.0
    vertical = json.loads(_run(tool, {"action": "deliver", "path": str(clip), "preset": "vertical_9x16",
                                      "reframe": "face"}, context).output)
    assert "centre crop (MediaPipe is not installed" in vertical["reframe"]
    out = Path(vertical["files"][0])
    dims = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                           "-of", "csv=p=0", str(out)], capture_output=True, text=True, check=True).stdout.strip()
    assert dims == "1080,1920" and abs(vertical["loudness_after"]["integrated_lufs"] + 14) < 1.0
    titles = _run(tool, {"action": "titles", "path": str(clip), "text": "La Cena\nregia di Max", "start_s": 0,
                         "end_s": 1.5}, context)
    assert titles.ok, titles.output
    music = _make_clip(tmp_path / "music.mp4", 2.0, False, 220)
    ducked = _run(tool, {"action": "duck_music", "path": str(clip), "music": str(music)}, context)
    assert ducked.ok, ducked.output
    stabilised = _run(tool, {"action": "stabilise", "path": str(clip)}, context)
    assert stabilised.ok, stabilised.output
    proxy = json.loads(_run(tool, {"action": "proxy", "path": str(clip)}, context).output)
    assert proxy["files"][0].endswith("shot_proxy.mp4")
    assert clip.read_bytes() == before                                         # the source is never touched
    names = [f.name for f in (context.workspace / "outputs").iterdir()]
    assert len(names) == len(set(names))
    scratch = [p for p in (context.workspace / ".scratch").glob("film_*")] \
        if (context.workspace / ".scratch").exists() else []
    assert scratch == []                                                          # temporary folders removed
