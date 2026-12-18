"""
create_midi and the reading of MIDI files (engine/tools/media/midi.py, engine/api/routes/files/files.py):

  - the tool writes the .mid, a piano-roll PNG and a WAV into the chat's outputs folder, reports the tracks and says
    honestly that the WAV is a simple built-in synthesizer; invalid scores fail with readable errors; it has the
    create_document permission policy; the description lets a model write a melody, chords and a drum groove;
  - inspect_file and summarize_document describe a .mid (tracks, instruments, tempo, notes in bar:beat) with a piano
    roll attached; an uploaded MIDI file gets a one-line description (midi.describe_attachments, off = none);
  - tool selection: offered by keyword only (several languages), so the tools of an unrelated turn are
    byte-identical with and without it; French "à midi" (noon) does not trigger it;
  - a multi-turn ChatRunner turn where a scripted model creates a melody, then inspects it;
  - GET /api/files/{id}/midi.wav: the owner gets a WAV, another user and a guest get 404, a non-MIDI file 400, a
    broken MIDI file 400;
  - the web chat: a .mid attachment is a download plus "Play" (the server rendering, played in an audio element),
    a .wav stays an audio player.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from engine.formats.midi import analysis, smf

MELODY = {"title": "Ode", "tempo": 96, "time_signature": "4/4", "key": "C major", "tracks": [
    {"name": "Melody", "instrument": "flute", "sequence": "E4:1 E4:1 F4:1 G4:1 G4:1 F4:1 E4:1 D4:1 C4:1 C4:1 D4:1 E4:1 E4:1.5 D4:0.5 D4:2"},
    {"name": "Chords", "instrument": "piano", "velocity": 70, "notes": [
        {"chord": "C", "start": 0, "duration": 4}, {"chord": "G", "start": 4, "duration": 4},
        {"chord": "C", "start": 8, "duration": 4}, {"chord": "G7", "start": 12, "duration": 4}]},
    {"name": "Drums", "instrument": "drums", "notes": [{"pattern": "beat", "repeat": 4}]},
], "patterns": {"beat": [{"pitch": "kick", "start": 0}, {"pitch": "snare", "start": 1}, {"pitch": "kick", "start": 2},
                         {"pitch": "snare", "start": 3}] + [{"pitch": "hihat", "start": i / 2, "duration": 0.5} for i in range(8)]}}


def make_context(services, conversation_id="midi"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def run_tool(services, arguments, conversation_id="midi"):
    from engine.tools.media.midi import CreateMidiTool

    context = make_context(services, conversation_id)
    return asyncio.run(CreateMidiTool().run(arguments, context)), context


# --------------------------------------------------------------------------- #
# The tool
# --------------------------------------------------------------------------- #

def test_create_midi_writes_mid_piano_roll_and_wav(services):
    services.settings.midi.sample_rate = 8000
    result, context = run_tool(services, {"score": MELODY, "filename": "ode"})
    assert result.ok, result.output
    names = [Path(f).name for f in result.files]
    assert names == ["ode.mid", "ode_pianoroll.png", "ode.wav"]
    assert all(Path(f).parent == context.workspace / "outputs" for f in result.files)
    midi = smf.read_midi(result.files[0])
    assert [t.name for t in midi.tracks] == ["Ode", "Melody", "Chords", "Drums"]
    assert len([n for n in analysis.extract_notes(midi) if n.drums]) == 48
    assert "3 tracks, 4/4, 96 bpm, 16 beats = 10.0 s" in result.output
    assert "Drums = drums (channel 10)" in result.output and "Melody = Flute on channel 1" in result.output
    assert "simple built-in synthesizer" in result.output and "SoundFont" in result.output
    with wave.open(str(result.files[2])) as handle:
        assert 10.0 <= handle.getnframes() / handle.getframerate() <= 11.3
    # A string score (some models send JSON as text) works; wav=false skips the rendering
    again, _ = run_tool(services, {"score": json.dumps(MELODY), "filename": "ode2", "wav": False})
    assert again.ok and [Path(f).suffix for f in again.files] == [".mid", ".png"]


def test_invalid_scores_fail_with_readable_errors(services):
    result, _ = run_tool(services, {"score": {"tracks": [{"instrument": "piano", "notes": [
        {"pitch": "C4", "start": 0, "duration": 2}, {"pitch": "C4", "start": 1, "duration": 1}, {"pitch": "Z9", "start": 2}]}]}})
    assert not result.ok and "score not valid" in result.output
    assert "two C4 notes overlap" in result.output and "'Z9' is not a note name" in result.output
    services.settings.midi.max_seconds = 5
    result, _ = run_tool(services, {"score": MELODY})
    assert not result.ok and "more than the limit of 5 s" in result.output
    result, _ = run_tool(services, {"score": "not json"})
    assert not result.ok


def test_registered_with_the_document_policy_and_described_for_small_models(services):
    tool = services.tools.get("create_midi")
    assert tool is not None and tool.group == "documents"
    assert services.permissions.policy_for("create_midi") == services.permissions.policy_for("create_document") == "auto"
    text = tool.description
    for expected in ("\"sequence\"", "\"chord\"", "\"pattern\"", "\"repeat\"", "drums", "kick", "snare", "hihat",
                     "Chord progression", "Drum groove", "Melody", "simple built-in synth", "SoundFont", "quarter notes"):
        assert expected in text, expected
    assert "create_midi" in tool.permission_summary({"score": MELODY})


# --------------------------------------------------------------------------- #
# Reading: inspect_file, summarize_document, attachments
# --------------------------------------------------------------------------- #

def write_song(tmp_path) -> Path:
    from engine.formats.midi.score import parse_score, score_to_midi

    return smf.write_midi(score_to_midi(parse_score(MELODY)), tmp_path / "ode.mid")


def test_inspect_file_and_summarize_document_describe_midi(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    path = write_song(tmp_path)
    context = make_context(services)
    for tool in (InspectFileTool(), SummarizeDocumentTool()):
        result = asyncio.run(tool.run({"path": str(path)}, context))
        assert result.ok, result.output
        for expected in ("MIDI file ode.mid: format 1", "Tempo: 96.0 bpm", "Time signature: 4/4", "Key signature: C major",
                         "Flute", "Drums (channel 10)", "Note listing", "1:1  E4  1  v90", "C3+E3+G3"):
            assert expected in result.output, (tool.name, expected)
        assert [Path(f).name for f in result.files] == ["ode_pianoroll.png"]
    broken = tmp_path / "broken.mid"
    broken.write_bytes(b"MThd\x00\x00\x00\x06\x00\x09\x00\x01\x00\x60")
    result = asyncio.run(InspectFileTool().run({"path": str(broken)}, context))
    assert not result.ok and "MIDI file not read" in result.output and "unknown MIDI format" in result.output


def test_inspect_file_reads_a_midi_inside_a_zip(services, tmp_path):
    import zipfile

    from engine.tools.files.inspect import InspectFileTool

    archive = tmp_path / "songs.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.write(write_song(tmp_path), "songs/ode.mid")
    result = asyncio.run(InspectFileTool().run({"path": str(archive)}, make_context(services)))
    assert "--- songs/ode.mid ---" in result.output and "MIDI file ode.mid: format 1" in result.output


def test_uploaded_midi_gets_a_description(services, tmp_path):
    from engine.api.routes.files.files import describe_midi_upload

    data = write_song(tmp_path).read_bytes()
    info = services.files.save_bytes("upload-midi", "ode.mid", data)
    assert info["mime"] == "audio/midi"
    described = asyncio.run(describe_midi_upload(services, info))
    assert described["description"].startswith("MIDI file (format 1): 4 tracks, 10.0 s long, 96 bpm, 76 notes")    # 15 melody + 13 chord + 48 drum
    other = services.files.save_bytes("upload-midi", "notes.txt", b"plain")
    assert asyncio.run(describe_midi_upload(services, other))["description"] is None
    broken = services.files.save_bytes("upload-midi", "broken.mid", b"junk")
    assert asyncio.run(describe_midi_upload(services, broken))["description"] is None
    services.settings.midi.describe_attachments = False
    again = services.files.save_bytes("upload-midi", "ode2.mid", data)
    assert asyncio.run(describe_midi_upload(services, again))["description"] is None


# --------------------------------------------------------------------------- #
# Tool selection: keyword only, unrelated prompts byte-identical
# --------------------------------------------------------------------------- #

class SameVector:
    """Every text gets the same embedding: every tool scores 1.0, the strongest possible semantic pull."""

    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text, conversation_id=None):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(registry, SameVector(), "embed-model")
    return asyncio.run(selector.select(text, computer_access=True, conversation_id=conversation_id))


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?", "summarize this pdf report",
                                  "on se voit à midi pour déjeuner ?", "compose a song with lyrics about summer"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.agents.tool_choice.tool_selector import CORE_TOOLS
    from engine.tools.framework.registry import ToolRegistry, default_tools

    assert "create_midi" not in CORE_TOOLS
    with_tool = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name != "create_midi"]), text, "c1")
    assert "create_midi" not in [t.name for t in with_tool]
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["Voglio un file MIDI con una melodia", "crea uno spartito midi per pianoforte",
                                  "componi una melodia triste", "fammi un brano midi", "read song.mid and tell me the key",
                                  "write a chord progression in A minor", "make a simple drum groove",
                                  "écris une mélodie au piano", "crea una melodía", "eine Akkordfolge in C-Dur",
                                  "напиши мелодию", "写一段旋律", "analyse this karaoke.kar"])
def test_music_requests_get_the_tool(text):
    from engine.tools.framework.registry import ToolRegistry

    names = [t.name for t in selected(ToolRegistry(), text)]
    assert "create_midi" in names and "inspect_file" in names


# --------------------------------------------------------------------------- #
# Multi-turn through the ChatRunner
# --------------------------------------------------------------------------- #

def test_chat_turn_where_the_model_writes_a_melody(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    services.settings.midi.sample_rate = 8000
    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("create_midi"), services.tools.get("inspect_file")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("create_midi", score=MELODY, filename="ode"),
                        {"message": {"content": "Here is your melody (MIDI, piano roll and a WAV made by a simple synth)."},
                         "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL, language="en",
                                                               message="Write a short melody with chords and drums as a MIDI file")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        mid = next(a for m in services.conversations.list_messages(conversation["id"]) for a in (m.get("attachments") or [])
                   if a.get("name") == "ode.mid")
        fake.scripts = [call("inspect_file", path=mid["path"]), {"message": {"content": "It is in C major."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL, language="en",
                                                                message="Which key is it in?")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second

    conversation, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"]
    attachments = [a for m in services.conversations.list_messages(conversation["id"]) for a in (m.get("attachments") or [])]
    kinds = {a.get("name"): a.get("kind") for a in attachments}
    assert kinds.get("ode.wav") == "audio" and kinds.get("ode_pianoroll.png") == "image" and "ode.mid" in kinds
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert "MIDI 'Ode': 3 tracks" in tool_messages[0]["content"]
    assert "Key signature: C major" in tool_messages[1]["content"]
    # the second turn's request carries the first turn's tool result unchanged (earlier messages are never edited)
    second_request = fake.calls[-2]
    assert any("MIDI 'Ode': 3 tracks" in str(m.get("content")) for m in second_request)


# --------------------------------------------------------------------------- #
# The rendering route: per user
# --------------------------------------------------------------------------- #

@pytest.fixture()
def client(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def register(client, username):
    response = client.post("/api/auth/register", json={"username": username, "password": "segreta123-test-passphrase", "display_name": username})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def upload(client, headers, chat_id, name, data):
    response = client.post("/api/files/upload", data={"conversation_id": chat_id}, files={"file": (name, data)}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_midi_wav_route_serves_the_owner_only(client, isolated_settings, tmp_path):
    isolated_settings.midi.sample_rate = 8000
    owner = register(client, "anna")
    other = register(client, "bruno")
    chat = client.post("/api/conversations", json={}, headers=owner).json()
    info = upload(client, owner, chat["id"], "ode.mid", write_song(tmp_path).read_bytes())
    assert info["description"].startswith("MIDI file (format 1)")

    response = client.get(f"/api/files/{info['id']}/midi.wav", headers=owner)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "audio/wav" and response.content[:4] == b"RIFF"
    assert response.headers["x-content-type-options"] == "nosniff"
    # cached: the second request serves the same rendering
    assert client.get(f"/api/files/{info['id']}/midi.wav", headers=owner).content == response.content

    # Another user, a guest: 404 (nothing revealed); the owner still reaches it
    assert client.get(f"/api/files/{info['id']}/midi.wav", headers=other).status_code == 404
    assert client.get(f"/api/files/{info['id']}/midi.wav").status_code == 404
    assert client.get(f"/api/files/{info['id']}/midi.wav", headers=owner).status_code == 200
    assert client.get("/api/files/ffffffffffffffffffffffffffffffff/midi.wav", headers=owner).status_code == 404

    text = upload(client, owner, chat["id"], "notes.txt", b"hello")
    assert client.get(f"/api/files/{text['id']}/midi.wav", headers=owner).status_code == 400
    broken = upload(client, owner, chat["id"], "broken.mid", b"MThd junk")
    response = client.get(f"/api/files/{broken['id']}/midi.wav", headers=owner)
    assert response.status_code == 400 and "MIDI" in response.text


# --------------------------------------------------------------------------- #
# The web chat
# --------------------------------------------------------------------------- #

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
JS = Path(__file__).resolve().parents[4] / "interface" / "js"


@needs_node
def test_turn_views_syntax():
    result = subprocess.run(["node", "--check", str(JS / "components" / "turn_views.js")], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@needs_node
def test_chat_shows_midi_as_download_and_play():
    from tests.unit.formats.mesh3d.test_viewer3d_interface import run_node

    out = run_node("""
const { renderAttachment } = await import("__JS__/components/turn_views.js");
const { isMidiFileName } = await import("__JS__/components/audio_attachment.js");
const asked = [];
const client = {
  fileUrl: (info, download) => `${info.url}${download ? "?download=true" : ""}`,
  request: async (path) => { asked.push(path); return { blob: async () => new Blob([new Uint8Array([82, 73, 70, 70])], { type: "audio/wav" }) }; },
};
const midi = renderAttachment({ id: "m1", kind: "audio", name: "song.mid", url: "/api/files/m1", path: "/x/song.mid" }, client, () => {}, () => {});
const before = midi.querySelectorAll("audio").length;
const link = midi.querySelector("a");
buttonWithText(midi, "Play").click();
await new Promise((resolve) => setTimeout(resolve, 20));
const after = midi.querySelectorAll("audio").length;
const wav = renderAttachment({ id: "w1", kind: "audio", name: "song.wav", url: "/api/files/w1" }, client, () => {}, () => {});
console.log(JSON.stringify({ asked, before, after, href: link.getAttribute("href"), download: link.getAttribute("download"),
  wavAudio: wav.querySelectorAll("audio").length, names: ["a.MID", "b.kar", "c.midi", "d.wav"].map(isMidiFileName) }));
""", with_dom=True)
    assert out["asked"] == ["/api/files/m1/midi.wav"]
    assert out["before"] == 0 and out["after"] == 1
    assert out["href"] == "/api/files/m1?download=true" and out["download"] == "song.mid"
    assert out["wavAudio"] == 1 and out["names"] == [True, True, True, False]


def test_length_s_loops_every_track_to_the_requested_duration():
    from engine.formats.midi.score import parse_score

    score = parse_score({"tempo": 120, "length_s": 210, "tracks": [
        {"instrument": "piano", "sequence": "C4:1 E4:1 G4:1 C5:1 A3:2 F3:2"},
        {"instrument": "drums", "notes": [{"pitch": "kick", "start": 0, "duration": 0.5}]}]})
    assert abs(score.seconds_at(score.end_beat) - 210) < 0.6
    assert len(score.tracks[0].notes) == 6 * 53 - 2     # 2 bars per copy, 420 beats = 52.5 copies, the last cut
    assert score.tracks[1].notes[-1].start < 420


def test_length_s_above_the_limit_is_refused():
    from engine.formats.midi.score import ScoreError, parse_score

    with pytest.raises(ScoreError, match="length_s"):
        parse_score({"length_s": 5000, "tracks": [{"instrument": "piano", "sequence": "C4:1"}]}, max_seconds=600)


def test_long_piece_with_mp3_and_short_piece_hint(services):
    score = {"tempo": 120, "length_s": 40, "tracks": [{"instrument": "piano", "sequence": "C4:1 E4:1 G4:2"}]}
    result, _ = run_tool(services, {"score": score, "filename": "loop", "wav": False})
    assert result.ok, result.output
    assert "40.0 s" in result.output and "This piece lasts" not in result.output
    short, _ = run_tool(services, {"score": {"tracks": [{"instrument": "piano", "sequence": "C4:1"}]}, "wav": False})
    assert "length_s" in short.output and "This piece lasts" in short.output
    broken, _ = run_tool(services, {"score": '{"tracks": [', "wav": False})
    assert not broken.ok and "not valid JSON" in broken.output
    if shutil.which("ffmpeg"):
        mp3, _ = run_tool(services, {"score": score, "filename": "loop_mp3", "mp3": True})
        assert mp3.ok and any(str(f).endswith(".mp3") for f in mp3.files), mp3.output
