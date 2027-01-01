"""
The "music" domain agent (engine/domains/arts/music/agent.py, tools in engine/domains/arts/music/tools.py), everything
mocked (no model, no network, no install):

  - declaration valid and built in; offering on Italian / English triggers, music file formats (attached and written),
    "@music"; near-miss sentences with ambiguous words (accordi commerciali, mastering Python, a heart rate in bpm,
    the waning moon, a transposed matrix...) never offer it; turned off by agent.domain_agents_disabled; owner only;
  - ChatRunner multi-turn: an unrelated turn byte-identical to agent.domain_agents off, music turns offer it with the
    same enum and turn note in every request, the next unrelated turn identical again; network users never get it;
  - a delegated run: its tools (agent tools in, delegation out), the playbook's golden rule in its prompt, a scale
    computed by music_theory reaching the model;
  - dependencies: an install hint for every OS, the per-OS choices (Essentia not on Windows, Ardour on Linux), tools
    answering "not installed: ask the user" (Demucs, its model never downloaded, fpcalc, ffmpeg);
  - AcoustID: the key only from CarlEgid's secrets, no contact before the online OK (refused in an unattended turn,
    the dialog in an interactive one), matches once allowed;
  - the main-loop tool keyword-only and owner-only; the tools on real small WAV / MIDI fixtures: intonation with its
    chart, the range test saved to the profile and used by the warm-up, ear training that never shows its answers,
    new files only (a second run never replaces the first, the source is untouched).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.domains.arts.music.test_music_engine import silence, tone, write_wav
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


@pytest.fixture(autouse=True)
def fresh_dependency_cache():
    from engine.domains.framework import dependencies

    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


def _agent():
    from engine.domains.framework import registry

    return registry.get("music")


def _only_music(services):
    """The other built-in domain agents stay out of the ChatRunner tests (their similarity is noise here)."""
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"music"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def _context(services, restricted=False, interactive=False, user_id=None):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation(model=MODEL)
    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          restricted=restricted, interactive=interactive, user_id=user_id)
    return context, events


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def _candidates(settings=None):
    from engine.domains.framework import registry

    settings = settings or SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    return [c for c in registry.candidates(settings, restricted=False) if c.name == "music"]


def _no_programs(monkeypatch, keep=()):
    """Every program and agent-environment module missing, except `keep` (program names)."""
    from engine.domains.framework import dependencies

    monkeypatch.setattr(dependencies, "_program", lambda target: target if target in keep else "")
    monkeypatch.setattr(dependencies, "_agent_env_program", lambda python, target: "")
    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset())


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    agent = _agent()
    assert "engine.domains.arts.music.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    names = {factory.name for factory in agent.agent_tools}
    assert {"music_theory", "music_voice", "music_intonation", "music_create", "music_audio", "music_identify"} <= names
    assert all(factory().read_only for factory in agent.agent_tools if factory.name in agent.auto_tools)
    assert not {"music_create", "music_audio", "music_identify", "music_profile"} & set(agent.auto_tools)
    for existing in ("create_score", "create_midi", "create_chord_sheet", "convert_tablature", "create_daw_project",
                     "generate_music", "save_voice", "speak_with_voice"):
        assert existing in agent.tools
    assert agent.playbook and "GOLDEN RULE" in agent.playbook


@pytest.mark.parametrize("message", [
    "misura la mia estensione vocale", "sono stonato sulle note alte?", "dammi dei vocalizzi per riscaldarmi",
    "voglio trasporre la canzone nella mia tonalità", "fammi un esercizio di solfeggio", "una base musicale karaoke",
    "quali sono gli accordi della canzone?", "what is my vocal range?", "am I singing in tune here?",
    "make a backing track without vocals", "find the bpm of this song", "write the chord progression of a blues",
    "check the intonation of my recording", "convert this MusicXML to PDF", "master my song for Spotify (LUFS)",
    "ear training for intervals please", "separa la voce dalla base con Demucs",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["music"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "gli accordi commerciali tra Italia e Francia", "mastering python decorators in a weekend",
    "my resting heart rate was 52 bpm this morning", "stasera c'è la luna calante", "write a cover letter for a job",
    "tune the hyperparameters with keras tuner", "transpose this matrix in numpy",
    "la trasposizione della direttiva europea nel diritto italiano", "the grim reaper in medieval art",
    "in coro hanno detto di sì", "che tempo fa domani a Roma?",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    vectors = {}

    async def embed(model, texts):                       # orthogonal vectors: no similarity offer
        return [vectors.setdefault(t, [1.0 if i == len(vectors) % 8 else 0.0 for i in range(8)]) for t in texts]

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=embed))
    assert asyncio.run(decide(services, _candidates(), message, files=[])).names == [], message


def test_file_formats_mention_and_switches():
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    for message, files in (("what is this?", ["Ave_Maria.musicxml"]), ("open take3.mid please", []),
                           ("sync these lyrics.lrc", []), ("look at solo.gp5", []), ("read song.cho", []),
                           ("check the session mix.rpp", [])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["music"] and decision.offered[0].reason == "file", message
    decision = asyncio.run(decide(fake_services(), _candidates(), "@music help me", files=[]))
    assert decision.offered[0].reason == "mention"
    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=["music"]))
    assert "music" not in [c.name for c in registry.candidates(settings, restricted=False)]
    settings.agent.domain_agents_disabled = []
    assert "music" not in [c.name for c in registry.candidates(settings, restricted=True)]      # owner only


def test_settings_defaults():
    from engine.core.settings import MusicSettings, Settings

    music = MusicSettings()
    assert music.reference_a4 == 440.0 and music.intonation_tolerance_cents == 25.0 and music.pitch_backend == "auto"
    assert "music" in Settings.__dataclass_fields__
    text = (Path(__file__).resolve().parents[5] / "config" / "settings.yaml").read_text(encoding="utf-8")
    assert "\nmusic:" in text and "intonation_tolerance_cents: 25" in text


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_music_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_music(services)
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
    assert "music" not in _enum(plain)

    for message in ("misura la mia estensione vocale", "am I singing in tune on this take?", "@music a warm-up"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("music" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        first = json.dumps(requests[0]["messages"], ensure_ascii=False)
        later = json.dumps(requests[-1]["messages"], ensure_ascii=False)
        assert "- music: domain agent (Music): music and singing expert" in first
        assert "- music: domain agent (Music)" in later

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_music(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "misura la mia estensione vocale", user_id="lan-user", restricted=True,
          computer_access=False)
    request = first_request(seen, 0)
    assert "- music: domain agent" not in json.dumps(request["messages"]) and '"music"' not in request["schemas"]
    context, _events = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("music", "x", context))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("music_theory", "auto")
    context, _events = _context(services)
    start = len(seen)
    fake.scripts = [call("music_theory", action="scale", tonic="F", scale="major"),
                    {"message": {"content": "F G A Bb C D E."}, "done": True}]
    report, _ = asyncio.run(run_specialist("music", "le note della scala di Fa maggiore", context))
    assert report == "F G A Bb C D E."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"music_theory", "music_intonation", "music_create", "music_audio", "create_score", "read_file"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools", "arena", "team_task"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Music" agent' in system and "## Method (Music)" in system
    assert "GOLDEN RULE" in system and "phoniatrist" in system and "AcoustID / MusicBrainz" in system
    assert "## Tools on this computer" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert '\\"Bb\\"' in result and '\\"steps\\"' in result


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_every_dependency_has_an_install_hint_per_os():
    from engine.domains.framework import dependencies

    agent = _agent()
    for dep in agent.dependencies:
        assert dep.licence
        for os_name in dep.oses or ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            assert "is not installed: ask the user" in text and "Do not install it yourself" in text
            assert dependencies.install_command(dep, os_name) or dep.url
    by_key = {dep.key: dep for dep in agent.dependencies}
    assert not dependencies.applies(by_key["essentia"], "windows") and dependencies.applies(by_key["essentia"], "macos")
    assert dependencies.applies(by_key["ardour"], "linux") and not dependencies.applies(by_key["ardour"], "windows")
    assert "winget install Gyan.FFmpeg" in dependencies.missing_message(by_key["ffmpeg"], "windows")
    assert "brew install chromaprint" in dependencies.missing_message(by_key["fpcalc"], "macos")
    assert "libchromaprint-tools" in dependencies.missing_message(by_key["fpcalc"], "linux")


def test_stems_say_what_is_missing_and_never_download(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.arts.music.tools import MusicAudioTool

    song = write_wav(tmp_path / "song.wav", tone(60, 1.0))
    context, _events = _context(services)
    _no_programs(monkeypatch)
    services.settings.audio.separation_python = str(tmp_path / "no_env" / "bin" / "python")
    missing = _run(MusicAudioTool(), {"action": "stems", "path": str(song)}, context)
    assert not missing.ok and "separation environment is not installed" in missing.output
    python = tmp_path / "media_env" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("")
    services.settings.audio.separation_python = str(python)
    services.settings.audio.separation_models_dir = str(tmp_path / "models")
    started = []
    monkeypatch.setattr("engine.domains.arts.music.tools.common._run", lambda *a, **k: started.append(a))
    no_model = _run(MusicAudioTool(), {"action": "karaoke", "path": str(song)}, context)
    assert not no_model.ok and "never downloads" in no_model.output and "BS-RoFormer-vocals" in no_model.output
    assert not started and not list((context.workspace / "outputs").glob("*karaoke*"))


def test_practice_needs_ffmpeg_and_identify_needs_fpcalc(services, tmp_path, monkeypatch):
    from engine.domains.arts.music.tools import MusicAudioTool, MusicIdentifyTool

    song = write_wav(tmp_path / "song.wav", tone(60, 1.0))
    context, _events = _context(services)
    _no_programs(monkeypatch)
    practice = _run(MusicAudioTool(), {"action": "practice", "path": str(song), "tempo": 0.8}, context)
    assert not practice.ok and "FFmpeg is not installed: ask the user" in practice.output
    identify = _run(MusicIdentifyTool(), {"path": str(song)}, context)
    assert not identify.ok and "Chromaprint (fpcalc) is not installed" in identify.output


# --------------------------------------------------------------------------- #
# AcoustID: secret, consent
# --------------------------------------------------------------------------- #

def _fake_identify(monkeypatch, sent):
    from engine.domains.framework import dependencies
    from engine.domains.arts.music import acoustid
    from engine.domains.arts.music.tools import MusicIdentifyTool

    monkeypatch.setattr(dependencies, "_program", lambda target: "/usr/bin/fpcalc" if target == "fpcalc" else "")
    monkeypatch.setattr(MusicIdentifyTool, "_fingerprint",
                        lambda self, path, context, raw: {"duration": 201.4, "fingerprint": "AQADtEmUaEkS"})

    async def fake_lookup(key, fingerprint, duration, client=None):
        sent.append((key, fingerprint, duration))
        return {"status": "ok", "results": [{"score": 0.97, "recordings": [
            {"id": "abc", "title": "Volare", "artists": [{"name": "Domenico Modugno"}],
             "releasegroups": [{"title": "Nel blu dipinto di blu"}]}]}]}

    monkeypatch.setattr(acoustid, "lookup", fake_lookup)


def test_acoustid_needs_key_and_consent(services, tmp_path, monkeypatch):
    from engine.domains.arts.music.agent import ACOUSTID
    from engine.domains.arts.music import acoustid
    from engine.domains.arts.music.tools import MusicIdentifyTool

    song = write_wav(tmp_path / "song.wav", tone(60, 1.0))
    sent = []
    _fake_identify(monkeypatch, sent)
    tool = MusicIdentifyTool()
    context, events = _context(services, interactive=False)
    arguments = {"path": str(song), "online": True}
    assert tool.remote_destination(arguments, context) == acoustid.LOOKUP_URL
    assert tool.remote_destination({"path": str(song)}, context) == ""
    monkeypatch.delenv(acoustid.SECRET_ENV, raising=False)
    no_key = json.loads(_run(tool, arguments, context).output)
    assert "acoustid.org/new-application" in no_key["matches"] and "Never ask" in no_key["matches"] and not sent
    monkeypatch.setenv(acoustid.SECRET_ENV, "my-app-key")
    unattended = json.loads(_run(tool, arguments, context).output)
    assert "has not allowed it yet" in unattended["matches"] and not sent
    assert not [e for e in events if e.type == "permission_request"]
    offline = json.loads(_run(tool, {"path": str(song)}, context).output)
    assert "matches" not in offline and offline["duration_s"] == 201.4
    services.online_consents.grant(None, context.conversation_id, ACOUSTID, "always")
    allowed = json.loads(_run(tool, arguments, context).output)
    assert allowed["matches"][0]["title"] == "Volare" and allowed["matches"][0]["artists"] == "Domenico Modugno"
    assert sent == [("my-app-key", "AQADtEmUaEkS", 201.4)]
    services.settings.music.acoustid_lookup = False
    off = json.loads(_run(tool, arguments, context).output)
    assert "turned off" in off["matches"] and len(sent) == 1


def test_acoustid_asks_in_an_interactive_turn(services, tmp_path, monkeypatch):
    from engine.domains.arts.music import acoustid
    from engine.domains.arts.music.tools import MusicIdentifyTool

    song = write_wav(tmp_path / "song.wav", tone(60, 1.0))
    sent = []
    _fake_identify(monkeypatch, sent)
    monkeypatch.setenv(acoustid.SECRET_ENV, "key")
    context, events = _context(services, interactive=True)

    async def scenario():
        task = asyncio.create_task(MusicIdentifyTool().run({"path": str(song), "online": True}, context))
        for _ in range(500):
            await asyncio.sleep(0)
            asked = [e for e in events if e.type == "permission_request" and not e.data.get("_answered")]
            if asked:
                asked[0].data["_answered"] = True
                assert not sent                                          # nothing sent before the answer
                services.permissions.resolve(asked[0].data["request_id"], "deny")
            if task.done():
                break
        return await task

    result = asyncio.run(scenario())
    dialogs = [e for e in events if e.type == "permission_request"]
    assert len(dialogs) == 1 and dialogs[0].data["tool"] == "online:acoustid"
    assert "did not allow" in json.loads(result.output)["matches"] and not sent


def test_acoustid_answer_parsing():
    from engine.domains.arts.music import MusicError
    from engine.domains.arts.music.acoustid import matches

    assert matches({"status": "ok", "results": []}) == []
    with pytest.raises(MusicError):
        matches({"status": "error", "error": {"message": "invalid API key"}})


# --------------------------------------------------------------------------- #
# Main-loop tool
# --------------------------------------------------------------------------- #

def test_main_loop_tool_keyword_only_and_owner_only(services):
    from engine.domains.framework import registry
    from engine.tools.framework.access_guard import check_restricted_call

    registry.install(services)
    tool = services.tools.get("music_theory")
    assert tool is not None and tool.keyword_only and tool.owner_only
    assert services.tools.get("music_intonation") is None                     # agent-only tools stay out
    selector = services.tool_selector
    for text in ("trasponi gli accordi in re", "le note della scala minore di la", "transpose this song down",
                 "what is the camelot code of A minor?", "the chord progression of a twelve-bar blues"):
        assert "music_theory" in selector._optional_keyword_tools(text), text
    for text in ("transpose this matrix", "che tempo fa?", "accordi commerciali con la Francia", "scala la montagna"):
        assert "music_theory" not in selector._optional_keyword_tools(text), text
    assert services.permissions.policy_for("music_theory") == "auto"
    context, _events = _context(services, restricted=True)
    refusal = asyncio.run(check_restricted_call(tool, {"action": "scale"}, context))
    assert refusal and "reserved to the owner" in refusal


# --------------------------------------------------------------------------- #
# The tools on real small files
# --------------------------------------------------------------------------- #

def _melody_midi(path: Path) -> Path:
    from engine.formats.midi.score import parse_score, score_to_midi
    from engine.formats.midi.smf import write_midi

    score = {"tempo": 120, "key": "C major",
             "tracks": [{"name": "Voice", "instrument": "choir", "sequence": "C4:1 D4:1 E4:1 G4:1"}]}
    write_midi(score_to_midi(parse_score(score)), path)
    return path


def test_intonation_tool_with_chart(services, tmp_path):
    from engine.domains.arts.music.tools import MusicIntonationTool

    target = _melody_midi(tmp_path / "melody.mid")
    take = write_wav(tmp_path / "take.wav", np.concatenate([silence(0.4), tone(60, 0.5), tone(62, 0.5, 45),
                                                            tone(64, 0.5), tone(67, 0.5, -40), silence(0.3)]))
    context, _events = _context(services)
    result = _run(MusicIntonationTool(), {"path": str(take), "target": str(target)}, context)
    assert result.ok, result.output
    data = json.loads(result.output)
    assert [n["verdict"] for n in data["notes"]] == ["in tune", "sharp", "in tune", "flat"]
    assert data["summary"]["octave_shift"] == 0 and data["melody"]["range"] == "C4-G4"
    assert len(result.files) == 1 and result.files[0].parent == context.workspace / "outputs"
    assert result.files[0].read_bytes()[:4] == b"\x89PNG"
    notes = _run(MusicIntonationTool(), {"path": str(take), "notes": "C4:1 D4:1 E4:1 G4:1", "bpm": 120}, context)
    assert json.loads(notes.output)["summary"]["sharp"] == 1
    missing = _run(MusicIntonationTool(), {"path": str(take)}, context)
    assert not missing.ok and "target melody" in missing.output


def test_range_profile_warm_up_and_pitch(services, tmp_path):
    from engine.domains.arts.music.tools import (
        MusicCreateTool, MusicPitchTool, MusicProfileTool, MusicTheoryTool, MusicVoiceTool,
    )

    services.settings.midi.render_wav = False
    take = write_wav(tmp_path / "range.wav", np.concatenate([tone(47, 0.6), silence(0.2), tone(55, 0.6),
                                                             silence(0.2), tone(66, 0.6)]))
    context, _events = _context(services)
    measured = json.loads(_run(MusicVoiceTool(), {"path": str(take), "action": "range"}, context).output)
    assert measured["range"]["lowest_held"] == "B2" and measured["range"]["highest_held"] == "F#4"
    assert len(measured["voice_types_indicative"]) == 3 and "teacher" in measured["note"]
    assert "No voice profile" in _run(MusicProfileTool(), {"action": "get"}, context).output
    saved = _run(MusicProfileTool(), {"action": "set", "voice_range": "B2-F#4", "voice_type": "baritone"}, context)
    assert saved.ok and json.loads(_run(MusicProfileTool(), {"action": "get"}, context).output)["low_midi"] == 47
    fit = json.loads(_run(MusicTheoryTool(), {"action": "fit_key", "melody_range": "C4-D5", "key": "C"},
                          context).output)
    assert fit["voice_range_from"] == "the saved voice profile" and fit["best"][0]["semitones_outside_the_voice"] == 0
    warm = _run(MusicCreateTool(), {"action": "warm_up", "patterns": ["five_note_scale"]}, context)
    assert warm.ok, warm.output
    plan = json.loads(warm.output)
    assert plan["voice_range_from"] == "the saved voice profile" and plan["plan"][0]["first_key"] == "C#3"
    assert [f.suffix for f in warm.files] == [".mid"]
    tuner = json.loads(_run(MusicPitchTool(), {"path": str(take)}, context).output)
    assert tuner["notes_found"] == 3 and tuner["tuner"]["note"] in ("B2", "G3", "F#4")


def test_ear_training_hides_answers_and_checks_them(services, tmp_path):
    from engine.domains.arts.music.tools import MusicCreateTool

    services.settings.midi.render_wav = False
    context, _events = _context(services)
    result = _run(MusicCreateTool(), {"action": "ear_training", "kind": "intervals", "count": 4, "seed": 9}, context)
    assert result.ok, result.output
    shown = json.loads(result.output)
    key = json.loads(Path(shown["answer_key_file"]).read_text(encoding="utf-8"))
    for item in key["answers"]:
        assert item["answer"] not in result.output and item["italian"] not in result.output
    replies = [item["short"] for item in key["answers"][:3]] + ["unison"]
    checked = json.loads(_run(MusicCreateTool(), {"action": "check_answers", "key_file": shown["answer_key_file"],
                                                  "answers": replies}, context).output)
    assert checked["score"] == "3/4"


def test_created_files_never_replace_and_sources_stay(services, tmp_path):
    from engine.domains.arts.music.tools import MusicCreateTool

    services.settings.midi.render_wav = False
    context, _events = _context(services)
    first = _run(MusicCreateTool(), {"action": "click_track", "bpm": 90, "bars": 2}, context)
    second = _run(MusicCreateTool(), {"action": "click_track", "bpm": 90, "bars": 2}, context)
    assert first.ok and second.ok and first.files[0] != second.files[0]
    assert [f.name for f in sorted((context.workspace / "outputs").glob("click_*.wav"))] == ["click_90bpm.wav",
                                                                                           "click_90bpm_2.wav"]
    source = _melody_midi(tmp_path / "melody.mid")
    before = source.read_bytes()
    moved = _run(MusicCreateTool(), {"action": "transpose_file", "path": str(source), "to_key": "Eb major"}, context)
    assert moved.ok, moved.output
    data = json.loads(moved.output)
    assert data["semitones"] == 3 and data["new_range"] == "Eb4-Bb4" and data["new_key"] == "Eb major"
    assert source.read_bytes() == before and moved.files[0].parent == context.workspace / "outputs"
    lrc = _run(MusicCreateTool(), {"action": "lrc", "title": "Prova", "lines": [{"time_s": 1.5, "text": "Ciao"}]},
               context)
    assert lrc.ok and lrc.files[0].read_text(encoding="utf-8").splitlines()[-1] == "[00:01.50]Ciao"


def test_lyrics_and_theory_tools(services):
    from engine.domains.arts.music.tools import MusicLyricsTool, MusicTheoryTool

    context, _events = _context(services)
    lines = json.loads(_run(MusicLyricsTool(), {"action": "analyse", "language": "it",
                                                "text": "Nel mezzo del cammin di nostra vita"}, context).output)
    assert lines["stanzas"][0]["lines"][0]["metre"] == "endecasillabo"
    camelot = json.loads(_run(MusicTheoryTool(), {"action": "camelot", "key": "E minor"}, context).output)
    assert camelot["camelot"] == "9A"
    frequency = json.loads(_run(MusicTheoryTool(), {"action": "frequency", "note": "A4"}, context).output)
    assert frequency["frequency_hz"] == 440.0
    bad = _run(MusicTheoryTool(), {"action": "chord", "chord": "zzz"}, context)
    assert not bad.ok and "not a chord symbol" in bad.output
