"""
create_score and the reading of vocal / choral scores (engine/tools/media/notation.py, engine/formats/notation/omr.py):

  - a choir from a JSON score: SATB on 2 staves with a piano reduction, every new format (MEI, Humdrum, NoteWorthy,
    LilyPond) written, readable again, never over an earlier output or a user's file;
  - source files in the new formats converted, a 4-part source laid out as a choir, an unknown layout refused;
  - inspect_file / summarize_document / the upload description on .mei / .krn / .capx / .nwctxt;
  - the LilyPond PDF: musicxml2ly by default (unchanged), CarlEgid's own .ly with notation.lilypond_source: carlegid;
  - optical music recognition: Audiveris missing (what to install), found in ~/.local/opt (an unpacked .deb), run in
    the sandbox runner (mocked: the command, the readable folder, the result with the check notice and the
    Audiveris .mxl), refused pages (resolution too low), too large inputs; a real Audiveris run on a page engraved by
    LilyPond here when both are installed;
  - tool selection by keyword (several languages), unrelated turns byte-identical;
  - a multi-turn ChatRunner turn: the model writes a choir score, then inspects it.
"""

from __future__ import annotations

import asyncio
import copy
import glob
import json
import os
import zipfile
from pathlib import Path

import pytest

from engine.formats.notation import read_scores
from tests.unit.formats.midi.test_midi_create_tool import make_context, selected
from tests.unit.formats.notation.test_vocal_formats import CAPX, CHOIR, KERN, LILYPOND, MEI5, NWC

AUDIVERIS = next(iter(sorted(glob.glob(os.path.expanduser("~/.local/opt/audiveris*/opt/audiveris/bin/Audiveris")),
                             reverse=True)), None)


def run(services, arguments, conversation_id="vocal"):
    from engine.tools.media.notation import CreateScoreTool

    context = make_context(services, conversation_id)
    return asyncio.run(CreateScoreTool().run(arguments, context)), context


def names(result) -> list[str]:
    return [Path(f).name for f in result.files]


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

def test_choir_from_json_in_every_new_format(services):
    raw = copy.deepcopy(CHOIR)
    result, context = run(services, {"score": raw, "layout": "satb-2", "piano_reduction": True, "filename": "hymn",
                                     "formats": ["musicxml", "abc", "mei", "kern", "nwctxt", "ly", "midi"]})
    assert result.ok, result.output
    assert names(result) == ["hymn.musicxml", "hymn.abc", "hymn.mei", "hymn.krn", "hymn.nwctxt", "hymn.ly", "hymn.mid",
                             "hymn_pianoroll.png"]
    assert "Voices: Soprano G4-D5; Alto D4-G4; Tenor A3-E4; Bass G2-G3" in result.output
    assert "Lyrics: Soprano 2 verses; Alto 1 verse" in result.output
    for path in result.files[:5]:
        [score] = read_scores(path) if not str(path).endswith(".abc") else read_scores(path)[:1]
        assert [p.name for p in score.parts][:2] == ["Soprano/Alto", "Tenor/Bass"], path
    ly = (context.workspace / "outputs" / "hymn.ly").read_text()
    assert "\\new ChoirStaff" in ly and "\\new PianoStaff" in ly
    # a later call never writes over these, nor over a file the user put there
    outputs = context.workspace / "outputs"
    (outputs / "hymn_2.krn").write_text("the user's own file")
    again, _ = run(services, {"score": raw, "filename": "hymn", "formats": ["kern"]})
    assert names(again) == ["hymn_3.krn", "hymn_3_pianoroll.png"]
    assert (outputs / "hymn_2.krn").read_text() == "the user's own file"
    assert (outputs / "hymn.krn").read_text() == result.files[3].read_text()


def test_new_format_sources_converted_and_laid_out(services, tmp_path):
    sources = {"ave.mei": MEI5, "chorale.krn": KERN, "round.nwctxt": NWC}
    for name, text in sources.items():
        (tmp_path / name).write_text(text)
    with zipfile.ZipFile(tmp_path / "kyrie.capx", "w") as archive:
        archive.writestr("score.xml", CAPX)
    for name in [*sources, "kyrie.capx"]:
        result, _ = run(services, {"source": str(tmp_path / name), "formats": ["musicxml"]})
        assert result.ok, (name, result.output)
        assert names(result)[0].endswith(".musicxml")
    # a 4-part choir source on 2 staves with a piano reduction
    from engine.formats.notation.convert import from_json
    from engine.formats.notation.mei import write_mei

    four = tmp_path / "four.mei"
    four.write_text(write_mei(from_json(copy.deepcopy(CHOIR))))
    result, _ = run(services, {"source": str(four), "layout": "satb-2", "piano_reduction": True,
                               "formats": ["musicxml"], "filename": "closed"})
    assert result.ok, result.output
    [score] = read_scores(result.files[0])
    assert [p.name for p in score.parts] == ["Soprano/Alto", "Tenor/Bass", "Piano (reduction)"]
    refused, _ = run(services, {"source": str(tmp_path / "ave.mei"), "layout": "satb-2"})
    assert not refused.ok and "no soprano / alto / tenor / bass" in refused.output
    unknown = tmp_path / "notes.txt"
    unknown.write_text("hello")
    result, _ = run(services, {"source": str(unknown)})
    assert not result.ok and "Humdrum" in result.output and "scanned page" in result.output


def test_lilypond_source_setting_off_by_default(services, monkeypatch):
    from engine.formats.common import programs as format_programs
    from engine.formats.notation import engrave

    calls = []

    def fake_run(command, work, *, timeout_s, readable=None, max_output_bytes=0):
        calls.append(command)
        if "--pdf" in command:
            calls.append(("ly", (Path(work) / "score.ly").read_text() if (Path(work) / "score.ly").exists() else ""))
            (Path(work) / "score.pdf").write_bytes(b"%PDF-1.4\n" + b"x" * 200)
        return "ok"

    monkeypatch.setattr(format_programs, "run_program", fake_run)
    monkeypatch.setattr(engrave, "find_engraver", lambda settings: ("lilypond", "/opt/lily/bin/lilypond"))
    monkeypatch.setattr(engrave, "_musicxml2ly", lambda program: "/opt/lily/bin/musicxml2ly")
    assert services.settings.notation.lilypond_source == "musicxml2ly"
    result, _ = run(services, {"score": copy.deepcopy(CHOIR), "formats": ["pdf"]})
    assert result.ok and calls[0][0] == "/opt/lily/bin/musicxml2ly"
    calls.clear()
    services.settings.notation.lilypond_source = "carlegid"
    result, _ = run(services, {"score": copy.deepcopy(CHOIR), "formats": ["pdf"]})
    assert result.ok and "PDF engraved by LilyPond." in result.output
    assert calls[0][0] == "/opt/lily/bin/lilypond" and "\\lyricmode" in calls[1][1]


@pytest.mark.skipif(LILYPOND is None, reason="LilyPond not installed here")
def test_real_lilypond_engraves_carlegids_own_source(services):
    services.settings.notation.engraver = "lilypond"
    services.settings.notation.lilypond = LILYPOND
    services.settings.notation.lilypond_source = "carlegid"
    result, _ = run(services, {"score": copy.deepcopy(CHOIR), "layout": "satb-2", "piano_reduction": True,
                               "formats": ["pdf"], "filename": "choir"})
    assert result.ok and "engraved by LilyPond" in result.output, result.output
    assert result.files[-1].read_bytes()[:4] == b"%PDF"


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def test_inspect_summarize_and_upload_new_formats(services, tmp_path):
    from engine.api.routes.files.files import describe_score_upload
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    files = {"ave.mei": MEI5, "chorale.krn": KERN, "round.nwctxt": NWC}
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    with zipfile.ZipFile(tmp_path / "kyrie.capx", "w") as archive:
        archive.writestr("score.xml", CAPX)
    expected = {"ave.mei": ["(MEI)", '"Ave" by Anon.', "Lyrics: Ave o et"],
                "chorale.krn": ["(Humdrum **kern)", "J. S. Bach", "Soprano (voice 1): range", "Lyrics: Gloria in ex", "m0: "],
                "round.nwctxt": ["(NoteWorthy Composer)", "Voices (range, tessitura", "  - Alto: range E4-F4"],
                "kyrie.capx": ["(Capella)", "Lyrics: Soprano 2 verses", "verse 2: Chri", "Layout: bracket"]}
    context = make_context(services)
    for name, texts in expected.items():
        for tool in (InspectFileTool(), SummarizeDocumentTool()):
            result = asyncio.run(tool.run({"path": str(tmp_path / name)}, context))
            assert result.ok, (name, result.output)
            for text in texts:
                assert text in result.output, (name, text, result.output)
    info = services.files.save_bytes("upload-vocal", "chorale.krn", KERN.encode())
    described = asyncio.run(describe_score_upload(services, info))
    assert described["description"].startswith("Humdrum **kern score, \"Chorale\", 2 parts (Soprano, Bass)")
    assert "with lyrics" in described["description"]


# --------------------------------------------------------------------------- #
# Optical music recognition
# --------------------------------------------------------------------------- #

def page(tmp_path, name="scan.png") -> Path:
    path = tmp_path / name
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 100)
    return path


def test_without_audiveris_the_tool_says_what_to_install(services, tmp_path, monkeypatch):
    from engine.formats.notation import omr

    monkeypatch.setattr(omr, "find_audiveris", lambda configured="": None)
    result, _ = run(services, {"source": str(page(tmp_path))})
    assert not result.ok and "needs Audiveris" in result.output and "notation.audiveris" in result.output


def test_audiveris_found_in_an_unpacked_deb(monkeypatch, tmp_path):
    from engine.formats.notation.omr import find_audiveris

    folder = tmp_path / ".local" / "opt" / "audiveris-5.11.0" / "opt" / "audiveris" / "bin"
    folder.mkdir(parents=True)
    (folder / "Audiveris").write_text("#!/bin/sh\n")
    (folder / "Audiveris").chmod(0o755)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setenv("CARLEGID_PROGRAM_AUTODETECT", "1")
    assert find_audiveris() == str(folder / "Audiveris")
    assert find_audiveris(str(folder / "Audiveris")) == str(folder / "Audiveris")
    assert find_audiveris("/nonexistent/Audiveris") is None
    monkeypatch.setenv("CARLEGID_PROGRAM_AUTODETECT", "0")          # the automatic detection off: only the PATH
    assert find_audiveris() is None


def _musicxml_bytes() -> bytes:
    from engine.formats.notation.convert import from_json
    from engine.formats.notation.musicxml import write_musicxml

    text = write_musicxml(from_json({"title": "", "tracks": [{"name": "Voice", "sequence": "C4:1 D4:1 E4:1 F4:1 G4:4"}]}))
    buffer = __import__("io").BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("page.xml", text)
    return buffer.getvalue()


def test_recognition_runs_audiveris_in_the_sandbox_runner(services, tmp_path, monkeypatch):
    from engine.formats.common import programs as format_programs
    from engine.formats.notation import omr

    calls = []

    def fake_run(command, work, *, timeout_s, readable=None, max_output_bytes=0):
        calls.append((command, readable, timeout_s))
        out = Path(command[command.index("-output") + 1])
        (out / "page.mxl").write_bytes(_musicxml_bytes())
        return "INFO export done"

    monkeypatch.setattr(format_programs, "run_program", fake_run)
    monkeypatch.setattr(omr, "find_audiveris", lambda configured="": "/opt/audiveris/bin/Audiveris")
    services.settings.midi.render_wav = False
    scan = page(tmp_path, "My Hymn.png")
    result, context = run(services, {"source": str(scan)})
    assert result.ok, result.output
    command, readable, timeout = calls[0]
    assert command[:5] == ["/opt/audiveris/bin/Audiveris", "-batch", "-export", "-output", command[4]]
    assert Path(command[5]).name == "page.png" and Path("/opt/audiveris") in readable and timeout == 600
    assert names(result) == ["My_Hymn.musicxml", "My_Hymn.abc", "My_Hymn.mid", "My_Hymn_pianoroll.png",
                             "My_Hymn_audiveris.mxl"]
    assert "recognition can contain errors" in result.output and "check the result against the original" in result.output
    assert "Recognised score:" in result.output and "m1: Voice: C4:1 D4:1 E4:1 F4:1" in result.output
    assert "MusicXML recognised by Audiveris" in result.output and scan.read_bytes()[:4] == b"\x89PNG"
    assert not Path(command[4]).parent.exists()                     # the temporary folder is removed
    # the PDF of the recognised score on request goes through the engraver as any other score
    services.settings.notation.engraver = "none"
    again, _ = run(services, {"source": str(scan), "formats": ["musicxml", "pdf"]})
    assert again.ok and names(again)[0] == "My_Hymn_2.musicxml" and "needs LilyPond or MuseScore" in again.output


def test_recognition_failures_are_explained(services, tmp_path, monkeypatch):
    from engine.formats.common import programs as format_programs
    from engine.formats.notation import omr

    def low_resolution(command, work, **kwargs):
        out = Path(command[command.index("-output") + 1])
        (out / "page.log").write_text("WARN With a too low interline value of 8 pixels ... try 300 DPI")
        raise format_programs.ConversionFailed("Audiveris failed (exit 1): Error in export")

    monkeypatch.setattr(format_programs, "run_program", low_resolution)
    monkeypatch.setattr(omr, "find_audiveris", lambda configured="": "/opt/audiveris/bin/Audiveris")
    result, _ = run(services, {"source": str(page(tmp_path))})
    assert not result.ok and "300 DPI" in result.output

    def nothing(command, work, **kwargs):
        return "INFO done"

    monkeypatch.setattr(format_programs, "run_program", nothing)
    result, _ = run(services, {"source": str(page(tmp_path))})
    assert not result.ok and "recognised no score" in result.output

    def slow(command, work, **kwargs):
        raise format_programs.ConversionFailed("Audiveris timed out after 600 s")

    monkeypatch.setattr(format_programs, "run_program", slow)
    result, _ = run(services, {"source": str(page(tmp_path))})
    assert not result.ok and "notation.omr_timeout_s" in result.output
    services.settings.notation.omr_max_file_mb = 1
    big = tmp_path / "big.pdf"
    big.write_bytes(b"%PDF" + b"x" * (2 * 1024 * 1024))
    result, _ = run(services, {"source": str(big)})
    assert not result.ok and "notation.omr_max_file_mb" in result.output


@pytest.mark.skipif(AUDIVERIS is None or LILYPOND is None, reason="Audiveris or LilyPond not installed here")
def test_real_audiveris_recognises_a_page_engraved_by_lilypond(services, tmp_path):
    import subprocess

    from engine.formats.notation.convert import from_json
    from engine.formats.notation.lilypond import write_lilypond

    melody = from_json({"title": "Test", "tracks": [{"name": "Voice", "instrument": "flute",
                                                     "sequence": "C4:1 D4:1 E4:1 F4:1 G4:2 G4:2 A4:1 A4:1 A4:1 A4:1 G4:4"}]})
    source = tmp_path / "melody.ly"
    source.write_text(write_lilypond(melody))
    subprocess.run([LILYPOND, "-s", "--png", "-dresolution=300", "-o", str(tmp_path / "melody"), str(source)],
                   check=True, timeout=240)
    services.settings.notation.audiveris = AUDIVERIS
    services.settings.midi.render_wav = False
    result, _ = run(services, {"source": str(tmp_path / "melody.png"), "formats": ["musicxml", "midi"]})
    assert result.ok, result.output
    [score] = read_scores(result.files[0])
    recognised = [n.pitches[0] for n in score.parts[0].notes]
    expected = [60, 62, 64, 65, 67, 67, 69, 69, 69, 69, 67]
    matching = sum(1 for a, b in zip(recognised, expected) if a == b)
    assert matching >= 0.8 * len(expected), recognised
    assert "check the result against the original" in result.output


# --------------------------------------------------------------------------- #
# Tool selection
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text", ["the choir sang beautifully yesterday", "what's the weather tomorrow?",
                                  "scrivi una poesia sul mare", "compose a song with lyrics about summer",
                                  "my capella trip to rome", "the kernel panicked again"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.tools.framework.registry import ToolRegistry, default_tools

    with_tool = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name != "create_score"]), text, "c1")
    assert "create_score" not in [t.name for t in with_tool]
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["convert this .mei file", "open chorale.krn", "read the Humdrum file",
                                  "convert kyrie.capx to MusicXML", "apri il file round.nwctxt",
                                  "write a SATB arrangement of this hymn", "make a choir score with a piano reduction",
                                  "scrivi una partitura corale", "Chorpartitur für vierstimmigen Chor",
                                  "recognise this scanned sheet music with OMR", "run Audiveris on this photo",
                                  "riconosci lo spartito di questa foto", "write a lead sheet with chord symbols"])
def test_vocal_requests_get_the_tool(text):
    from engine.tools.framework.registry import ToolRegistry

    names_selected = [t.name for t in selected(ToolRegistry(), text)]
    assert "create_score" in names_selected and "inspect_file" in names_selected, names_selected


# --------------------------------------------------------------------------- #
# Multi-turn through the ChatRunner
# --------------------------------------------------------------------------- #

def test_chat_turns_where_the_model_writes_and_reads_a_choir_score(services, tmp_path):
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
        fake.scripts = [call("create_score", score=copy.deepcopy(CHOIR), layout="satb-2", filename="hymn",
                             formats=["musicxml", "mei", "ly"]),
                        {"message": {"content": "Here is the hymn for choir on two staves."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                               language="en",
                                                               message="Write this hymn for SATB choir on two staves")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        mei = next(a for m in services.conversations.list_messages(conversation["id"])
                   for a in (m.get("attachments") or []) if a.get("name") == "hymn.mei")
        fake.scripts = [call("inspect_file", path=mei["path"]),
                        {"message": {"content": "The sopranos go up to D5."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                                language="en",
                                                                message="How high do the sopranos sing?")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second

    conversation, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"]
    attachments = {a.get("name") for m in services.conversations.list_messages(conversation["id"])
                   for a in (m.get("attachments") or [])}
    assert {"hymn.musicxml", "hymn.mei", "hymn.ly", "hymn_pianoroll.png"} <= attachments
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert "Voices: Soprano G4-D5" in tool_messages[0]["content"]
    assert "(MEI)" in tool_messages[1]["content"] and "  - Soprano: range G4-D5" in tool_messages[1]["content"]
    assert any("Voices: Soprano G4-D5" in str(m.get("content")) for m in fake.calls[-2])
