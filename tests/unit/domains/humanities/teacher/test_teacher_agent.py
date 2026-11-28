"""
The "teacher" domain agent in the framework (engine/domains/humanities/teacher/agent.py, engine/domains/humanities/teacher/tools/):

  - the declaration is valid and built in; offered on its Italian / English triggers, its file formats and
    "@teacher"; near-miss sentences with common school / everyday words are not offered;
  - ChatRunner, multi-turn: an unrelated turn is byte-identical to agent.domain_agents off; a matching turn offers it
    with the same enum and turn note in every request; the next unrelated turn is back to identical;
  - CarlEgid's own unattended work (request.autonomous) offers it through agent.domain_agents_autonomous even on
    an unrelated text; the same text in a user turn stays byte-identical; the setting empty: never;
  - network users (teacher.network_users, default on): offered and run, each with their own learner data only, the
    owner's files refused by the access guard, no memory tool; the main-loop teach_due stays the owner's; with the
    setting off: never offered, never run;
  - teach_due is keyword-only (its words, never a semantic extra) and "auto";
  - a delegated run: its own tools (no delegation), the playbook, a computed tool result;
  - dependencies: the install command per OS; .apkg and YouTube say "not installed" (nothing installed);
  - open sources: declared (status line) before any contact, no consent needed (public anonymous reads);
  - the tools end to end: course, flashcards with FSRS, quiz with the key hidden, memory palace, reading pages,
    learner profile; forgetting a learner asks first and goes to the trash; nothing overwrites a file.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary, this_turn
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


@pytest.fixture(autouse=True)
def fresh_dependencies():
    from engine.domains.framework import dependencies
    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


def _agent():
    from engine.domains.framework import registry
    return registry.get("teacher")


def _context(services, conversation_id=None, interactive=True, restricted=False, events=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        if events is not None:
            events.append(event)

    if conversation_id is None:
        conversation_id = services.conversations.create_conversation(model=MODEL)["id"]
    return ToolContext(conversation_id=conversation_id, model_name=MODEL, services=services, emit=emit,
                       interactive=interactive, restricted=restricted)


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    assert "engine.domains.humanities.teacher.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    agent = _agent()
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    tools = {factory().name: factory() for factory in agent.agent_tools + agent.main_tools}
    assert set(agent.auto_tools) == set(tools)
    # the agent decides who runs its tools (the owner, network users with teacher.network_users); teach_due, in the
    # main loop, stays the owner's
    assert {name for name, tool in tools.items() if tool.owner_only} == {"teach_due"}
    assert agent.network_access is not None
    assert len(agent.description) < 140 and all(not s.consent for s in agent.online)
    assert len(agent.tools) + len(agent.agent_tools) <= 20                       # context budget


def _decide(text, files=None):
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "teacher"]

    async def broken(model, texts):
        raise RuntimeError("no embedding model: only the deterministic matches")

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=broken))
    return asyncio.run(decide(services, candidates, text, files=files))


@pytest.mark.parametrize("text", [
    "preparami un piano di lezione sulla fotosintesi", "creare un corso di chitarra per principianti",
    "quali sono le migliori tecniche di memorizzazione?", "voglio imparare la lettura veloce",
    "costruiamo un palazzo della memoria", "fammi delle flashcard sulla rivoluzione francese",
    "un piano di studio per l'esame di storia", "rubrica di valutazione per un tema", "aiutami a studiare",
    "make me a lesson plan on fractions", "spaced repetition for my vocabulary", "teach me the feynman technique",
    "help me study for the exam", "build a course on machine learning", "quiz for my students on volcanoes",
    "interrogami sui verbi irregolari", "fammi un quiz sul sistema solare", "quiz me on the periodic table"])
def test_offered_on_triggers(text):
    assert [(o.name, o.reason) for o in _decide(text).offered] == [("teacher", "trigger")]


def test_every_declared_trigger_offers_it():
    samples = {"re:\\bspiegami?\\b.{0,60}\\b(?:a|ad) (?:un|una) (?:bambin[oa]|ragazz[oa]|studente|studentessa)\\b":
               "spiegami questo argomento a un ragazzo",
               "re:\\bexplain\\b.{0,60}\\bto a (?:\\d+-year-old|child|kid|teenager)\\b": "explain this to a 10-year-old",
               "re:\\bhow (?:do|can|should) i memori[sz]e\\b": "how do I memorise"}
    for trigger in _agent().triggers:
        decision = _decide(f"una domanda / a question: {samples.get(trigger, trigger).upper()} today?")
        assert [o.name for o in decision.offered] == ["teacher"], trigger


def test_offered_on_files_and_mention():
    assert _decide("what is in this file?", files=["vocab.apkg"]).offered[0].reason == "file"
    assert _decide("import storia.gift.txt into Moodle").offered[0].reason == "file"
    assert _decide("open the deck", files=["french.colpkg"]).offered[0].reason == "file"
    assert _decide("@teacher hello").offered[0].reason == "mention"


@pytest.mark.parametrize("text", [
    "ho una lezione di yoga domani", "la lezione di oggi è stata lunga", "a pomodoro sauce recipe",
    "the palace of Versailles", "major league baseball", "a quiz show on TV tonight", "il mio insegnante di guida",
    "un corso di cucina vicino a me", "la rubrica del telefono", "read the file and summarise it",
    "flash the firmware", "studio legale a Milano", "the course of the river", "memory leak in my program",
    "il quiz di ieri sera in TV", "the exam room is on the left"])
def test_near_misses_not_offered(text):
    assert _decide(text).offered == []


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def test_unrelated_turns_byte_identical_relevant_turns_offered(services, tmp_path, monkeypatch):
    from engine.domains.framework import registry

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"teacher"})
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
    assert "teacher" not in _enum(plain)

    for message, reason in (("fammi un piano di lezione sulle frazioni", "trigger"),
                            ("open deck.apkg and quiz me", "file"),
                            ("@teacher explain gravity to a child", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("teacher" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        notes = [[m["content"] for m in r["messages"] if "## Agents available" in str(m.get("content"))]
                 for r in requests]
        assert all(n for n in notes) and len({n[-1] for n in notes}) == 1 and message in notes[0][-1]
        assert "- teacher: domain agent (Teacher): teacher and tutor" in notes[0][-1]
        run = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run["id"]) if e.get("type") == "on_demand_agents")
        assert decision["offered"][0]["name"] == "teacher" and decision["offered"][0]["reason"] == reason

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)
    assert "Agents available for this request" not in json.dumps(this_turn(after["messages"], unrelated))


def test_autonomous_turns_offer_the_teacher_user_turns_unchanged(services, tmp_path, monkeypatch):
    from engine.domains.framework import registry

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"teacher"})
    services.tool_selector.select = _with_delegation(services)
    assert services.settings.agent.domain_agents_autonomous == ["teacher"]
    unrelated = "tell me about the history of rome please"

    def decision_of(conversation):
        run = runner.task_store.runs(conversation["id"])[-1]
        return next((e for e in runner.task_store.events(run["id"]) if e.get("type") == "on_demand_agents"), None)

    # A turn with the user: not offered, and byte-identical to agent.domain_agents off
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
    assert "teacher" not in _enum(plain)

    # CarlEgid's own unattended work: the same text offers the teacher
    work = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake, work, unrelated, autonomous=True)
    assert "teacher" in _enum(first_request(seen, start))
    assert decision_of(work)["offered"] == [{"name": "teacher", "kind": "domain", "reason": "autonomous",
                                             "detail": "CarlEgid's own work", "score": None}]

    # The setting empty: not offered, even in unattended work
    services.settings.agent.domain_agents_autonomous = []
    empty = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake, empty, unrelated, autonomous=True)
    assert "teacher" not in _enum(first_request(seen, start))
    decision = decision_of(empty)
    assert decision is None or "teacher" not in [o["name"] for o in decision["offered"]]


def test_network_user_never_gets_the_agent_when_the_owner_closes_it(services, tmp_path, monkeypatch):
    from engine.domains.framework import registry
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.tools.framework.access_guard import check_restricted_call

    services.settings.teacher.network_users = False
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "fammi un piano di lezione e delle flashcard da ripassare", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "domain agent (Teacher" not in json.dumps(request["messages"]) and '"teacher"' not in request["schemas"]
    assert "teach_due" not in request["schemas"]
    registry.install(services)
    tool = services.tools.get("teach_due")
    assert tool.keyword_only and tool.owner_only
    network = _context(services, "c", restricted=True)
    assert "reserved to the owner" in asyncio.run(check_restricted_call(tool, {}, network))
    closed = _context(services, restricted=True)
    closed.user_id = "lan-user"
    report, _ = asyncio.run(run_specialist("teacher", "quiz me", closed))
    assert report.startswith("Unknown agent")


def test_network_user_is_offered_the_teacher_with_their_own_data_only(services, tmp_path, monkeypatch):
    """teacher.network_users (default on): a LAN user's turn offers the agent; its tools pass the access guard but a
    path to the owner's files is refused, a file of the user's own chat is allowed; learner data are per user; the
    agent has no memory tool and no tool that reaches the computer; teach_due stays out of the LAN user's main loop."""
    from engine.domains.framework import registry
    from engine.tools.framework.access_guard import check_restricted_call
    from engine.tools.framework.registry import COMPUTER_ACCESS_GROUPS
    from engine.domains.humanities.teacher.tools import TeachLearnerTool, TeachReadingTool

    assert services.settings.teacher.network_users is True
    assert registry.usable(_agent(), services.settings, True, "lan-user")
    assert not registry.usable(_agent(), services.settings, True, None)            # a guest is never a network user
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"teacher"})
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "fammi un piano di lezione e delle flashcard da ripassare", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "teacher" in _enum(request) and "teach_due" not in request["schemas"]

    # the owner's files: refused; a file attached to the user's own chat: allowed
    owner_file = tmp_path / "owner_notes.txt"
    owner_file.write_text("the owner's private notes", encoding="utf-8")
    own = services.settings.paths.files_dir / conversation["id"] / "lesson.txt"
    own.parent.mkdir(parents=True, exist_ok=True)
    own.write_text("Photosynthesis turns light into chemical energy.", encoding="utf-8")
    network = _context(services, conversation["id"], restricted=True)
    network.user_id = "lan-user"
    reading = TeachReadingTool()
    refused = asyncio.run(check_restricted_call(reading, {"action": "measure", "path": str(owner_file)}, network))
    assert refused and "path not allowed" in refused
    arguments = {"action": "measure", "path": str(own)}
    assert asyncio.run(check_restricted_call(reading, arguments, network)) is None
    assert _run(reading, arguments, network).ok

    # learner data: the owner's profile is not the network user's
    owner = _context(services)
    assert _run(TeachLearnerTool(), {"action": "update", "fields": {"goals": "owner secret goal"}}, owner).ok
    theirs = _run(TeachLearnerTool(), {"action": "get"}, network)
    assert theirs.ok and "owner secret goal" not in theirs.output

    # no memory tool, nothing that reaches the computer, no owner-only tool among the agent's own
    agent = _agent()
    assert not {"remember", "recall", "forget", "search_memory"} & set(agent.tools)
    tools = [services.tools.get(name) for name in agent.tools if services.tools.get(name) is not None]
    assert not [t.name for t in tools if t.group in COMPUTER_ACCESS_GROUPS or t.owner_only]
    assert not [f().name for f in agent.agent_tools if f().owner_only]


def test_main_loop_tool_keyword_only(services):
    from engine.domains.framework import registry

    registry.install(services)
    selector = services.tool_selector
    assert selector._keyword_only("teach_due")
    for text in ("quali flashcard da ripassare ho?", "cosa devo ripassare oggi?", "what should I review today",
                 "le carte da ripassare", "spaced repetition due cards"):
        assert "teach_due" in selector._optional_keyword_tools(text.lower()), text
    for text in ("what is the weather?", "a flash of light", "ripassare la vernice", "review this pull request"):
        assert "teach_due" not in selector._optional_keyword_tools(text.lower())
    assert services.permissions.policy_for("teach_due") == "auto"
    assert services.permissions.policy_for("teach_cards") == "auto"


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("teach_plan", "auto")
    context = _context(services)
    start = len(seen)
    fake.scripts = [call("teach_plan", action="lesson", topic="frazioni", minutes=60, audience="preteen",
                         model="gradual_release"),
                    {"message": {"content": "Here is the lesson."}, "done": True}]
    report, _ = asyncio.run(run_specialist("teacher", "a 60-minute lesson on fractions for 12-year-olds", context))
    assert report == "Here is the lesson."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"teach_plan", "teach_course", "teach_cards", "teach_quiz", "teach_memory", "teach_reading",
            "teach_sources", "teach_learner", "create_diagram", "web_search", "math"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Teacher" agent' in system
    assert "## Method (Teacher)" in system and "Myths you never teach" in system
    assert "Wikimedia Commons (online)" in system and "yt-dlp" in system
    assert "When the learner is CarlEgid itself" in system
    assert "Your scope: teaching method" in system and "never for solving the learner's problems" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "Lesson plan: frazioni (60 min, preteen, gradual_release)" in result and "I do" in result


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_missing_messages_per_os():
    from engine.domains.framework import dependencies

    for dep in _agent().dependencies:
        for os_name in ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            command = dependencies.install_command(dep, os_name)
            assert command and f"`{command}`" in text and "Do not install it yourself" in text and dep.licence in text
    deps = {d.key: d for d in _agent().dependencies}
    assert "winget install yt-dlp.yt-dlp" == dependencies.install_command(deps["yt_dlp"], "windows")
    assert "pip install genanki" in dependencies.install_command(deps["genanki"], "macos")


def test_apkg_and_youtube_say_not_installed(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.humanities.teacher.tools import TeachCardsTool, TeachSourcesTool

    monkeypatch.setattr(dependencies, "_engine_module", lambda name: False)
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    context = _context(services)
    assert _run(TeachCardsTool(), {"action": "create", "deck": "Vocab",
                                   "cards": [{"front": "cane", "back": "dog"}]}, context).ok
    out = _run(TeachCardsTool(), {"action": "export", "deck": "Vocab", "format": "apkg"}, context)
    assert not out.ok and "genanki is not installed: ask the user to install it" in out.output
    assert "'anki'" in out.output                                                 # the TSV export needs nothing
    out = _run(TeachSourcesTool(), {"action": "transcript", "url": "https://www.youtube.com/watch?v=abc"}, context)
    assert not out.ok and "yt-dlp is not installed" in out.output


# --------------------------------------------------------------------------- #
# Open sources: declared before any contact
# --------------------------------------------------------------------------- #

def test_sources_declared_then_searched(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.humanities.teacher import sources
    from engine.domains.humanities.teacher.tools import TeachSourcesTool

    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        return httpx.Response(200, json={"query": {"search": [{"title": "Frazione (matematica)", "snippet": "x"}]}})

    monkeypatch.setattr(sources, "TRANSPORT", httpx.MockTransport(handler))
    events = []
    out = _run(TeachSourcesTool(), {"action": "search", "query": "frazioni", "sources": ["wikipedia", "youtube"]},
               _context(services, interactive=False, events=events))
    assert out.ok and hosts == ["it.wikipedia.org"]
    data = json.loads(out.output)
    assert data["results"]["wikipedia"][0]["url"].endswith("Frazione_(matematica)")
    assert "yt-dlp is not installed" in data["errors"]["youtube"]
    declared = json.dumps([getattr(e, "data", {}) for e in events], default=str)
    assert "Wikipedia (online)" in declared and "YouTube through yt-dlp (online)" in declared
    assert not _run(TeachSourcesTool(), {"action": "search", "query": "x", "sources": ["myspace"]},
                    _context(services)).ok


# --------------------------------------------------------------------------- #
# The tools end to end
# --------------------------------------------------------------------------- #

def test_course_tool_create_progress_export(services):
    from engine.domains.humanities.teacher.tools import TeachCourseTool
    from tests.unit.domains.humanities.teacher.test_teacher_engine import LESSONS

    tool = TeachCourseTool()
    context = _context(services)
    out = _run(tool, {"action": "create", "title": "Python per ragazzi", "goal": "a game", "lessons": LESSONS,
                      "start": "2026-10-12", "weekdays": ["mon", "thu"]}, context)
    assert out.ok and "Course saved as 'python_per_ragazzi'" in out.output and "Checkpoint: Basi" in out.output
    again = _run(tool, {"action": "create", "title": "Python per ragazzi", "goal": "a game", "lessons": LESSONS,
                        "start": "2026-10-12"}, context)
    assert "python_per_ragazzi_2" in again.output                                  # never overwritten
    assert _run(tool, {"action": "add_material", "course": "python_per_ragazzi", "lesson": "a",
                       "material": {"title": "Video", "url": "https://pt/v/1", "licence": "CC BY"}}, context).ok
    out = _run(tool, {"action": "done", "course": "python_per_ragazzi", "lesson": "Variabili", "score": 90}, context)
    assert '"done": 1' in out.output and '"next": "Cicli"' in out.output
    files = [_run(tool, {"action": "export", "course": "python_per_ragazzi", "format": f}, context).files[0]
             for f in ("html", "md", "ics")]
    assert [f.suffix for f in files] == [".html", ".md", ".ics"]
    assert all(f.parent == context.workspace / "outputs" for f in files)
    assert "https://pt/v/1" in files[0].read_text() and "BEGIN:VCALENDAR" in files[2].read_text()
    assert "no course" in _run(tool, {"action": "show", "course": "nope"}, context).output


def test_cards_tool_fsrs_review_and_exports(services):
    from engine.domains.humanities.teacher.tools import TeachCardsTool, TeachDueTool

    tool = TeachCardsTool()
    context = _context(services)
    out = _run(tool, {"action": "create", "deck": "Inglese", "cards": [
        {"front": "cane", "back": "dog"}, {"front": "gatto", "back": "cat"}, {"front": "Cane", "back": "dog"}]},
        context)
    assert "2 cards added" in out.output                                           # the duplicate skipped
    due = json.loads(_run(tool, {"action": "due", "deck": "Inglese"}, context).output)
    assert due["new_today"] == 2 and "back" not in json.dumps(due["cards"])          # fronts only
    out = _run(tool, {"action": "review", "deck": "Inglese", "grades": "c1=good\nc2=again"}, context)
    reviewed = json.loads(out.output)["reviewed"]
    assert reviewed[0]["stability_days"] == 3.7145 and reviewed[1]["stability_days"] == 0.4872
    assert "dog" in out.output                                                     # the back after the grade
    stats = json.loads(_run(tool, {"action": "stats", "deck": "Inglese"}, context).output)
    assert stats["new"] == 0 and stats["scheduler"].startswith("FSRS-4.5")
    for fmt, suffix in (("anki", ".txt"), ("csv", ".csv"), ("html", ".html")):
        exported = _run(tool, {"action": "export", "deck": "Inglese", "format": fmt}, context)
        assert exported.ok and exported.files[0].suffix == suffix
    assert "#separator:tab" in _run(tool, {"action": "export", "deck": "Inglese"}, context).files[0].read_text()
    assert "Nothing due today" in _run(TeachDueTool(), {}, context).output          # both graded today
    _run(tool, {"action": "add", "deck": "Inglese", "cards": [{"front": "casa", "back": "house"}]}, context)
    assert '"new": 1' in _run(TeachDueTool(), {}, context).output
    assert not _run(tool, {"action": "review", "deck": "Inglese", "card": "c9", "grade": "good"}, context).ok


def test_cards_import_from_apkg(services, tmp_path):
    from engine.domains.humanities.teacher.tools import TeachCardsTool
    from tests.unit.domains.humanities.teacher.test_teacher_engine import make_apkg

    package = make_apkg(tmp_path / "french.apkg", [(("chien", "dog"), "fr"), (("chat", "cat"), "fr")])
    out = _run(TeachCardsTool(), {"action": "import", "deck": "Francese", "path": str(package)}, _context(services))
    assert out.ok and "Imported 2 cards from the Anki package" in out.output


def test_cards_import_from_tsv(services, tmp_path):
    from engine.domains.humanities.teacher.tools import TeachCardsTool

    source = tmp_path / "vocab.txt"
    source.write_text("#separator:tab\nuno\tone\tnumbers\ndue\ttwo\n", encoding="utf-8")
    out = _run(TeachCardsTool(), {"action": "import", "deck": "Numeri", "path": str(source)}, _context(services))
    assert out.ok and "Imported 2 cards" in out.output


def test_quiz_tool_key_hidden_grade_and_exports(services):
    from engine.domains.humanities.teacher.tools import TeachLearnerTool, TeachQuizTool
    from tests.unit.domains.humanities.teacher.test_teacher_engine import QUESTIONS

    tool = TeachQuizTool()
    context = _context(services)
    bad = _run(tool, {"action": "create", "title": "x", "questions": [{"kind": "mcq", "question": "q",
                                                                        "options": ["a"], "answer": "a"}]}, context)
    assert not bad.ok and "at least 2 options" in bad.output
    out = _run(tool, {"action": "create", "title": "Scienze", "questions": QUESTIONS}, context)
    assert out.ok and "Tevere" not in out.output and '"answer"' not in out.output
    graded = json.loads(_run(tool, {"action": "grade", "quiz": "scienze", "answers": {"1": "B", "2": "vero"}},
                             context).output)
    assert graded["score"] == 2.0 and graded["questions"][3]["right_answer"] == "Roma; Tevere"
    _run(tool, {"action": "grade", "quiz": "scienze", "answers": {"1": "A"}}, context)
    assert '"difficulty_p"' in _run(tool, {"action": "analyse", "quiz": "scienze"}, context).output
    for fmt in ("gift", "moodle_xml", "aiken", "html", "worksheet"):
        assert _run(tool, {"action": "export", "quiz": "scienze", "format": fmt}, context).ok
    progress = json.loads(_run(TeachLearnerTool(), {"action": "progress"}, context).output)
    assert progress["mean_score"] is not None and progress["streak_days"] == 1


def test_learner_profile_and_forget_asks_first(services):
    from engine.domains.humanities.teacher.tools import TeachLearnerTool

    tool = TeachLearnerTool()
    context = _context(services)
    out = _run(tool, {"action": "update", "learner": "Anna", "fields": {"level": "terza media",
                                                                        "interests": "calcio, minecraft"}}, context)
    assert out.ok and '"minecraft"' in out.output
    assert not _run(tool, {"action": "update", "fields": {"password": "x"}}, context).ok
    _run(tool, {"action": "update", "learner": "Anna", "fields": {"subjects": {"matematica": "base"}}}, context)
    _run(tool, {"action": "update", "learner": "Anna", "fields": {"subjects": {"inglese": "B1"}}}, context)
    assert json.loads(_run(tool, {"action": "get", "learner": "Anna"}, context).output)["subjects"] == {
        "matematica": "base", "inglese": "B1"}
    assert _run(tool, {"action": "misconception", "learner": "Anna", "text": "heavier objects fall faster"},
                context).ok
    profile = json.loads(_run(tool, {"action": "get", "learner": "Anna"}, context).output)
    assert profile["misconceptions"][0]["text"] == "heavier objects fall faster"
    assert tool.requires_confirmation({"action": "forget"}, context)
    assert not tool.requires_confirmation({"action": "get"}, context)
    assert "trash" in _run(tool, {"action": "forget", "learner": "Anna"}, context).output
    assert json.loads(_run(tool, {"action": "get", "learner": "Anna"}, context).output)["level"] == ""


def test_memory_reading_and_plan_tools(services, tmp_path):
    from engine.domains.humanities.teacher.tools import TeachMemoryTool, TeachPlanTool, TeachReadingTool

    context = _context(services)
    memory = TeachMemoryTool()
    assert '"matches": true' in _run(memory, {"action": "major_check", "number": "3141",
                                              "words": ["meta", "rete"]}, context).output
    assert _run(memory, {"action": "palace_create", "name": "Casa", "loci": ["porta", "divano", "lampada"]},
                context).ok
    assert _run(memory, {"action": "palace_place", "name": "Casa", "items": ["latte", "pane"]}, context).ok
    assert '"percent": 50.0' in _run(memory, {"action": "palace_test", "name": "Casa",
                                              "answers": ["latte", "uova"]}, context).output
    assert not _run(memory, {"action": "palace_create", "name": "X", "loci": ["a"]}, context).ok
    text = tmp_path / "brano.txt"
    text.write_text("Il gatto dorme sul divano. " * 30, encoding="utf-8")
    reading_tool = TeachReadingTool()
    assert '"words": 150' in _run(reading_tool, {"action": "measure", "path": str(text)}, context).output
    page = _run(reading_tool, {"action": "rsvp", "path": str(text), "wpm": 300}, context)
    assert page.ok and page.files[0].suffix == ".html" and "0.5 min at 300 wpm" in page.output
    assert '"wpm": 238' in _run(reading_tool, {"action": "speed", "words": 476, "seconds": 120}, context).output
    plan = TeachPlanTool()
    out = _run(plan, {"action": "schedule", "topics": ["Algebra", "Geometria"], "exam": "2026-12-01",
                      "start": "2026-11-01", "ics": True}, context)
    assert out.ok and out.files[0].suffix == ".ics"
    out = _run(plan, {"action": "focus", "minutes": 60, "task": "Capitolo 3"}, context)
    assert out.ok and out.files[0].read_text().count("Capitolo 3") >= 1
    assert '"grade": 10.0' in _run(plan, {"action": "rubric", "criteria": ["A", "B"], "scale": "four",
                                          "scores": {"A": 4, "B": "Exemplary"}}, context).output
