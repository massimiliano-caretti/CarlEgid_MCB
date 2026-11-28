"""
I48 ChordPro (engine/formats/musician_files: chords, chordpro, chord_diagrams, songbook; engine/tools/media/musician_files.py):

  - chord symbols: parsing, pitch classes, transposition spelled for the key, fingerings (method-book shapes, the
    search for any chord / tuning, barres only when needed);
  - ChordPro: directives, sections, comments, {define}, {transpose}, {new_song}; written back; chords-over-lyrics
    text both ways; transposition, capo kept-sound, to_key;
  - chord diagram PNG; the songbook LaTeX escapes every song text; the Pillow PDF fallback;
  - create_chord_sheet: ChordPro / txt / PDF (LuaLaTeX when installed, else Pillow) / PNG in the outputs folder,
    never overwriting; readable errors; the create_document policy;
  - inspect_file / summarize_document / the upload description (musicfiles.describe_attachments, off = none) and
    the knowledge extractor;
  - tool selection: keyword only, unrelated turns byte-identical; a multi-turn ChatRunner turn.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import pytest

SONG = """{title: Amazing Grace}
{artist: John Newton}
{key: G}
{capo: 2}
{define: G base-fret 1 frets 3 2 0 0 3 3}
# a hidden comment
{start_of_verse: Verse 1}
A[G]mazing [G7]grace, how [C]sweet the [G]sound
That [G]saved a [Em]wretch like [D]me
{end_of_verse}
{soc}
[C]I once was [G]lost {but} \\now am [D7]found $5 & 100%
{eoc}
{chorus}
{c: Slowly}
{sot}
e|--0--|
{eot}
"""


def make_context(services, conversation_id="chords"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def run_tool(services, arguments, conversation_id="chords"):
    from engine.tools.media.musician_files import CreateChordSheetTool

    context = make_context(services, conversation_id)
    return asyncio.run(CreateChordSheetTool().run(arguments, context)), context


# --------------------------------------------------------------------------- #
# Chords
# --------------------------------------------------------------------------- #

def test_chord_parsing_and_transposition():
    from engine.formats.musician_files.chords import interval_between, parse_chord, transpose_chord, transpose_key

    assert parse_chord("F#m7b5").pitch_classes == (6, 9, 0, 4)
    assert parse_chord("C/E").bass == 4 and parse_chord("C/E").name() == "C/E"
    for text in ("N.C.", "%", "Hello", "", "x"):
        assert parse_chord(text) is None, text
    assert transpose_chord("G", 2) == "A" and transpose_chord("F#m7/C#", 2) == "G#m7/D#"
    assert transpose_chord("C", 3) == "Eb" and transpose_chord("C", 3, flats=False) == "D#"
    assert transpose_chord("N.C.", 3) == "N.C."
    assert transpose_key("G", 3) == ("Bb", True) and transpose_key("Am", 3) == ("Cm", True)
    assert transpose_key("E", 2)[0] == "F#"
    assert interval_between("G", "A") == 2 and interval_between("G", "E") == -3


def test_fingerings():
    from engine.formats.musician_files.chords import TUNINGS, find_fingering, fingering_for, parse_chord

    assert fingering_for("C").frets == (-1, 3, 2, 0, 1, 0) and fingering_for("C").source == "table"
    assert fingering_for("D").barre == 0                       # three fingers: no barre
    assert fingering_for("F").barre == 1 and fingering_for("Bm").barre == 2
    searched = fingering_for("Ebmaj7")
    assert searched.source == "searched"
    tuning = TUNINGS["guitar"]
    sounding = {(tuning[i] + f) % 12 for i, f in enumerate(searched.frets) if f >= 0}
    assert sounding <= set(parse_chord("Ebmaj7").pitch_classes) and {3, 7, 2} <= sounding
    lowest = min(tuning[i] + f for i, f in enumerate(fingering_for("C/E").frets) if f >= 0)
    assert lowest % 12 == 4                                    # the slash bass is the lowest note
    assert fingering_for("C", "ukulele").frets == (0, 0, 0, 3)
    assert find_fingering(parse_chord("C#"), TUNINGS["ukulele"]).frets == (1, 1, 1, 4)
    assert fingering_for("Gx", defined={"Gx": searched}) is searched


# --------------------------------------------------------------------------- #
# ChordPro
# --------------------------------------------------------------------------- #

def test_parse_write_and_text_round_trip():
    from engine.formats.musician_files.chordpro import (
        describe_song, from_chords_over_lyrics, parse_songbook, to_text, write_song,
    )

    song = parse_songbook(SONG)[0]
    assert song.title == "Amazing Grace" and song.capo == 2 and song.first("artist") == "John Newton"
    assert [s.kind for s in song.sections if s.kind] == ["verse", "chorus", "tab"]
    assert song.chords() == ["G", "G7", "C", "Em", "D", "D7"]
    assert song.defines["G"].frets == (3, 2, 0, 0, 3, 3)
    text = describe_song(song)
    assert "capo 2 (sounds in A)" in text and "Verse 1" in text and "the chorus repeated 1 time(s)" in text
    written = write_song(song)
    assert "{start_of_verse: Verse 1}" in written and "A[G]mazing [G7]grace" in written and "a hidden comment" not in written
    assert write_song(parse_songbook(written)[0]) == written                 # stable
    plain = to_text(song)
    assert " G      G7         C         G\nAmazing grace, how sweet the sound" in plain
    back = from_chords_over_lyrics(plain, "Again")
    assert back.chords()[:5] == ["G", "G7", "C", "Em", "D"]
    assert any("Amazing" in line.lyric for s in back.sections for line in s.lines)


def test_several_songs_transpose_directive_and_old_define():
    from engine.formats.musician_files.chordpro import parse_songbook

    songs = parse_songbook("{t: One}\n[C]la\n{ns}\n{t: Two}\n{transpose: 2}\n[C]la [G]li\n{define: Am 1 x 0 2 2 1 0}\n")
    assert [s.title for s in songs] == ["One", "Two"]
    assert songs[1].chords() == ["D", "A"] and any("transpose" in w for w in songs[1].warnings)
    assert songs[1].defines["Am"].frets == (-1, 0, 2, 2, 1, 0)


def test_transpose_capo_and_key():
    from engine.formats.musician_files.chordpro import parse_songbook, set_capo, sounding_key, to_key, transpose

    song = parse_songbook(SONG)[0]
    up = transpose(song, 3)
    assert up.chords()[:3] == ["Bb", "Bb7", "Eb"] and up.first("key") == "Bb" and up.capo == 2
    assert not up.defines and any("dropped" in w for w in up.warnings)
    assert song.chords()[0] == "G"                                         # the original is untouched
    open_chords = set_capo(song, 0)
    assert open_chords.capo == 0 and open_chords.first("key") == "A" and open_chords.chords()[0] == "A"
    assert sounding_key(open_chords) == sounding_key(song) == "A"          # the same sound
    capo5 = set_capo(song, 5)
    assert capo5.capo == 5 and sounding_key(capo5) == "A" and capo5.chords()[0] == "E"
    in_c = to_key(song, "C")
    assert sounding_key(in_c) == "C" and in_c.capo == 2


# --------------------------------------------------------------------------- #
# Diagrams and the songbook
# --------------------------------------------------------------------------- #

def test_diagrams_and_songbook_sources(tmp_path):
    from PIL import Image

    from engine.formats.musician_files.chord_diagrams import draw_diagrams
    from engine.formats.musician_files.chordpro import parse_songbook
    from engine.formats.musician_files.chords import fingering_for
    from engine.formats.musician_files.songbook import latex_source, pillow_pdf

    song = parse_songbook(SONG)[0]
    png = draw_diagrams([(c, fingering_for(c)) for c in song.chords()] + [("H?", None)], tmp_path / "d.png")
    with Image.open(png) as image:
        assert image.width > 300 and image.height > 100
    source = latex_source([song, song], [png, None], "DejaVu Serif", "Book")
    assert r"\tableofcontents" in source and source.count(r"\clearpage") >= 2
    assert r"\{but\} \textbackslash{}now" in source and r"\$5 \& 100\%" in source     # song text escaped
    assert r"\ch{G}{mazing}" in source and "{d.png}" in source
    pdf = pillow_pdf([song], [png], tmp_path / "book.pdf")
    assert pdf.read_bytes()[:5] == b"%PDF-"


# --------------------------------------------------------------------------- #
# The tool
# --------------------------------------------------------------------------- #

def test_create_chord_sheet_from_text_all_formats(services):
    services.settings.musicfiles.songbook_engine = "pillow"            # fast and independent of TeX here
    result, context = run_tool(services, {"text": SONG, "transpose": 2, "formats": ["chordpro", "txt", "pdf", "png"]})
    assert result.ok, result.output
    names = sorted(Path(f).name for f in result.files)
    assert names == ["Amazing_Grace.cho", "Amazing_Grace.pdf", "Amazing_Grace.txt", "Amazing_Grace_chords.png"]
    cho = (context.workspace / "outputs" / "Amazing_Grace.cho").read_text()
    assert "{key: A}" in cho and "A[A]mazing" in cho
    assert "Pillow" in result.output
    again, _ = run_tool(services, {"text": SONG, "formats": ["chordpro"]})
    assert [Path(f).name for f in again.files] == ["Amazing_Grace_2.cho"]          # never overwritten


@pytest.mark.skipif(shutil.which("lualatex") is None, reason="LuaLaTeX not installed")
def test_songbook_pdf_through_lualatex(services, tmp_path):
    first, second = tmp_path / "one.cho", tmp_path / "two.chopro"
    first.write_text(SONG)
    second.write_text("{title: Second}\n[Am]Hello [F]there [C]friend [G]now\n")
    result, context = run_tool(services, {"sources": [str(first), str(second)], "title": "My songs", "formats": ["pdf"]})
    assert result.ok, result.output
    assert "LuaLaTeX" in result.output
    pdf = [Path(f) for f in result.files if str(f).endswith(".pdf")][0]
    assert pdf.name == "My_songs.pdf" and pdf.read_bytes()[:5] == b"%PDF-"
    assert not (context.workspace / "scripts" / "My_songs_songbook").exists()       # build folder removed
    assert not (context.workspace / "outputs" / "My_songs_chords.png").exists()     # only asked: pdf


@pytest.mark.parametrize("arguments, expected", [
    ({}, "give a ChordPro file"), ({"text": SONG, "formats": ["docx"]}, "unknown formats docx"),
    ({"text": SONG, "key": "H#"}, "is not a key"), ({"source": "/no/such.cho"}, "file not found"),
    ({"text": SONG, "instrument": "harp"}, "unknown instrument"),
    ({"text": "just words\nand more words"}, "no chord lines found"),
])
def test_errors_are_readable(services, arguments, expected):
    result, _ = run_tool(services, arguments)
    assert not result.ok and expected in result.output, result.output


def test_registered_with_the_document_policy(services):
    for name in ("create_chord_sheet", "convert_tablature", "create_daw_project"):
        tool = services.tools.get(name)
        assert tool is not None and tool.group == "documents"
        assert services.permissions.policy_for(name) == services.permissions.policy_for("create_document") == "auto"


# --------------------------------------------------------------------------- #
# Reading: inspect_file, summarize_document, uploads, knowledge
# --------------------------------------------------------------------------- #

def test_inspect_and_summarize_describe_chordpro(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    path = tmp_path / "grace.cho"
    path.write_text(SONG)
    context = make_context(services)
    for tool in (InspectFileTool(), SummarizeDocumentTool()):
        result = asyncio.run(tool.run({"path": str(path)}, context))
        assert result.ok, result.output
        for expected in ("ChordPro chord sheet grace.cho", '"Amazing Grace" by John Newton', "capo 2 (sounds in A)",
                         "Chords (6 different", "Chord diagrams:"):
            assert expected in result.output, (tool.name, expected)
        assert [Path(f).name for f in result.files] == ["grace_chords.png"]


def test_inspect_never_replaces_a_different_file_and_the_build_never_touches_user_folders(services, tmp_path):
    from engine.tools.media.musician_files import inspect_music_file

    path = tmp_path / "grace.cho"
    path.write_text(SONG)
    context = make_context(services)
    outputs = context.workspace / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    (outputs / "grace_chords.png").write_bytes(b"the user's own picture")
    result = asyncio.run(inspect_music_file(path, context))
    assert result.ok and (outputs / "grace_chords.png").read_bytes() == b"the user's own picture"
    assert [Path(f).name for f in result.files] == ["grace_chords_2.png"]
    services.settings.musicfiles.songbook_engine = "pillow"
    mine = context.workspace / "scripts" / "Amazing_Grace_songbook"
    mine.mkdir(parents=True)
    (mine / "notes.txt").write_text("keep me")
    done, _ = run_tool(services, {"text": SONG, "formats": ["pdf"]})
    assert done.ok and (mine / "notes.txt").read_text() == "keep me"


def test_uploaded_chordpro_gets_a_description(services):
    from engine.api.routes.files.files import describe_musicfile_upload, upload_describers

    assert upload_describers()[-1] is describe_musicfile_upload
    info = services.files.save_bytes("upload-cho", "grace.cho", SONG.encode())
    described = asyncio.run(describe_musicfile_upload(services, info))
    assert described["description"] == ('ChordPro chord sheet, "Amazing Grace" by John Newton, key G, capo 2, '
                                        "6 chords (G G7 C Em D D7), 3 sections")
    other = services.files.save_bytes("upload-cho", "notes.txt", b"plain")
    assert asyncio.run(describe_musicfile_upload(services, other))["description"] is None
    services.settings.musicfiles.describe_attachments = False
    again = services.files.save_bytes("upload-cho", "grace2.cho", SONG.encode())
    assert asyncio.run(describe_musicfile_upload(services, again))["description"] is None


def test_knowledge_extractor_reads_chordpro(tmp_path):
    from engine.knowledge.loaders.documents import extractor_for, load_document_full

    path = tmp_path / "grace.chordpro"
    path.write_text(SONG)
    assert extractor_for(path).name == "chordpro"
    document = load_document_full(path)
    assert document.title == "Amazing Grace" and "Amazing grace, how sweet the sound" in document.sections[0].text


# --------------------------------------------------------------------------- #
# Tool selection and a chat turn
# --------------------------------------------------------------------------- #

class SameVector:
    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text, conversation_id=None):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(registry, SameVector(), "embed-model")
    return asyncio.run(selector.select(text, computer_access=True, conversation_id=conversation_id))


NEW_TOOLS = ("create_chord_sheet", "convert_tablature", "create_daw_project")


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?",
                                  "summarize this pdf report", "fix the failing test in parser.py",
                                  "open a new browser tab", "the grim weather", "hydrogen fuel cells"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.agents.tool_choice.tool_selector import CORE_TOOLS
    from engine.tools.framework.registry import ToolRegistry, default_tools

    with_tools = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name not in NEW_TOOLS]), text, "c1")
    for name in NEW_TOOLS:
        assert name not in CORE_TOOLS and name not in [t.name for t in with_tools]
    assert json.dumps([t.schema() for t in with_tools]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text, tool", [
    ("transpose this chordpro song to G", "create_chord_sheet"), ("fammi un canzoniere in PDF", "create_chord_sheet"),
    ("trasporta gli accordi di questa canzone", "create_chord_sheet"), ("metti il capotasto al secondo tasto", "create_chord_sheet"),
    ("make a songbook", "create_chord_sheet"), ("open song.cho", "create_chord_sheet"),
    ("convert this Guitar Pro file to MusicXML", "convert_tablature"), ("leggi riff.gp5", "convert_tablature"),
    ("scrivi la tablatura per chitarra", "convert_tablature"), ("guitar tab of this riff", "convert_tablature"),
    ("open my Reaper project", "create_daw_project"), ("analizza questo progetto audacity", "create_daw_project"),
    ("crea un progetto LMMS", "create_daw_project"), ("what plugins does set.als use", "create_daw_project"),
])
def test_requests_get_the_tool(text, tool):
    from engine.tools.framework.registry import ToolRegistry

    names = [t.name for t in selected(ToolRegistry(), text)]
    assert tool in names and "inspect_file" in names


def test_chat_turn_where_the_model_transposes_a_song(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    services.settings.musicfiles.songbook_engine = "pillow"
    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("create_chord_sheet"), services.tools.get("inspect_file")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("create_chord_sheet", text=SONG, key="C", formats=["chordpro"]),
                        {"message": {"content": "Here it is in C."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                               language="en", message="Put this song in C")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        cho = next(a for m in services.conversations.list_messages(conversation["id"])
                   for a in (m.get("attachments") or []) if a.get("name") == "Amazing_Grace.cho")
        fake.scripts = [call("inspect_file", path=cho["path"]),
                        {"message": {"content": "It now sounds in C with capo 2."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                                language="en", message="Check it")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second

    conversation, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"]
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert "ChordPro chord sheet" in tool_messages[0]["content"]
    assert "key Bb, capo 2 (sounds in C)" in tool_messages[1]["content"]


def test_settings_defaults():
    from engine.core.settings import MusicFilesSettings, get_settings

    defaults = MusicFilesSettings()
    assert (defaults.describe_attachments, defaults.chord_instrument, defaults.songbook_engine, defaults.tab_staff) == (
        True, "guitar", "auto", "both")
    assert get_settings().musicfiles.max_file_mb >= 1
