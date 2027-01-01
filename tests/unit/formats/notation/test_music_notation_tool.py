"""
create_score and the reading of sheet-music files (engine/tools/media/notation.py, engine/api/routes/files/files.py):

  - from a JSON score: MusicXML + ABC + MIDI + piano roll + WAV in the chat's outputs folder, readable again, never
    overwriting an earlier result; formats chosen; invalid scores fail with readable errors;
  - from a source file: MIDI -> notation (quantized), an ABC file with several tunes (tune), MusicXML -> ABC;
    unknown files and missing tunes fail clearly;
  - the PDF: with no engraver a clear message (what to install), with LilyPond (mocked) musicxml2ly then lilypond
    in the sandboxed runner, with MuseScore (mocked) offscreen; a real LilyPond run when one is installed here;
  - inspect_file / summarize_document on .musicxml, MusicXML .xml, .abc, .mscz and a score inside a zip;
  - an uploaded score gets a one-line description (notation.describe_attachments, off = none);
  - tool selection: keyword only (several languages), unrelated turns byte-identical;
  - a multi-turn ChatRunner turn: the model writes a score, then inspects it.
"""

from __future__ import annotations

import asyncio
import json
import zipfile
from pathlib import Path

import pytest

from engine.formats.notation import read_scores
from tests.unit.formats.midi.test_midi_create_tool import make_context, selected
from tests.unit.formats.notation.test_music_notation_formats import ABC_FILE, MSCX4, PARTWISE, SONG

def run(services, arguments, conversation_id="score"):
    from engine.tools.media.notation import CreateScoreTool

    context = make_context(services, conversation_id)
    return asyncio.run(CreateScoreTool().run(arguments, context)), context


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

def test_create_score_from_json_writes_every_format(services):
    services.settings.midi.sample_rate = 8000
    result, context = run(services, {"score": SONG, "filename": "ode"})
    assert result.ok, result.output
    names = [Path(f).name for f in result.files]
    assert names == ["ode.musicxml", "ode.abc", "ode.mid", "ode_pianoroll.png", "ode.wav"]
    assert all(Path(f).parent == context.workspace / "outputs" for f in result.files)
    [from_xml] = read_scores(result.files[0])
    [from_abc] = read_scores(result.files[1])
    assert [p.name for p in from_xml.parts] == [p.name for p in from_abc.parts] == ["Melody", "Bass", "Drums"]
    assert "Score 'Ode': JSON score" in result.output and "Melody = Flute" in result.output
    assert "Drums = drums (channel 10)" in result.output and "simple built-in synthesizer" in result.output
    # a second call never overwrites the first results
    again, _ = run(services, {"score": SONG, "filename": "ode", "formats": ["abc"]})
    assert again.ok and [Path(f).name for f in again.files] == ["ode_2.abc", "ode_2_pianoroll.png"]
    assert result.files[1].read_text() == (context.workspace / "outputs" / "ode.abc").read_text()


def test_invalid_requests_fail_readably(services):
    bad = {"tracks": [{"instrument": "piano", "notes": [{"pitch": "Z9", "start": 0}]}]}
    result, _ = run(services, {"score": bad})
    assert not result.ok and "score not valid" in result.output and "'Z9' is not a note name" in result.output
    result, _ = run(services, {})
    assert not result.ok and "give a JSON score" in result.output
    result, _ = run(services, {"score": SONG, "formats": ["mp3"]})
    assert not result.ok and "unknown formats mp3" in result.output
    result, _ = run(services, {"source": "/nonexistent/song.abc"})
    assert not result.ok and "file not found" in result.output


def test_create_score_converts_source_files(services, tmp_path):
    from engine.formats.midi.score import parse_score, score_to_midi
    from engine.formats.midi.smf import write_midi

    midi_path = write_midi(score_to_midi(parse_score(SONG)), tmp_path / "ode.mid")
    result, _ = run(services, {"source": str(midi_path), "formats": ["musicxml", "abc"]})
    assert result.ok, result.output
    assert "from ode.mid" in result.output and [Path(f).suffix for f in result.files] == [".musicxml", ".abc", ".png"]
    [score] = read_scores(result.files[0])
    assert [p.name for p in score.parts] == ["Melody", "Bass", "Drums"]
    triplet_notes = [n for n in score.parts[0].notes if n.duration.denominator == 3]
    assert len(triplet_notes) == 3                           # the default grid keeps the triplets

    abc = tmp_path / "tunes.abc"
    abc.write_text(ABC_FILE)
    result, _ = run(services, {"source": str(abc), "tune": 2, "formats": ["musicxml", "midi"]})
    assert result.ok and "Dorian Tune" in result.output and "tune 2 of 3" in result.output
    result, _ = run(services, {"source": str(abc), "tune": 9})
    assert not result.ok and "the file has 3 tune(s)" in result.output

    xml = tmp_path / "song.musicxml"
    xml.write_text(PARTWISE)
    result, _ = run(services, {"source": str(xml), "formats": ["abc", "midi"]})
    assert result.ok and "The MIDI file plays the repeats" in result.output
    assert "|:" in result.files[0].read_text()

    text = tmp_path / "notes.txt"
    text.write_text("hello")
    result, _ = run(services, {"source": str(text)})
    assert not result.ok and "is not a score" in result.output


def test_registered_with_the_document_policy(services):
    tool = services.tools.get("create_score")
    assert tool is not None and tool.group == "documents"
    assert services.permissions.policy_for("create_score") == services.permissions.policy_for("create_document")
    assert tool.path_scope == "file_read" and tool.path_arguments == ("source",)      # a source is only read
    assert "create_score" in tool.permission_summary({"score": SONG}) and "Ode" in tool.permission_summary({"score": SONG})
    taught = tool.description + json.dumps(tool.input_schema)      # what the model reads: description + schema
    for expected in ("MusicXML", "ABC", "lyrics", "source", "MuseScore", "LilyPond", "quantize", "tune"):
        assert expected in taught, expected


# --------------------------------------------------------------------------- #
# The PDF (decision D22: only with LilyPond or MuseScore installed)
# --------------------------------------------------------------------------- #

def test_pdf_without_an_engraver_says_what_to_install(services):
    services.settings.notation.engraver = "none"
    result, _ = run(services, {"score": SONG, "formats": ["musicxml", "pdf"]})
    assert result.ok and not any(str(f).endswith(".pdf") for f in result.files)
    assert "needs LilyPond or MuseScore" in result.output and "MusicXML file opens in MuseScore" in result.output
    services.settings.notation.engraver = "lilypond"
    services.settings.notation.lilypond = "/nonexistent/lilypond"
    from engine.formats.notation.engrave import find_engraver
    assert find_engraver(services.settings.notation) is None


def test_pdf_with_lilypond_runs_musicxml2ly_then_lilypond_sandboxed(services, monkeypatch, tmp_path):
    from engine.formats.common import programs as format_programs
    from engine.formats.notation import engrave

    calls = []

    def fake_run(command, work, *, timeout_s, readable=None, max_output_bytes=0):
        calls.append((command, readable))
        if "--pdf" in command:
            (Path(work) / "score.pdf").write_bytes(b"%PDF-1.4\n" + b"x" * 200)
        return "ok"

    monkeypatch.setattr(format_programs, "run_program", fake_run)
    monkeypatch.setattr(engrave, "find_engraver", lambda settings: ("lilypond", "/opt/lily/bin/lilypond"))
    monkeypatch.setattr(engrave, "_musicxml2ly", lambda program: "/opt/lily/bin/musicxml2ly")
    result, context = run(services, {"score": SONG, "formats": ["pdf"], "filename": "ode"})
    assert result.ok, result.output
    assert [Path(f).name for f in result.files] == ["ode_pianoroll.png", "ode.pdf"]
    assert "PDF engraved by LilyPond." in result.output
    assert calls[0][0][0] == "/opt/lily/bin/musicxml2ly" and calls[1][0][:3] == ["/opt/lily/bin/lilypond", "-s", "--pdf"]
    assert Path("/opt/lily") in calls[1][1]
    # the temporary MusicXML handed to the program is removed
    assert not list((context.workspace / "outputs").glob(".*"))

    # PNG pages: one lilypond run makes the PDF and the pages; several pages are numbered
    def two_pages(command, work, *, timeout_s, readable=None, max_output_bytes=0):
        calls.append((command, readable))
        if "--png" in command:
            (Path(work) / "score.pdf").write_bytes(b"%PDF-1.4\n" + b"x" * 200)
            for page in (1, 2):
                (Path(work) / f"score-page{page}.png").write_bytes(b"\x89PNG" + b"x" * 50)
        return ""

    monkeypatch.setattr(format_programs, "run_program", two_pages)
    result, _ = run(services, {"score": SONG, "formats": ["pdf", "png"], "filename": "ode"})
    assert [Path(f).name for f in result.files] == ["ode_2_pianoroll.png", "ode_2.pdf", "ode_2_page1.png", "ode_2_page2.png"]
    assert "PDF and 2 PNG page(s) engraved by LilyPond." in result.output
    assert "--pdf" in calls[-1][0] and "--png" in calls[-1][0] and "-dresolution=110" in calls[-1][0]


def test_pdf_with_musescore_runs_offscreen(services, monkeypatch):
    from engine.formats.common import programs as format_programs
    from engine.formats.notation import engrave

    seen = []

    def fake_run(command, work, *, timeout_s, readable=None, max_output_bytes=0):
        seen.append(command)
        Path(command[command.index("-o") + 1]).write_bytes(b"%PDF-1.4\n" + b"x" * 200)
        return ""

    monkeypatch.setattr(format_programs, "run_program", fake_run)
    monkeypatch.setattr(engrave, "find_engraver", lambda settings: ("musescore", "/usr/bin/mscore"))
    result, _ = run(services, {"score": SONG, "formats": ["musicxml", "pdf"]})
    assert result.ok and "PDF engraved by MuseScore." in result.output
    assert seen[0][:3] == ["/usr/bin/env", "QT_QPA_PLATFORM=offscreen", "/usr/bin/mscore"]

    def failing(command, work, **kwargs):
        raise format_programs.ConversionFailed("mscore failed (exit 1): boom")

    monkeypatch.setattr(format_programs, "run_program", failing)
    result, _ = run(services, {"score": SONG, "formats": ["pdf"]})
    assert result.ok and "could not engrave the score" in result.output


def test_lilypond_is_found_in_the_local_opt_folder(monkeypatch, tmp_path):
    from engine.formats.notation import engrave

    folder = tmp_path / ".local" / "opt" / "lilypond-2.24.4" / "bin"
    folder.mkdir(parents=True)
    for name in ("lilypond", "musicxml2ly"):
        (folder / name).write_text("#!/bin/sh\n")
        (folder / name).chmod(0o755)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(engrave.shutil, "which", lambda name: None)
    from engine.core.settings import NotationSettings

    assert engrave.find_engraver(NotationSettings()) == ("lilypond", str(folder / "lilypond"))
    assert engrave.find_engraver(NotationSettings(engraver="musescore")) is None


@pytest.mark.skipif(__import__("engine.formats.notation.engrave", fromlist=["x"]).find_lilypond() is None,
                    reason="LilyPond not installed here")
def test_real_lilypond_engraves_a_pdf_and_png_pages(services, tmp_path):
    from engine.core.settings import NotationSettings
    from engine.formats.notation.convert import from_json
    from engine.formats.notation.engrave import engrave_pdf
    from engine.formats.notation.musicxml import write_musicxml

    source = tmp_path / "ode.musicxml"
    source.write_text(write_musicxml(from_json(SONG)))
    pdf, label = engrave_pdf(source, tmp_path / "ode.pdf", NotationSettings(engraver="lilypond"), 240)
    assert label == "LilyPond" and pdf.read_bytes()[:4] == b"%PDF"
    # through the tool, from an ABC source: the PDF and a PNG page, made in the sandbox
    abc = tmp_path / "tunes.abc"
    abc.write_text(ABC_FILE)
    services.settings.notation.engraver = "lilypond"
    result, _ = run(services, {"source": str(abc), "formats": ["pdf", "png"], "filename": "kesh"})
    assert result.ok and "engraved by LilyPond" in result.output, result.output
    names = [Path(f).name for f in result.files]
    assert names[:2] == ["kesh_pianoroll.png", "kesh.pdf"] and names[2] == "kesh.png"
    from PIL import Image

    with Image.open(result.files[2]) as page:
        assert page.width > 300 and page.height > 300


# --------------------------------------------------------------------------- #
# Reading: inspect_file, summarize_document, archives, uploads
# --------------------------------------------------------------------------- #

def score_files(tmp_path) -> dict[str, Path]:
    files = {"musicxml": tmp_path / "song.musicxml", "xml": tmp_path / "song.xml", "abc": tmp_path / "tunes.abc",
             "mscz": tmp_path / "violin.mscz"}
    files["musicxml"].write_text(PARTWISE)
    files["xml"].write_text(PARTWISE)
    files["abc"].write_text(ABC_FILE)
    with zipfile.ZipFile(files["mscz"], "w") as archive:
        archive.writestr("violin.mscx", MSCX4)
    return files


def test_inspect_file_and_summarize_document_describe_scores(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    files = score_files(tmp_path)
    context = make_context(services)
    expected = {"musicxml": ["(MusicXML)", '"Little Song" by Anna Rossi', "Voice [Soprano]", "Time signature: 3/4",
                             "Key: G major", "Tempo: 90 bpm", "Repeats: backward repeat at measure 2",
                             "Lyrics: Hello", "m1: Voice: G4:1"],
                "abc": ["(ABC): 3 tunes", "1. The Kesh", "--- Tune 2 ---", "Key: G major", "Two Voices"],
                "mscz": ["(MuseScore 4.20)", "Violin", "Key: C minor", "Time signature: 2/4"]}
    expected["xml"] = expected["musicxml"]
    for kind, path in files.items():
        for tool in (InspectFileTool(), SummarizeDocumentTool()):
            result = asyncio.run(tool.run({"path": str(path)}, context))
            assert result.ok, (kind, tool.name, result.output)
            for text in expected[kind]:
                assert text in result.output, (kind, tool.name, text, result.output)
            assert [Path(f).name for f in result.files] == [f"{path.stem}_pianoroll.png"]
    broken = tmp_path / "broken.musicxml"
    broken.write_text("<score-partwise><part>")
    result = asyncio.run(InspectFileTool().run({"path": str(broken)}, context))
    assert not result.ok and "score file not read" in result.output


def test_inspect_file_reads_a_score_inside_a_zip(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool

    archive = tmp_path / "music.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("folk/tunes.abc", ABC_FILE)
    result = asyncio.run(InspectFileTool().run({"path": str(archive)}, make_context(services)))
    assert "--- folk/tunes.abc ---" in result.output and "3 tunes" in result.output


def test_uploaded_score_gets_a_description(services, tmp_path):
    from engine.api.routes.files.files import describe_score_upload

    info = services.files.save_bytes("upload-score", "song.musicxml", PARTWISE.encode())
    described = asyncio.run(describe_score_upload(services, info))
    assert described["description"].startswith('MusicXML score, "Little Song", 2 parts (Voice, Clarinet in Bb), '
                                               "3 measures, 3/4, G major, 90 bpm")
    assert "with lyrics" in described["description"]
    tunes = services.files.save_bytes("upload-score", "tunes.abc", ABC_FILE.encode())
    assert "3 tunes" in asyncio.run(describe_score_upload(services, tunes))["description"]
    other = services.files.save_bytes("upload-score", "notes.txt", b"plain")
    assert asyncio.run(describe_score_upload(services, other))["description"] is None
    broken = services.files.save_bytes("upload-score", "broken.mscz", b"junk")
    assert asyncio.run(describe_score_upload(services, broken))["description"] is None
    services.settings.notation.describe_attachments = False
    again = services.files.save_bytes("upload-score", "song2.musicxml", PARTWISE.encode())
    assert asyncio.run(describe_score_upload(services, again))["description"] is None


# --------------------------------------------------------------------------- #
# Tool selection
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?", "summarize this pdf report",
                                  "what is my credit score?", "learn the abc of python", "the final score was 3-1",
                                  "compose a song with lyrics about summer"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.agents.tool_choice.tool_selector import CORE_TOOLS
    from engine.tools.framework.registry import ToolRegistry, default_tools

    assert "create_score" not in CORE_TOOLS
    with_tool = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name != "create_score"]), text, "c1")
    assert "create_score" not in [t.name for t in with_tool]
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["convert song.musicxml to ABC", "write the sheet music for this melody",
                                  "scrivi lo spartito per flauto", "apri il file tune.abc", "open score.mscz",
                                  "export to MusicXML", "engrave it with LilyPond", "una partitura per quartetto",
                                  "écris une partition musicale", "Notenblatt für Klavier", "напиши ноты",
                                  "把这首歌写成乐谱", "楽譜を作って", "write it in abc notation"])
def test_score_requests_get_the_tool(text):
    from engine.tools.framework.registry import ToolRegistry

    names = [t.name for t in selected(ToolRegistry(), text)]
    assert "create_score" in names and "inspect_file" in names, names


# --------------------------------------------------------------------------- #
# Multi-turn through the ChatRunner
# --------------------------------------------------------------------------- #

def test_chat_turn_where_the_model_writes_sheet_music(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    services.settings.midi.render_wav = False
    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("create_score"), services.tools.get("inspect_file")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("create_score", score=SONG, filename="ode"),
                        {"message": {"content": "Here is the score as MusicXML and ABC."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL, language="en",
                                                               message="Write the sheet music of a short melody")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        xml = next(a for m in services.conversations.list_messages(conversation["id"]) for a in (m.get("attachments") or [])
                   if a.get("name") == "ode.musicxml")
        fake.scripts = [call("inspect_file", path=xml["path"]), {"message": {"content": "It is in D major."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL, language="en",
                                                                message="Which key is the score in?")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second

    conversation, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"]
    names = {a.get("name") for m in services.conversations.list_messages(conversation["id"]) for a in (m.get("attachments") or [])}
    assert {"ode.musicxml", "ode.abc", "ode.mid", "ode_pianoroll.png"} <= names
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert "Score 'Ode'" in tool_messages[0]["content"]
    assert "Key: D major" in tool_messages[1]["content"]
    second_request = fake.calls[-2]
    assert any("Score 'Ode'" in str(m.get("content")) for m in second_request)
