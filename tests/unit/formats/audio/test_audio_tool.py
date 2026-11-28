"""
I47 audio files, the tool and the wiring (engine/tools/media/audio.py, inspect_file, summarize_document, uploads,
knowledge, tool selection):

  - audio_file edit_tags writes a tagged COPY in the outputs folder (never overwriting, the original untouched);
    in_place only when the user named the file (backup first, write rules: confirmation outside the working folder,
    "deny" refuses); the file is replaced by one rename, never emptied;
  - info, waveform / spectrogram, playlist (new and converted), convert and split_cue (ffmpeg, skipped without it);
  - inspect_file / summarize_document describe audio files (with the two pictures), playlists, cue sheets and
    tracker modules; go.mod still goes to the generic inspector;
  - uploads: playlists / modules described (audio.describe_attachments), audio files only with
    audio.describe_audio_uploads (default off: unchanged);
  - tool selection: keyword only, unrelated prompts byte-identical; a ChatRunner turn tagging a file then converting;
  - settings defaults and the policy.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import pytest

from tests.support.samples import audio_samples as samples

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def make_context(services, conversation_id="audio"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def run_tool(services, arguments, context=None):
    from engine.tools.media.audio import AudioFileTool

    context = context or make_context(services)
    return asyncio.run(AudioFileTool().run(arguments, context)), context


# --------------------------------------------------------------------------- #
# edit_tags
# --------------------------------------------------------------------------- #

def test_edit_tags_writes_a_copy(services, tmp_path):
    from engine.formats.audio.tags import read_audio_info

    source = samples.mp3_file(tmp_path / "song.mp3")
    before = source.read_bytes()
    cover = tmp_path / "cover.png"
    cover.write_bytes(samples.png_bytes())
    result, context = run_tool(services, {"action": "edit_tags", "path": str(source), "cover": str(cover),
                                          "tags": {"title": "New title", "lyrics": "la la", "comment": ""}})
    assert result.ok, result.output
    target = context.workspace / "outputs" / "song_tagged.mp3"
    assert result.files == [target] and source.read_bytes() == before
    assert "Tagged copy written" in result.output and "title: Sine -> New title" in result.output
    assert "pictures: 0 -> 1" in result.output
    info = read_audio_info(target)
    assert info.tags["title"] == ["New title"] and info.tags["lyrics"] == ["la la"] and len(info.pictures) == 1
    again, _ = run_tool(services, {"action": "edit_tags", "path": str(source), "tags": {"title": "x"}}, context)
    assert again.files == [context.workspace / "outputs" / "song_tagged_2.mp3"]


@pytest.mark.parametrize("arguments, expected", [
    ({"action": "edit_tags", "path": "{dir}/song.mp3"}, "nothing to change"),
    ({"action": "edit_tags", "path": "{dir}/song.mp3", "tags": {"mood": "x"}}, "unknown tag"),
    ({"action": "edit_tags", "path": "{dir}/notes.txt", "tags": {"title": "x"}}, "not edited"),
    ({"action": "bogus", "path": "{dir}/song.mp3"}, "action must be one of"),
    ({"action": "info", "path": "{dir}/missing.mp3"}, "file not found"),
    ({"action": "playlist"}, "give entries"),
])
def test_errors_are_readable(services, tmp_path, arguments, expected):
    samples.mp3_file(tmp_path / "song.mp3")
    (tmp_path / "notes.txt").write_text("x")
    arguments = {k: v.replace("{dir}", str(tmp_path)) if isinstance(v, str) else v for k, v in arguments.items()}
    result, _ = run_tool(services, arguments)
    assert not result.ok and expected in result.output, result.output


def test_in_place_only_when_the_user_named_the_file(services, tmp_path, monkeypatch):
    from engine.formats.audio.tags import read_audio_info
    from engine.tools.web import browser as browser_tools
    from engine.tools.media.audio import AudioFileTool

    context = make_context(services)
    path = samples.flac_file(context.workspace / "track.flac")
    original = path.read_bytes()
    arguments = {"action": "edit_tags", "path": str(path), "in_place": True, "tags": {"album": "Changed"}}
    monkeypatch.setattr(browser_tools, "turn_user_texts", lambda ctx: ["fix the album of my song please"])
    refused, _ = run_tool(services, arguments, context)
    assert not refused.ok and "did not name track.flac" in refused.output and path.read_bytes() == original
    monkeypatch.setattr(browser_tools, "turn_user_texts", lambda ctx: ["in track.flac set the album to Changed"])
    done, _ = run_tool(services, arguments, context)
    assert done.ok, done.output
    backup = context.workspace / "outputs" / "track_backup.flac"
    assert done.files == [backup] and backup.read_bytes() == original
    assert read_audio_info(path).tags["album"] == ["Changed"] and f"Tags changed in place: {path}" in done.output
    assert not list(path.parent.glob(".*carlegid-tagging*"))            # no temporary left behind
    tool = AudioFileTool()
    assert tool.requires_confirmation(arguments, context) is False      # the working folder: free
    outside = samples.flac_file(tmp_path / "track.flac")
    assert tool.requires_confirmation({**arguments, "path": str(outside)}, context) is True
    assert tool.requires_confirmation({**arguments, "path": str(outside), "in_place": False}, context) is False
    monkeypatch.setattr(AudioFileTool, "_write_rule", staticmethod(lambda target, ctx: "deny"))
    denied, _ = run_tool(services, arguments, context)
    assert not denied.ok and "DENIES" in denied.output


def test_failed_in_place_write_leaves_the_file_whole(services, monkeypatch):
    from engine.formats.audio import AudioError
    from engine.tools.web import browser as browser_tools

    context = make_context(services)
    path = samples.mp3_file(context.workspace / "keep.mp3")
    original = path.read_bytes()
    monkeypatch.setattr(browser_tools, "turn_user_texts", lambda ctx: ["retag keep.mp3"])

    def broken(*args, **kwargs):
        raise AudioError("disk trouble")

    monkeypatch.setattr("engine.formats.audio.tags.write_tags", broken)
    result, _ = run_tool(services, {"action": "edit_tags", "path": str(path), "in_place": True,
                                    "tags": {"title": "x"}}, context)
    assert not result.ok and "disk trouble" in result.output
    assert path.read_bytes() == original and not list(path.parent.glob(".*carlegid-tagging*"))


# --------------------------------------------------------------------------- #
# Other actions
# --------------------------------------------------------------------------- #

def test_info_waveform_spectrogram(services, tmp_path):
    wav = samples.wav_file(tmp_path / "tone.wav", seconds=1.0, rate=8000)
    info, context = run_tool(services, {"action": "info", "path": str(wav)})
    assert info.ok and "Audio file tone.wav: WAV" in info.output and "title: Wave Title" in info.output
    for action in ("waveform", "spectrogram"):
        result, _ = run_tool(services, {"action": action, "path": str(wav)}, context)
        assert result.ok, result.output
        assert result.files == [context.workspace / "outputs" / f"tone_{action}.png"]
    module, _ = run_tool(services, {"action": "info", "path": str(samples.xm_file(tmp_path / "a.xm"))}, context)
    assert "FastTracker 2 XM a.xm: \"XM Song\"" in module.output


def test_playlist_created_and_converted(services, tmp_path):
    first = samples.mp3_file(tmp_path / "one.mp3")
    result, context = run_tool(services, {"action": "playlist", "title": "Road trip", "format": "pls",
                                          "entries": [str(first), {"location": "http://radio.example/live",
                                                                   "title": "Radio"}]})
    assert result.ok, result.output
    target = context.workspace / "outputs" / "Road_trip.pls"
    text = target.read_text()
    assert f"File1={first}" in text and "Title1=Tester - Sine" in text and "Length1=1" in text
    cue = tmp_path / "album.cue"
    cue.write_text('FILE "album.wav" WAVE\n  TRACK 01 AUDIO\n    TITLE "A"\n    INDEX 01 00:00:00\n')
    converted, _ = run_tool(services, {"action": "playlist", "path": str(cue), "format": "m3u8"}, context)
    assert converted.ok and str(tmp_path / "album.wav") in (context.workspace / "outputs" / "album.m3u8").read_text()


@needs_ffmpeg
def test_convert_and_split_cue(services, tmp_path):
    from engine.formats.audio.tags import read_audio_info

    wav = samples.wav_file(tmp_path / "album.wav", seconds=2.0, rate=8000)
    result, context = run_tool(services, {"action": "convert", "path": str(wav), "format": "flac", "end": "1"})
    assert result.ok, result.output
    target = context.workspace / "outputs" / "album.flac"
    assert result.files == [target] and "original unchanged" in result.output
    assert read_audio_info(target).duration_s == pytest.approx(1.0, abs=0.05)
    cue = tmp_path / "album.cue"
    cue.write_text('PERFORMER "Band"\nTITLE "Disc"\nFILE "album.wav" WAVE\n  TRACK 01 AUDIO\n    TITLE "One"\n'
                   '    INDEX 01 00:00:00\n  TRACK 02 AUDIO\n    TITLE "Two"\n    INDEX 01 00:01:00\n')
    split, _ = run_tool(services, {"action": "split_cue", "path": str(cue), "format": "mp3"}, context)
    assert split.ok, split.output
    names = [f.name for f in split.files]
    assert names == ["01 - One.mp3", "02 - Two.mp3"]
    second = read_audio_info(split.files[1])
    assert second.tags["title"] == ["Two"] and second.tags["album"] == ["Disc"] and second.tags["tracknumber"] == ["2/2"]


def test_convert_without_ffmpeg_says_so(services, tmp_path, monkeypatch):
    from engine.tools.media import audio as audio_tools

    monkeypatch.setattr(audio_tools, "ffmpeg_program", lambda settings: None)
    result, _ = run_tool(services, {"action": "convert", "path": str(samples.wav_file(tmp_path / "a.wav")),
                                    "format": "mp3"})
    assert not result.ok and "need ffmpeg" in result.output


# --------------------------------------------------------------------------- #
# Reading through inspect_file / summarize_document / uploads / knowledge
# --------------------------------------------------------------------------- #

def test_inspect_file_and_summarize_document(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    cue = tmp_path / "a.cue"
    cue.write_text('FILE "a.wav" WAVE\n  TRACK 01 AUDIO\n    TITLE "Solo"\n    INDEX 01 00:00:00\n')
    playlist = tmp_path / "list.m3u8"
    playlist.write_text("#EXTM3U\n#EXTINF:10,X - Y\nsong.mp3\n")
    files = {samples.wav_file(tmp_path / "a.wav"): "Audio file a.wav: WAV",
             samples.mp3_file(tmp_path / "song.mp3"): "title: Sine",
             cue: "cue sheet a.cue: 1 tracks", playlist: "extended M3U list.m3u8: 1 entries",
             samples.it_file(tmp_path / "s.it"): "Impulse Tracker IT s.it"}
    context = make_context(services)
    for path, expected in files.items():
        for tool in (InspectFileTool(), SummarizeDocumentTool()):
            result = asyncio.run(tool.run({"path": str(path)}, context))
            assert result.ok and expected in result.output, (path.name, tool.name, result.output)
    wav_result = asyncio.run(InspectFileTool().run({"path": str(tmp_path / "a.wav")}, context))
    assert [f.suffix for f in wav_result.files] == [".png", ".png"]
    services.settings.audio.images_on_inspect = False
    plain = asyncio.run(InspectFileTool().run({"path": str(tmp_path / "a.wav")}, context))
    assert plain.files == []


def test_uploads_described_by_setting(services, tmp_path):
    from engine.api.routes.files.files import describe_audio_upload, upload_describers

    assert describe_audio_upload in upload_describers()
    module = services.files.save_bytes("up", "song.xm", samples.xm_file(tmp_path / "a.xm").read_bytes())
    described = asyncio.run(describe_audio_upload(services, module))
    assert described["description"].startswith("FastTracker 2 XM, 2 channels")
    song = samples.mp3_file(tmp_path / "s.mp3").read_bytes()
    audio = services.files.save_bytes("up", "song.mp3", song)
    assert asyncio.run(describe_audio_upload(services, audio))["description"] is None          # default: unchanged
    services.settings.audio.describe_audio_uploads = True
    again = services.files.save_bytes("up", "song2.mp3", song)
    assert asyncio.run(describe_audio_upload(services, again))["description"] == "MP3, 0:01: Tester - Sine (Album)"
    services.settings.audio.describe_attachments = False
    off = services.files.save_bytes("up", "song3.xm", samples.xm_file(tmp_path / "b.xm").read_bytes())
    assert asyncio.run(describe_audio_upload(services, off))["description"] is None
    other = services.files.save_bytes("up", "notes.txt", b"hi")
    assert asyncio.run(describe_audio_upload(services, other))["description"] is None


def test_knowledge_extractor_reads_playlists(tmp_path):
    from engine.knowledge.loaders.documents import extractor_for, load_document_full

    cue = tmp_path / "disc.cue"
    cue.write_text('TITLE "Blue"\nFILE "a.wav" WAVE\n  TRACK 01 AUDIO\n    TITLE "So What"\n    INDEX 01 00:00:00\n')
    assert extractor_for(cue).name == "playlist"
    document = load_document_full(cue)
    assert "So What" in document.sections[0].text and document.title == "Blue"


def test_go_mod_still_goes_to_the_generic_inspector(tmp_path):
    from engine.formats.audio import audio_family

    go = tmp_path / "go.mod"
    go.write_text("module x\n" * 100)
    assert audio_family(go) is None


# --------------------------------------------------------------------------- #
# Tool selection
# --------------------------------------------------------------------------- #

class SameVector:
    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text, conversation_id=None):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(registry, SameVector(), "embed-model")
    return asyncio.run(selector.select(text, computer_access=True, conversation_id=conversation_id))


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?",
                                  "summarize this pdf report", "fix the failing test in parser.py",
                                  "update go.mod to the new version", "apri il sito www.esempio.it"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.agents.tool_choice.tool_selector import CORE_TOOLS
    from engine.tools.framework.registry import ToolRegistry, default_tools

    assert "audio_file" not in CORE_TOOLS
    with_tool = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name != "audio_file"]), text, "c1")
    assert "audio_file" not in [t.name for t in with_tool]
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["change the ID3 tags of song.mp3", "modifica i tag mp3 del brano",
                                  "converti questo file in flac", "draw the spectrogram", "disegna la forma d'onda",
                                  "split album.cue into tracks", "what is in music.xm?", "make an m3u playlist file",
                                  "add the album art", "Spektrogramm bitte", "画一个频谱图"])
def test_audio_requests_get_the_tool(text):
    from engine.tools.framework.registry import ToolRegistry

    names = [t.name for t in selected(ToolRegistry(), text)]
    assert "audio_file" in names and "inspect_file" in names


# --------------------------------------------------------------------------- #
# Multi-turn through the ChatRunner
# --------------------------------------------------------------------------- #

def test_chat_turn_where_the_model_tags_then_reads(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    source = samples.mp3_file(tmp_path / "demo.mp3")
    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("audio_file"), services.tools.get("inspect_file")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("audio_file", action="edit_tags", path=str(source), tags={"title": "Demo"}),
                        {"message": {"content": "Tagged copy ready."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                               language="en", message="Set the title to Demo")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        copy = next(a for m in services.conversations.list_messages(conversation["id"])
                    for a in (m.get("attachments") or []) if a.get("name") == "demo_tagged.mp3")
        fake.scripts = [call("audio_file", action="info", path=copy["path"]),
                        {"message": {"content": "The title is Demo."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                                language="en", message="Check it")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second

    conversation, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert "Tagged copy written" in tool_messages[0]["content"]
    assert "title: Demo" in tool_messages[1]["content"]
    assert source.read_bytes() == samples.mp3_file(tmp_path / "fresh.mp3").read_bytes()     # the original untouched


# --------------------------------------------------------------------------- #
# Settings and policy
# --------------------------------------------------------------------------- #

def test_settings_defaults_and_policy(services):
    from engine.core.settings import AudioSettings, get_settings

    defaults = AudioSettings()
    assert (defaults.describe_attachments, defaults.describe_audio_uploads, defaults.tag_backend,
            defaults.images_on_inspect) == (True, False, "auto", True)
    assert get_settings().audio.describe_audio_uploads is False
    tool = services.tools.get("audio_file")
    assert tool is not None and tool.group == "documents"
    assert services.permissions.policy_for("audio_file") == "auto"
    assert "IN PLACE" in tool.permission_summary({"action": "edit_tags", "path": "a.mp3", "in_place": True,
                                                  "tags": {"title": "x"}})
