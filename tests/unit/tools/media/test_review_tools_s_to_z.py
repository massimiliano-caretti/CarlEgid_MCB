"""
Review of engine/tools/[s-z]*.py: one test per defect fixed (each fails on the code before the fix).

  - sandbox: an interrupted run still settles its deletion snapshot; call_sandbox uses the caller's impact
  - run_tests / shell: interrupted runs settle the snapshot; a huge log is read from its tail only
  - search_code / ffmpeg: a stopped turn kills ripgrep / ffmpeg (own session) instead of leaving them running
  - files never replaced nor half-written: ensure_mp4, download_file, look_at_image_url, speak_with_voice,
    add_soundtrack, writing_convert; unique_output never takes a path in its suffix
  - pseudonym maps (real names) are owner-only from their creation
  - arguments given as a string instead of an array are one value, not its letters
  - bad values answered as errors: schedule not an object, reversed mutation line ranges, a zero frame rate,
    "N/A" durations from ffprobe, a signed file without a content name, analyze_video frames always removed
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from tests.unit.agents.chat.test_workflow_examples import MODEL


async def _quiet(*args, **kwargs):
    return None


def _context(services, **extra):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    conversation = services.conversations.create_conversation(model=MODEL)
    return ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit, **extra)


# --------------------------------------------------------------------------- #
# Sandbox and interrupted runs
# --------------------------------------------------------------------------- #

class _Net:
    def __init__(self):
        self.settled = 0
        self.git_command = False

    async def settle(self):
        self.settled += 1
        return ""


def test_interrupted_sandboxed_run_settles_the_deletion_snapshot(monkeypatch, tmp_path):
    from engine.security.guards import deletion_runtime
    from engine.sandbox.core import process as code_tools                  # where the sandbox starts its programs
    from engine.sandbox import core as sandbox

    net = _Net()
    monkeypatch.setattr(deletion_runtime, "internal_refusal", lambda *args: "")
    monkeypatch.setattr(deletion_runtime, "open_internal", lambda *args: net)
    monkeypatch.setattr(deletion_runtime, "runs_git", lambda command: False)

    async def stopped(*args, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(code_tools, "run_process", stopped)
    plan = sandbox.SandboxPlan(sandbox.PROFILE_OFF, sandbox.PURPOSE_TESTS, False, False, False, None,
                               net_context=SimpleNamespace())
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(sandbox.run_sandboxed(plan, ["true"], tmp_path, 5))
    assert net.settled == 1


def test_call_sandbox_uses_the_callers_impact_when_the_approval_has_none(monkeypatch, tmp_path):
    from engine.security.permissions import impact as impact_module
    from engine.sandbox import core as sandbox

    def never(*args, **kwargs):
        raise AssertionError("the caller's impact must be used, not recomputed")

    monkeypatch.setattr(impact_module.calls, "impact_for_call", never)
    monkeypatch.setattr(impact_module.model, "zone_for", lambda context: SimpleNamespace(writable_roots=[]))
    readable = tmp_path / "data.txt"
    readable.write_text("x", encoding="utf-8")
    given = SimpleNamespace(outside=lambda zone: {"writes": [], "deletes": [], "reads": [readable]}, writes=[],
                            deletes=[], reads=[], network=True, network_reason="docs", hosts=[],
                            needs_host=lambda: False)
    permissions = SimpleNamespace(take_approval=lambda *args: SimpleNamespace(impact=None))
    context = SimpleNamespace(services=SimpleNamespace(permissions=permissions), conversation_id="c")
    opened = sandbox.call_sandbox(context, "run_shell", {"command": "cat data.txt"}, impact=given)
    assert opened.readable == [readable] and opened.network is True and opened.network_reason == "docs"


def test_interrupted_test_run_settles_the_deletion_snapshot(monkeypatch, tmp_path):
    from engine.security.guards import deletion_runtime
    from engine.tools.code import tests as test_tools

    net = _Net()
    plan = SimpleNamespace(framework="pytest", command=["pytest"], env={}, adapter=None, junit_file=None)
    monkeypatch.setattr("engine.coding.strategies.test_runner.plan_tests", lambda *args: plan)
    monkeypatch.setattr(test_tools, "plan_for", lambda *args, **kwargs: SimpleNamespace())

    async def open_net(*args, **kwargs):
        return net, None

    async def stopped(*args, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(deletion_runtime, "open_net", open_net)
    monkeypatch.setattr(test_tools, "run_sandboxed", stopped)
    workspace = tmp_path / "ws"
    context = SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(
        python_executable="python"))), workspace=workspace, project_root=None, status=_quiet)
    monkeypatch.setattr("engine.coding.workspace.paths.resolve_code_path", lambda raw, ctx: tmp_path)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(test_tools.RunTestsTool().run({}, context))
    assert net.settled == 1


def test_explicit_log_tail_reads_only_the_window(tmp_path):
    from engine.tools.code.shell_session import _tail_bytes

    log = tmp_path / "server.log"
    log.write_bytes(b"old line\n" * 100_000 + b"last line\n")
    tail = _tail_bytes(log, 64)
    assert len(tail) == 64 and tail.endswith(b"last line\n")
    assert _tail_bytes(tmp_path / "missing.log", 64) == b""


# --------------------------------------------------------------------------- #
# Stopped turns kill their helper processes
# --------------------------------------------------------------------------- #

class _HangingProcess:
    def __init__(self):
        self.returncode = None
        self.killed = False
        self._done = asyncio.Event()

    async def communicate(self, data=None):
        await self._done.wait()
        return b"", b""

    def kill(self):
        self.killed = True
        self.returncode = -9
        self._done.set()

    async def wait(self):
        await self._done.wait()
        return self.returncode


def _cancel_soon(coroutine_factory, monkeypatch):
    process = _HangingProcess()

    async def spawn(*args, **kwargs):
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    from engine.core.platform import spawn as spawn_child
    monkeypatch.setattr(spawn_child, "start", spawn)                    # ripgrep starts off the loop (PERF1)

    async def scenario():
        task = asyncio.ensure_future(coroutine_factory())
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    return process


def test_stopped_search_kills_ripgrep(monkeypatch, tmp_path):
    from engine.tools.files import search as search_tools

    monkeypatch.setattr(search_tools, "ripgrep_executable", lambda: "rg")
    process = _cancel_soon(lambda: search_tools.run_search("x", tmp_path, None, False, "content"), monkeypatch)
    assert process.killed


def test_stopped_ffmpeg_is_killed(monkeypatch):
    from engine.tools.media import video_editing

    process = _cancel_soon(lambda: video_editing.run_command(["ffmpeg", "-i", "x"]), monkeypatch)
    assert process.killed


# --------------------------------------------------------------------------- #
# Video files: never replaced, never half-written
# --------------------------------------------------------------------------- #

def test_ensure_mp4_never_replaces_or_deletes_an_existing_mp4(monkeypatch, tmp_path):
    from engine.tools.media import video_editing

    webp = tmp_path / "clip.webp"
    webp.write_bytes(b"RIFF")
    existing = tmp_path / "clip.mp4"
    existing.write_bytes(b"the user's video")
    targets = []

    async def failing(args, *rest, **kwargs):
        targets.append(args[-1])
        Path(args[-1]).write_bytes(b"half")
        return 1, "", "cannot decode"

    async def no_frames(path, target, fps=24.0):
        raise video_editing.VideoEditingError("no frames")

    monkeypatch.setattr(video_editing, "run_command", failing)
    monkeypatch.setattr(video_editing, "webp_frames_to_mp4", no_frames)
    assert asyncio.run(video_editing.ensure_mp4(webp)) == webp
    assert existing.read_bytes() == b"the user's video"
    assert targets == [str(tmp_path / "clip_2.mp4")] and not (tmp_path / "clip_2.mp4").exists()


def test_probe_media_reads_not_available_fields_as_zero(monkeypatch, tmp_path):
    from engine.tools.media import video_editing

    answer = {"streams": [{"codec_type": "video", "width": "N/A", "height": 480, "avg_frame_rate": "24/1",
                           "duration": "N/A", "nb_frames": "N/A"}], "format": {"duration": "12.5"}}

    async def ffprobe(*args, **kwargs):
        return 0, json.dumps(answer), ""

    monkeypatch.setattr(video_editing, "run_command", ffprobe)
    info = asyncio.run(video_editing.probe_media(tmp_path / "v.mp4"))
    assert (info.width, info.height, info.duration) == (0, 480, 12.5)


def test_failed_soundtrack_leaves_no_half_video(monkeypatch, tmp_path):
    from engine.tools.media import video as video_tools
    from engine.tools.media.video_editing import MediaInfo, VideoEditingError

    async def probe(path):
        return MediaInfo(640, 480, 24.0, 10.0, False)

    async def spoken(path):
        return 3.0

    async def mux(video, output, **kwargs):
        output.write_bytes(b"half")
        raise VideoEditingError("ffmpeg failed")

    monkeypatch.setattr(video_tools, "probe_media", probe)
    monkeypatch.setattr(video_tools, "audio_duration", spoken)
    monkeypatch.setattr(video_tools, "mux_soundtrack", mux)
    workspace = tmp_path / "ws"                         # no scripts / outputs folders yet
    services = SimpleNamespace(settings=SimpleNamespace(comfyui=SimpleNamespace(music_model=None)),
                               tts=SimpleNamespace(synthesize=lambda text, voice: b"RIFFwav"))
    context = SimpleNamespace(workspace=workspace, services=services, status=_quiet)
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video")
    with pytest.raises(VideoEditingError):
        asyncio.run(video_tools.add_soundtrack(context, video, "narration", "Hello"))
    assert list((workspace / "outputs").iterdir()) == []
    assert list((workspace / "scripts").iterdir()) == []      # the narration scratch file is gone too


def test_analyze_video_removes_its_frames_when_the_vision_model_fails(monkeypatch, tmp_path):
    from engine.tools.media import understanding as understanding_tools

    async def run_process(args, cwd, timeout):
        if "format=duration" in args:
            return 0, "30.0\n"
        if "-select_streams" in args:
            return 1, ""
        Path(args[-1]).write_bytes(b"jpg")
        return 0, ""

    async def describe(path, prompt):
        raise RuntimeError("vision model unavailable")

    monkeypatch.setattr(understanding_tools, "run_process", run_process)
    monkeypatch.setattr(understanding_tools.os_support, "find_program", lambda name: name)
    monkeypatch.setattr(understanding_tools.os_support, "program", lambda name: name)
    monkeypatch.setattr(understanding_tools, "resolve_code_path", lambda raw, context: Path(raw))
    video = tmp_path / "v.mp4"
    video.write_bytes(b"video")
    workspace = tmp_path / "ws"
    context = SimpleNamespace(workspace=workspace, status=_quiet,
                              services=SimpleNamespace(vision=SimpleNamespace(describe_path=describe)))
    with pytest.raises(RuntimeError):
        asyncio.run(understanding_tools.AnalyzeVideoTool().run({"path": str(video)}, context))
    assert list((workspace / "scripts").iterdir()) == []


def test_analyze_video_refuses_a_non_finite_duration(monkeypatch, tmp_path):
    from engine.tools.media import understanding as understanding_tools

    async def run_process(args, cwd, timeout):
        return 0, "nan\n"

    monkeypatch.setattr(understanding_tools, "run_process", run_process)
    monkeypatch.setattr(understanding_tools.os_support, "find_program", lambda name: name)
    monkeypatch.setattr(understanding_tools.os_support, "program", lambda name: name)
    monkeypatch.setattr(understanding_tools, "resolve_code_path", lambda raw, context: Path(raw))
    video = tmp_path / "v.mp4"
    video.write_bytes(b"video")
    context = SimpleNamespace(workspace=tmp_path / "ws", status=_quiet)
    result = asyncio.run(understanding_tools.AnalyzeVideoTool().run({"path": str(video)}, context))
    assert not result.ok and "duration" in result.output


# --------------------------------------------------------------------------- #
# Voice, downloads, conversions: new names, no debris
# --------------------------------------------------------------------------- #

def test_speak_with_voice_twice_in_the_same_second_keeps_both_audios(monkeypatch, tmp_path):
    from engine.tools.media import voices as voice_tools

    data = tmp_path / "data"
    folder = data / "voices"
    folder.mkdir(parents=True)
    (folder / "me.wav").write_bytes(b"RIFF")
    (folder / "me.json").write_text(json.dumps({"consent_declared_at": "2026-01-01"}), encoding="utf-8")

    class Fixed:
        @staticmethod
        def now():
            from datetime import datetime
            return datetime(2026, 10, 11, 12, 0, 0)

    async def gpu():
        return SimpleNamespace(available=False, free_mb=0)

    async def helper(args, cwd, timeout):
        assert Path(args[2]).is_file()                  # the text file exists while the helper runs
        Path(args[4]).write_bytes(b"RIFF" + Path(args[2]).read_bytes())
        return 0, ""

    monkeypatch.setattr(voice_tools, "datetime", Fixed)
    monkeypatch.setattr(voice_tools, "query_gpu_memory", gpu)
    monkeypatch.setattr(voice_tools, "run_process", helper)
    monkeypatch.setattr(voice_tools, "voice_python", lambda settings: Path(os.sys.executable))
    monkeypatch.setattr(voice_tools.os_support, "find_program", lambda name: None)
    workspace = tmp_path / "ws"                         # no scripts / outputs folders yet
    context = SimpleNamespace(workspace=workspace, user_id="", language="it", status=_quiet,
                              services=SimpleNamespace(settings=SimpleNamespace(paths=SimpleNamespace(data_dir=data))))
    tool = voice_tools.SpeakWithVoiceTool()
    first = asyncio.run(tool.run({"text": "uno", "voice": "me", "format": "wav"}, context))
    second = asyncio.run(tool.run({"text": "due", "voice": "me", "format": "wav"}, context))
    assert first.ok and second.ok and first.files[0] != second.files[0]
    assert first.files[0].read_bytes() == b"RIFFuno" and second.files[0].read_bytes() == b"RIFFdue"
    assert list((workspace / "scripts").iterdir()) == []


def _mock_http(monkeypatch, handler):
    from engine.tools.web import web as web_tools

    real = httpx.AsyncClient

    def client(*args, **kwargs):
        kwargs.pop("event_hooks", None)
        return real(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(web_tools.httpx, "AsyncClient", client)


def _web_context(tmp_path):
    return SimpleNamespace(workspace=tmp_path / "ws", restricted=False, status=_quiet)


def test_download_never_replaces_an_earlier_file(monkeypatch, tmp_path):
    from engine.tools.web.web import DownloadFileTool

    _mock_http(monkeypatch, lambda request: httpx.Response(200, content=b"new data"))
    context = _web_context(tmp_path)
    downloads = context.workspace / "downloads"
    downloads.mkdir(parents=True)
    (downloads / "report.pdf").write_bytes(b"earlier")
    result = asyncio.run(DownloadFileTool().run({"url": "https://example.org/report.pdf"}, context))
    assert result.ok and result.files == [downloads / "report_2.pdf"]
    assert (downloads / "report.pdf").read_bytes() == b"earlier"
    assert (downloads / "report_2.pdf").read_bytes() == b"new data"


def test_interrupted_download_leaves_no_half_file(monkeypatch, tmp_path):
    from engine.tools.web.web import DownloadFileTool

    class Broken(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"first part"
            raise httpx.ReadError("connection reset")

    _mock_http(monkeypatch, lambda request: httpx.Response(200, stream=Broken()))
    context = _web_context(tmp_path)               # the downloads folder does not exist yet
    with pytest.raises(httpx.ReadError):
        asyncio.run(DownloadFileTool().run({"url": "https://example.org/big.zip"}, context))
    assert list((context.workspace / "downloads").iterdir()) == []


def test_web_image_gets_a_plain_extension_and_a_new_name(monkeypatch, tmp_path):
    from engine.tools.web import web as web_tools

    _mock_http(monkeypatch, lambda request: httpx.Response(200, content=b"<svg/>",
                                                           headers={"content-type": "image/svg+xml"}))

    async def describe(path, question):
        return "a drawing"

    context = _web_context(tmp_path)
    context.services = SimpleNamespace(vision=SimpleNamespace(describe_path=describe))
    first = asyncio.run(web_tools.LookAtImageUrlTool().run({"url": "https://example.org/a.svg"}, context))
    second = asyncio.run(web_tools.LookAtImageUrlTool().run({"url": "https://example.org/a.svg"}, context))
    assert first.files[0].suffix == ".svg" and first.files[0] != second.files[0]


def test_unique_output_never_takes_a_path_in_the_suffix(tmp_path):
    from engine.tools.media.subtitles import unique_output

    target = unique_output(tmp_path / "outputs", "book", ".../../escape")
    assert target.parent == tmp_path / "outputs" and "/" not in target.name


def test_writing_convert_refuses_a_target_that_is_not_an_extension(services, tmp_path):
    from engine.domains.arts.writing.tools import WritingConvertTool

    source = tmp_path / "book.md"
    source.write_text("# Book\n", encoding="utf-8")
    context = _context(services)
    for bad in ("../../x", "", "docx/../.."):
        result = asyncio.run(WritingConvertTool().run({"path": str(source), "to": bad}, context))
        assert not result.ok and "extension" in result.output
    result = asyncio.run(WritingConvertTool().run({"path": str(source), "to": "docx", "via": "word"}, context))
    assert not result.ok and "via must be" in result.output


def test_proofread_checks_given_as_a_string(services, monkeypatch):
    from engine.domains.arts.writing.tools import WritingProofreadTool

    context = _context(services)
    long_sentence = "Una frase " + " ".join(f"parola{n}" for n in range(60)) + "."
    result = asyncio.run(WritingProofreadTool().run({"text": long_sentence, "checks": "style"}, context))
    assert result.ok
    report = json.loads(result.output)
    assert report["counts"].get("style")                  # the style rules ran ("style" is one check, not 5 letters)
    assert not any("grammar" in note or "spelling" in note for note in report["notes"])


# --------------------------------------------------------------------------- #
# Private files with real names
# --------------------------------------------------------------------------- #

def test_write_private_text_is_owner_only_from_creation(monkeypatch, tmp_path):
    from engine.core.platform import os_support

    monkeypatch.setattr(os_support, "protect_secret_file", lambda path: None)    # no chmod afterwards
    target = tmp_path / "map.json"
    os_support.write_private_text(target, '{"Anna": "Person A"}')
    assert json.loads(target.read_text(encoding="utf-8")) == {"Anna": "Person A"}
    if os.name == "posix":
        assert stat.S_IMODE(target.stat().st_mode) & 0o077 == 0
    with pytest.raises(FileExistsError):
        os_support.write_private_text(target, "{}")


def test_corpus_pseudonym_map_is_private(monkeypatch, services):
    from engine.core.platform import os_support
    from engine.domains.humanities.social_science.tools import SocialCorpusTool

    monkeypatch.setattr(os_support, "protect_secret_file", lambda path: None)
    context = _context(services)
    text = "**** *speaker_a\nHo parlato con Anna Rossi ieri.\n"
    result = asyncio.run(SocialCorpusTool().run({"action": "anonymise", "text": text, "names": ["Anna Rossi"]},
                                                context))
    assert result.ok, result.output
    summary = json.loads(result.output)
    mapping = Path(summary["mapping"].split(" (")[0])
    assert summary["replaced"] == 1 and "Anna Rossi" in mapping.read_text(encoding="utf-8")
    if os.name == "posix":
        assert stat.S_IMODE(mapping.stat().st_mode) & 0o077 == 0


def test_speaker_extra_names_string_is_one_name():
    from engine.tools.media.speakers import _name_list

    assert _name_list("Marco Bianchi") == ["Marco Bianchi"]
    assert _name_list("Anna, Luca") == ["Anna", "Luca"]
    assert _name_list(["Anna", " "]) == ["Anna"] and _name_list(None) == [] and _name_list(3) == []


def test_speakers_path_reaches_the_permission_checks_for_every_action_that_reads_one(services, tmp_path):
    from engine.tools.media.speakers import SpeakersTool

    tool, context = SpeakersTool(), _context(services)
    audio = tmp_path / "talk.wav"
    for action in ("transcribe", "rename", "export", "anonymize", "enroll", " Transcribe ", "", None):
        assert tool.target_paths({"action": action, "path": str(audio)}, context) == [audio], action
    assert tool.target_paths({"path": str(audio)}, context) == [audio]
    for action in ("voices", "forget_voice", " Voices "):
        assert tool.target_paths({"action": action, "path": str(audio)}, context) == [], action


def test_array_arguments_given_as_strings():
    from engine.tools.formats.scientific_files import _image_names
    from engine.domains.humanities.society.tools import _strings

    assert _image_names("label") == ["label"] and _image_names("label, macro") == ["label", "macro"]
    assert _image_names(None) == [] and _image_names(["macro"]) == ["macro"]
    assert _strings("ansa") == ["ansa"] and _strings(["md", "json"]) == ["md", "json"] and _strings(None) == []


# --------------------------------------------------------------------------- #
# Bad values answered as errors
# --------------------------------------------------------------------------- #

def test_schedule_that_is_not_an_object_is_refused():
    from engine.tools.personal.scheduling import ScheduleTaskTool

    context = SimpleNamespace(restricted=False)
    result = asyncio.run(ScheduleTaskTool().run({"title": "t", "kind": "reminder", "prompt": "p",
                                                 "schedule_type": "daily", "schedule": "08:30"}, context))
    assert not result.ok and "schedule must be an object" in result.output


def test_mutation_test_refuses_a_reversed_line_range(monkeypatch, tmp_path):
    from engine.coding.verification import loop_hooks
    from engine.tools.code.quality_gate import MutationTestTool

    (tmp_path / "mod.py").write_text("a = 1\nb = 2\n", encoding="utf-8")
    session = SimpleNamespace(root=tmp_path, relative=lambda path: "mod.py", mutation_max_mutants=20)
    monkeypatch.setattr(loop_hooks, "session_for", lambda context: session)
    monkeypatch.setattr("engine.coding.workspace.paths.resolve_code_path", lambda raw, context: tmp_path / raw)
    context = SimpleNamespace(restricted=False, computer_access=True)
    result = asyncio.run(MutationTestTool().run({"path": "mod.py", "lines": "40-10"}, context))
    assert not result.ok and "no line of mod.py" in result.output


def test_retime_with_a_zero_frame_rate_is_an_error(services, tmp_path):
    from engine.tools.media.subtitles import SubtitlesTool

    srt = tmp_path / "a.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nCiao\n", encoding="utf-8")
    context = _context(services)
    result = asyncio.run(SubtitlesTool().run({"action": "retime", "path": str(srt), "from_fps": 25, "to_fps": "0.0"},
                                             context))
    assert not result.ok and "to_fps must be a positive number" in result.output
    result = asyncio.run(SubtitlesTool().run({"action": "retime", "path": str(srt), "sync": [1, 2]}, context))
    assert not result.ok and "sync must be" in result.output


def test_extract_from_a_signed_file_without_a_content_name(monkeypatch, services, tmp_path):
    import engine.formats.signatures as signatures
    import engine.formats.signatures.model as model
    from engine.tools.formats import signatures as signature_tools

    report = SimpleNamespace(content=None, content_name=None, signatures=[])
    monkeypatch.setattr(signatures, "read_signed_file", lambda path, content, trust: report)
    monkeypatch.setattr(signatures, "trust_list", lambda settings: None)
    monkeypatch.setattr(model, "describe_report", lambda report, show: "report")
    monkeypatch.setattr(signature_tools, "_mark_legal", lambda context, source: None)
    signed = tmp_path / "x.p7m"
    signed.write_bytes(b"0")
    result = asyncio.run(signature_tools.DigitalSignatureTool().run({"path": str(signed), "action": "extract"},
                                                                    _context(services)))
    assert result.ok and result.output.startswith("Nothing to extract: no content inside")


def test_in_place_consent_needs_the_whole_database_name():
    from engine.tools.files.sqlite import names_database

    path = Path("/home/u/a.db")
    assert not names_database(path, ["aggiorna data.db per favore"])
    assert names_database(path, ["modifica a.db direttamente"])
    assert names_database(path, ["change /home/u/a.db."]) and names_database(path, ["usa 'a.db'"])
    assert not names_database(path, ["", "nothing"])
