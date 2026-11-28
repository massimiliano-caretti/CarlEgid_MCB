"""
The "presence" domain agent (engine/domains/everyday/presence/agent.py + engine/domains/everyday/presence/tools.py), everything
mocked (no model, no CarlEgid instance, nothing installed):

  - declaration valid and built in; offered on its Italian / English triggers, its file names and "@presence";
    never on near-misses with common words ("diario", "promise", "freddo", "cold"); off with
    agent.domain_agents_disabled; owner only;
  - ChatRunner multi-turn: unrelated turns byte-identical to agent.domain_agents off, a presence turn offers it with
    the same enum and turn note in every request, the next unrelated turn identical again;
  - the "here and now" note: presence.here_and_now off (default) and the diary / proactive switches leave the
    prompts byte-identical; on, the note joins the TURN NOTE identically in every request of the turn, never a
    coding turn, never a network user; the diary is written after an owner's turn only when on;
  - a delegated run: its tools (agent tools in, delegation out), the playbook, a corrected request computed by
    presence_understand reaching the model;
  - dependencies: install hints for every OS; the voice tool says Parselmouth is missing and is refused while off;
  - main-loop diary tool keyword-only and owner-only; the export writes new files only.
"""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary, this_turn
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


@pytest.fixture(autouse=True)
def fresh_dependency_cache():
    from engine.domains.framework import dependencies
    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


def _agent():
    from engine.domains.framework import registry

    return registry.get("presence")


def _only_presence(services):
    """The other built-in domain agents stay out of the ChatRunner tests (their similarity is noise here)."""
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"presence"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def _context(services, restricted=False, user_id=None):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation(model=MODEL)
    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          restricted=restricted, user_id=user_id, interactive=False)
    return context, events


def _candidates(restricted=False, disabled=()):
    from engine.domains.framework import registry

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=list(disabled)))
    return [c for c in registry.candidates(settings, restricted=restricted) if c.name == "presence"]


def _orthogonal_services():
    vectors = {}

    async def embed(model, texts):                       # orthogonal vectors: no similarity offer
        return [vectors.setdefault(t, [1.0 if i == len(vectors) % 8 else 0.0 for i in range(8)]) for t in texts]

    return SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                           ollama=SimpleNamespace(embed=embed))


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    agent = _agent()
    assert "engine.domains.everyday.presence.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    names = {factory.name for factory in agent.agent_tools}
    assert {"presence_here_now", "presence_diary", "presence_understand", "presence_nudges", "presence_evaluate",
            "presence_consolidate", "presence_diary_export", "presence_voice_tone"} == names
    assert all(factory().read_only for factory in agent.agent_tools if factory.name in agent.auto_tools)
    assert not {"presence_consolidate", "presence_diary_export", "presence_voice_tone"} & set(agent.auto_tools)


@pytest.mark.parametrize("message", [
    "cosa ti ho detto stamattina?", "di cosa abbiamo parlato oggi?", "fammi vedere il diario di oggi",
    "cosa mi hai promesso?", "what did I tell you this morning about Marco?", "what did we talk about today?",
    "show me today's diary", "what did you promise me?", "measure the implied requests on the everyday dialogue test set",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["presence"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "fa freddo qui", "it's cold outside", "I promise I will finish the report", "aggiorna il diario di bordo del progetto",
    "write a diary entry for my novel's character", "what did the compiler say?", "che ore sono?",
    "the presence of mold in the basement", "parliamo di cosa fare oggi",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    assert asyncio.run(decide(_orthogonal_services(), _candidates(), message, files=[])).names == [], message


def test_files_mention_disabled_and_owner_only():
    from engine.domains.framework.on_demand import decide

    for message, files in (("leggi questo", ["diary_2026-10-09.md"]), ("open diary_2026-10-09.json", []),
                           ("score presence_dialogues_mine.json", [])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["presence"] and decision.offered[0].reason == "file", message
    assert asyncio.run(decide(fake_services(), _candidates(), "@presence ciao", files=[])).offered[0].reason == "mention"
    assert _candidates(disabled=["presence"]) == []
    assert _candidates(restricted=True) == []


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_presence_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_presence(services)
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
    assert "presence" not in _enum(plain)

    for message in ("cosa ti ho detto stamattina?", "what did we talk about today?", "@presence ciao"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("presence" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        for request in requests:
            assert "- presence: domain agent (Presence): everyday spoken conversation partner" in \
                json.dumps(request["messages"], ensure_ascii=False)

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_presence_switches_off_or_background_only_keep_prompts_identical(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    messages = ("fa freddo qui, no aspetta, fa caldo", "non mi piace il caffè amaro")
    off_chat = services.conversations.create_conversation(model=MODEL)
    for message in messages:
        _turn(runner, fake, off_chat, message)
    off = [r for r in seen]
    # The diary and proactive switches work after the answer / in the background: the prompts do not change
    services.settings.presence.diary = True
    services.settings.presence.proactive = True
    on_chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    for message in messages:
        _turn(runner, fake, on_chat, message)
    on = seen[start:]
    ids = (off_chat["id"], on_chat["id"])
    assert len(on) == len(off)
    for before, after in zip(off, on):
        assert before["schemas"] == after["schemas"] and _whole(before, *ids) == _whole(after, *ids)
        assert "Here and now" not in json.dumps(after["messages"])
    from engine.domains.everyday.presence.diary import diary_store
    entries = [e for day in diary_store(services).days(None) for e in diary_store(services).entries(None, day)]
    assert [e["user"] for e in entries] == list(messages) and entries[1]["learned"]


def test_here_and_now_note_in_every_request_of_the_turn(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    services.settings.presence.here_and_now = "conversation"
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake, chat, "chiama Marco, anzi Luca",
          scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
    requests = _requests(seen, start)
    assert len(requests) >= 2
    notes = [r["messages"][-1]["content"] if "Here and now" in str(r["messages"][-1].get("content")) else
             next(m["content"] for m in r["messages"] if "## Here and now" in str(m.get("content"))) for r in requests]
    assert len(set(notes)) == 1 and 'the corrected request "chiama Luca"' in notes[0]
    assert "## Here and now" not in requests[0]["messages"][0]["content"]          # never the stable prompt

    services.settings.presence.here_and_now = "voice"                              # typed turn: no note
    start = len(seen)
    _turn(runner, fake, chat, "chiama Marco, anzi Luca")
    assert "Here and now" not in json.dumps(this_turn(first_request(seen, start)["messages"], "chiama Marco, anzi Luca"))
    start = len(seen)
    _turn(runner, fake, chat, "chiama Marco, anzi Luca", voice_mode=True)
    assert "Spoken conversation: answer in one to three short sentences" in \
        json.dumps(first_request(seen, start)["messages"], ensure_ascii=False)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_presence(services)
    services.settings.presence.here_and_now = "conversation"
    services.settings.presence.diary = True
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "cosa ti ho detto stamattina?", user_id="lan-user", restricted=True,
          computer_access=False)
    request = first_request(seen, 0)
    text = json.dumps(request["messages"])
    assert "- presence: domain agent" not in text and '"presence"' not in request["schemas"]
    assert "Here and now" not in text
    from engine.domains.everyday.presence.diary import diary_store
    assert diary_store(services).users() == []                                      # nothing recorded for them
    context, _events = _context(services, restricted=True, user_id="lan-user")
    report, _ = asyncio.run(run_specialist("presence", "x", context))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("presence_understand", "auto")
    context, _events = _context(services)
    start = len(seen)
    fake.scripts = [call("presence_understand", text="metti la sveglia alle 7, no aspetta, alle 8"),
                    {"message": {"content": "Sveglia alle 8?"}, "done": True}]
    report, _ = asyncio.run(run_specialist("presence", "capisci: metti la sveglia alle 7, no aspetta, alle 8",
                                           context))
    assert report == "Sveglia alle 8?"
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"presence_understand", "presence_diary", "presence_here_now", "calendar_list_events", "ask_user"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools", "arena", "team_task"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Presence" agent' in system and "## Method (Presence)" in system
    assert "never claim feelings" in system and "## Tools on this computer" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert '\\"corrected_text\\": \\"metti la sveglia alle 8\\"' in result


# --------------------------------------------------------------------------- #
# Dependencies and the opt-in voice tool
# --------------------------------------------------------------------------- #

def test_every_dependency_has_an_install_hint_per_os():
    from engine.domains.framework import dependencies

    for dep in _agent().dependencies:
        assert dep.licence
        for os_name in dep.oses or ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            assert "is not installed: ask the user" in text and "Do not install it yourself" in text
            assert dependencies.install_command(dep, os_name) or dep.url
    by_key = {dep.key: dep for dep in _agent().dependencies}
    assert "praat-parselmouth" in dependencies.missing_message(by_key["parselmouth"], "windows")
    assert "winget install Gyan.FFmpeg" in dependencies.missing_message(by_key["ffmpeg"], "windows")
    assert "brew install ffmpeg" in dependencies.missing_message(by_key["ffmpeg"], "macos")


def test_voice_tool_off_then_missing_parselmouth(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.everyday.presence.tools import PresenceVoiceToneTool

    clip = tmp_path / "voice.wav"
    clip.write_bytes(b"RIFF")
    context, _events = _context(services)
    off = asyncio.run(PresenceVoiceToneTool().run({"path": str(clip)}, context))
    assert not off.ok and "presence.tone_from_voice" in off.output
    services.settings.presence.tone_from_voice = True
    monkeypatch.setattr(dependencies, "_engine_module", lambda name: False)
    missing = asyncio.run(PresenceVoiceToneTool().run({"path": str(clip)}, context))
    assert not missing.ok and "Parselmouth (Praat in Python) is not installed: ask the user" in missing.output
    assert clip.read_bytes() == b"RIFF"


def test_voice_tone_converts_in_its_own_scratch_folder(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.everyday.presence import tone
    from engine.domains.everyday.presence.tools import PresenceVoiceToneTool

    clip = tmp_path / "lesson.webm"
    clip.write_bytes(b"webm")
    context, _events = _context(services)
    mine = context.workspace / "scripts" / "lesson_tone.wav"
    mine.parent.mkdir(parents=True, exist_ok=True)
    mine.write_bytes(b"the user's own file")
    services.settings.presence.tone_from_voice = True
    monkeypatch.setattr(dependencies, "require", lambda *args, **kwargs: "")
    used = []

    def measures(path, scratch):
        used.append(scratch)
        (scratch / f"{path.stem}_tone.wav").write_bytes(b"converted")      # what the FFmpeg conversion does
        return {"duration_s": 2.0}

    monkeypatch.setattr(tone, "voice_measures", measures)
    monkeypatch.setattr(tone, "voice_cues", lambda *args, **kwargs: {})
    result = asyncio.run(PresenceVoiceToneTool().run({"path": str(clip)}, context))
    assert result.ok, result.output
    assert mine.read_bytes() == b"the user's own file"
    assert used and used[0] != mine.parent and not used[0].exists()          # removed afterwards


# --------------------------------------------------------------------------- #
# Tools: main loop, diary, export, nudges, evaluate
# --------------------------------------------------------------------------- #

def test_main_loop_diary_tool_keyword_only_and_owner_only(services):
    from engine.domains.framework import registry
    from engine.tools.framework.access_guard import check_restricted_call

    registry.install(services)
    tool = services.tools.get("presence_diary")
    assert tool is not None and tool.keyword_only and tool.owner_only
    assert services.tools.get("presence_understand") is None                       # agent-only tools stay out
    selector = services.tool_selector
    for text in ("cosa ti ho detto stamattina?", "what did we talk about today?", "fammi il diario di oggi"):
        assert "presence_diary" in selector._optional_keyword_tools(text), text
    for text in ("what is the weather?", "write my diary", "cosa ti ho detto di fare?"):
        assert "presence_diary" not in selector._optional_keyword_tools(text), text
    assert services.permissions.policy_for("presence_diary") == "auto"
    context, _events = _context(services, restricted=True, user_id="lan-user")
    refusal = asyncio.run(check_restricted_call(tool, {}, context))
    assert refusal and "reserved to the owner" in refusal


def test_diary_tools_answer_from_the_stored_talk(services):
    from engine.core.awareness.time_awareness import local_now
    from engine.domains.everyday.presence.diary import diary_store
    from engine.domains.everyday.presence.tools import PresenceDiaryExportTool, PresenceDiaryTool

    context, _events = _context(services)
    off = asyncio.run(PresenceDiaryTool().run({}, context))
    assert off.ok and "diary of the day is off" in off.output
    services.settings.presence.diary = True
    morning = local_now().replace(hour=8, minute=15, second=0, microsecond=0)
    diary_store(services).add(None, morning, "c1", "ho sentito Marco per la cena di sabato",
                              "Ti ricorderò di prenotare il ristorante.")
    recall = json.loads(asyncio.run(PresenceDiaryTool().run({"part": "stamattina", "query": "Marco"},
                                                            context)).output)
    assert recall["part"] == "morning" and recall["exchanges"] == 1 and "Marco" in recall["entries"][0]["people"]
    nothing = json.loads(asyncio.run(PresenceDiaryTool().run({"part": "evening"}, context)).output)
    assert nothing["exchanges"] == 0 and "do not invent it" in nothing["note"]
    promises = json.loads(asyncio.run(PresenceDiaryTool().run({"action": "promises"}, context)).output)
    assert promises["promises"][0]["who"] == "assistant"
    first = asyncio.run(PresenceDiaryExportTool().run({}, context))
    second = asyncio.run(PresenceDiaryExportTool().run({"format": "json"}, context))
    third = asyncio.run(PresenceDiaryExportTool().run({}, context))
    assert first.ok and second.ok and third.ok
    outputs = sorted(p.name for p in (context.workspace / "outputs").iterdir())
    day = morning.date().isoformat()
    assert outputs == [f"diary_{day}.json", f"diary_{day}.md", f"diary_{day}_2.md"]
    bad = asyncio.run(PresenceDiaryTool().run({"day": "next week"}, context))
    assert not bad.ok and "YYYY-MM-DD" in bad.output


def test_here_now_nudges_evaluate_and_consolidate_tools(services, tmp_path):
    from engine.core.awareness.time_awareness import local_now
    from engine.memory.proposals import PENDING, proposal_store
    from engine.domains.everyday.presence.diary import diary_store
    from engine.domains.everyday.presence.tools import (PresenceConsolidateTool, PresenceEvaluateTool, PresenceHereNowTool,
                                             PresenceNudgesTool)

    context, _events = _context(services)
    services.calendar.add_event(None, "Yoga", (local_now() + timedelta(minutes=5))
                                .strftime("%Y-%m-%dT%H:%M"))
    here = json.loads(asyncio.run(PresenceHereNowTool().run({}, context)).output)
    assert any(line.startswith("Next commitments: ") and "Yoga" in line for line in here["situation"])
    nudges = json.loads(asyncio.run(PresenceNudgesTool().run({}, context)).output)
    assert nudges["proactive_on"] is False and nudges["candidates"][0]["title"] == "Yoga"
    scores = json.loads(asyncio.run(PresenceEvaluateTool().run({}, context)).output)
    assert scores["items"] >= 30 and "per_kind" in scores
    yesterday = local_now() - timedelta(days=1)
    diary_store(services).add(None, yesterday, "c1", "I prefer tea", "Ok.",
                              learned=[{"kind": "preference", "text": "The user prefers tea", "span": "I prefer tea"}])
    made = json.loads(asyncio.run(PresenceConsolidateTool().run({}, context)).output)
    assert made["proposals"] == ["The user prefers tea"]
    assert [p["text"] for p in proposal_store(services).list(None, PENDING)] == ["The user prefers tea"]
    assert not PresenceConsolidateTool().read_only and PresenceConsolidateTool.name not in _agent().auto_tools
