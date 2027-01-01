"""
Code review of engine/agents (modules m-z) and of the domain-agent framework: one regression test per defect fixed.

  - on_demand: a "re:" trigger with an inline flag broke the combined pattern of the agent (every turn raised);
  - tool_fit: a small-context fit dropped the main-loop tools of a domain agent matched by the request and the
    delegate_task the turn note tells the model to use;
  - domain registry: an unknown effort / a negative max_steps passed the validation; the dependency probes (a
    subprocess per kind) ran on the event loop; the domain agents' prompt told them to install missing libraries;
  - online consents: a damaged entry of data/online_consents.json crashed every online call;
  - project assistant: two saves of the same name could create two entries; a non-text name crashed the tool;
  - task store: a failed checkpoint lost the state parts, the events and the run fields for good;
  - team mode: a role that failed with an exception stayed "running" on the card;
  - tree search: a failure in the search left the Arena record "running";
  - turn trace: a trace file vanishing during the listing (cleanup, broken link) broke the Run page.
"""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import pytest

from engine.agents.tool_choice import tool_fit as F


@pytest.fixture()
def sample():
    from engine.domains.framework import dependencies, registry
    from tests.support.samples.domain_agent_sample import AGENT

    registry.register(AGENT)
    dependencies.clear_cache()
    yield AGENT
    registry.unregister(AGENT.name)
    dependencies.clear_cache()


# --------------------------------------------------------------------------- #
# on_demand
# --------------------------------------------------------------------------- #

def test_inline_flag_trigger_is_ignored_not_fatal():
    from engine.domains.framework import on_demand

    on_demand._compiled.clear()
    candidate = on_demand.Candidate("demo", "demo agent", "domain", triggers=("re:(?i)foo\\d+", "telescope"))
    assert on_demand.trigger_match(candidate, "point the TELESCOPE at m31") == "TELESCOPE"
    assert on_demand.trigger_match(candidate, "foo12") == ""                   # the bad pattern alone is dropped
    good = on_demand.Candidate("demo2", "demo agent", "domain", triggers=("re:\\bngc ?\\d+",))
    assert on_demand.trigger_match(good, "where is NGC 224?") == "NGC 224"


# --------------------------------------------------------------------------- #
# tool_fit
# --------------------------------------------------------------------------- #

class FakeTool:
    def __init__(self, name, size=300):
        self.name = name
        self.description = "x" * size

    def schema(self):
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": {}}}


@pytest.fixture()
def no_sticky():
    F.forget()
    yield
    F.forget()


def test_fit_keeps_run_time_keyword_tools_and_the_offered_delegation(no_sticky):
    tools = [FakeTool(name, 3000) for name in ("read_file", "ha_state", "delegate_task", "generate_music", "math",
                                                "send_email")]
    F.keep_when_fitted(tools[2])
    relevance = {"read_file": 0.9, "ha_state": 0.0, "delegate_task": 0.0, "generate_music": 0.5, "math": 0.4,
                 "send_email": 0.3}

    async def scores(text, names):
        return {name: relevance[name] for name in names}

    selector = SimpleNamespace(relevance=scores,
                               optional_keyword_tools=lambda text: ["ha_state"] if "door" in text else [])
    one = F.request_tokens("m", 0, tools[:1]) - F.call_context.MIN_REPLY_TOKENS
    maximum = 3 * one + F.call_context.MIN_REPLY_TOKENS + 400
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(fit_tools_to_context=True)),
                               ollama=SimpleNamespace(max_context=lambda name: maximum), tool_selector=selector)
    model = SimpleNamespace(name="m", has_tools=True)
    parts = SimpleNamespace(stable="", dynamic="")
    fit = asyncio.run(F.fit_turn(services, model, parts, "is the front door locked?", tools, conversation_id=None,
                                 coding=False, essential=set()))
    kept = [tool.name for tool in fit.tools]
    assert fit.dropped and {"ha_state", "delegate_task", "read_file"} <= set(kept)
    assert fit.budget is not None and {"ha_state", "delegate_task"} <= fit.budget.keep


def test_on_demand_marks_only_the_extended_delegation_copies(services, sample):
    from engine.domains.framework import on_demand

    async def no_embeddings(model, texts):                         # never the real Ollama: triggers decide
        raise ConnectionError("offline")

    services.ollama.embed = no_embeddings
    original = services.tools.get("delegate_task")
    request = SimpleNamespace(restricted=False, user_id=None)
    conversation = services.conversations.create_conversation()
    tools, note = asyncio.run(on_demand.for_turn(services, request, conversation["id"],
                                                 "quali costellazioni vedo stasera col telescopio?", [original], None))
    assert "skywatch" in note and tools[0] is not original
    assert getattr(tools[0], F.KEEP_ATTRIBUTE, False) and not getattr(original, F.KEEP_ATTRIBUTE, False)
    unrelated, _ = asyncio.run(on_demand.for_turn(services, request, conversation["id"], "hello there", [original], None))
    assert unrelated[0] is original


# --------------------------------------------------------------------------- #
# Domain registry
# --------------------------------------------------------------------------- #

def test_validate_refuses_an_unknown_effort_and_negative_steps():
    from engine.domains.framework import registry
    from engine.domains.framework.spec import DomainAgent

    bad = DomainAgent("demo", "Demo", "demo agent", triggers=("demo",), effort="turbo", max_steps=-1)
    problems = " | ".join(registry.validate(bad))
    assert "effort 'turbo'" in problems and "max_steps" in problems
    assert registry.validate(DomainAgent("demo", "Demo", "demo agent", triggers=("demo",), effort="deep")) == []


def test_delegated_domain_run_probes_off_the_loop_and_never_says_install(services, sample, tmp_path, monkeypatch):
    from engine.agents.prompts import prompts
    from engine.domains.framework import dependencies
    from engine.agents.specialists.specialist_runner import run_specialist
    from tests.unit.agents.chat.test_agents_turns import setup
    from tests.unit.domains.framework.test_framework_domain_agents import _context

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    threads = []
    real_check = dependencies.check

    def check(*args, **kwargs):
        threads.append(threading.current_thread() is threading.main_thread())
        return real_check(*args, **kwargs)

    monkeypatch.setattr(dependencies, "check", check)
    start = len(seen)
    fake.scripts = [{"message": {"content": "Done."}, "done": True}]
    report, _ = asyncio.run(run_specialist("skywatch", "what is up tonight?", _context(services, project)))
    assert report == "Done."
    assert threads and threads[0] is False                     # the first (cache-filling) probe: a worker thread
    system = seen[start]["messages"][0]["content"]
    assert prompts.DOMAIN_INSTALL_LINE in system and "use install_package" not in system
    # the built-in specialists keep their prompt byte for byte
    assert prompts.SPECIALIST_INSTALL_LINE == ("- If a tool fails fix the problem and retry; if a library is missing "
                                               "use install_package.")
    assert prompts.SPECIALIST_INSTALL_LINE in prompts.build_specialist_prompt("Role.", tmp_path)


# --------------------------------------------------------------------------- #
# Online consents
# --------------------------------------------------------------------------- #

def test_damaged_consent_entries_are_ignored(tmp_path):
    import json

    from engine.domains.framework.online import SCOPE_ALWAYS, OnlineConsentStore
    from engine.domains.framework.spec import OnlineService

    path = tmp_path / "online_consents.json"
    path.write_text(json.dumps({"owner": {"blink": {"scope": "window", "expires_at": "tomorrow"},
                                          "garmin": {"scope": "always", "granted_at": "x"}}}), encoding="utf-8")
    store = OnlineConsentStore(path)
    assert store.granted(None, "c", "blink") is None and store.granted(None, "c", "garmin") is None
    assert store.list(None) == []
    store.grant(None, "c", OnlineService("garmin", "Garmin", "activities"), SCOPE_ALWAYS)
    assert store.granted(None, "c", "garmin") is not None
    path.write_text(json.dumps({"owner": ["not", "a", "dict"]}), encoding="utf-8")
    assert store.granted(None, "c", "garmin") is None


# --------------------------------------------------------------------------- #
# Project assistant
# --------------------------------------------------------------------------- #

def test_project_memory_save_by_name_is_one_entry_and_name_may_be_any_value(services):
    from engine.agents.specialists.project_assistant import ProjectMemoryStore

    project = services.projects.create(None, "Shared")
    store = ProjectMemoryStore(services.database)
    errors = []

    def save(index):
        try:
            store.save(project["id"], f"we use PostgreSQL {index}", "database", "decision", "database-choice")
        except Exception as exc:                                # pragma: no cover - reported below
            errors.append(exc)

    workers = [threading.Thread(target=save, args=(i,)) for i in range(8)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert not errors and [e["name"] for e in store.list(project["id"])] == ["database-choice"]
    entry = store.save(project["id"], "chapters in British English", "style", "convention", name=42)
    assert entry["name"] == "42"


# --------------------------------------------------------------------------- #
# Task store
# --------------------------------------------------------------------------- #

def test_a_failed_checkpoint_is_written_again_by_the_next_one(services):
    from engine.agents.runs.task_store import TaskRecorder, TaskStore

    conversation = services.conversations.create_conversation()
    store = TaskStore(services.database)
    run_id = store.begin_run(conversation["id"], None, request_text="fix it")
    recorder = TaskRecorder(store, run_id, conversation["id"])
    real_write = store.write
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("database is locked")
        return real_write(*args, **kwargs)

    store.write = flaky
    recorder.set_part("analysis_note", {"text": "the bug is in add"})
    recorder.decision("route", "fast model")
    recorder.checkpoint(steps=3)                                  # fails: nothing may be lost
    assert store.state(run_id) == {} and store.events(run_id) == []
    recorder.checkpoint()                                         # nothing changed since: still written now
    assert store.state(run_id)["analysis_note"] == {"text": "the bug is in add"}
    assert [e["type"] for e in store.events(run_id) if e["kind"] == "decision"] == ["route"]
    assert store.run(run_id)["steps"] == 3


# --------------------------------------------------------------------------- #
# Team mode and tree search: no card left "running"
# --------------------------------------------------------------------------- #

def test_team_role_that_raises_is_failed_not_running(services, tmp_path):
    from engine.agents.specialists.team_mode import run_team
    from tests.unit.agents.specialists.test_curated_memory_team import FIXED, FakeRoles, make_context, tiny_project

    class BrokenVerification(FakeRoles):
        async def verify(self, context, worktree, test_command, test_target):
            raise RuntimeError("pytest crashed")

    project = tiny_project(tmp_path / "proj")
    outcome = asyncio.run(run_team(make_context(services, project), "fix add", roles=BrokenVerification(FIXED)))
    statuses = {role.role: role.status for role in outcome.roles}
    assert "running" not in statuses.values()
    assert statuses["verification"] == "failed" and statuses["reviewer"] == "skipped"
    assert not outcome.merged and outcome.record.status == "failed"


def test_tree_search_failure_marks_the_record_failed(services, tmp_path, monkeypatch):
    from engine.agents.strategy import tree_search as T
    from engine.coding.workspace.worktrees import FileChange, text_hash
    from tests.unit.agents.specialists.test_tree_search import make_context, make_project

    project = make_project(tmp_path / "proj")
    original = (project / "calc.py").read_text()
    base = [FileChange("calc.py", original, "def add(a, b):\n    return b\n", text_hash(original))]

    async def broken(*args, **kwargs):
        raise RuntimeError("scoring crashed")

    monkeypatch.setattr("engine.agents.specialists.arena_runner.running.run_attempt", broken)
    context = make_context(services, project)
    with pytest.raises(RuntimeError):
        asyncio.run(T.run_tree_search(context, "fix add", base, nodes=2, steps=2, budget_s=1000))
    from engine.coding.strategies.arena import arena_store

    records = arena_store(services).for_conversation(context.conversation_id)
    assert records and all(r.status == "failed" for r in records) and "scoring crashed" in records[-1].message


# --------------------------------------------------------------------------- #
# Turn trace
# --------------------------------------------------------------------------- #

def test_list_traces_skips_a_vanished_file(tmp_path, monkeypatch):
    from pathlib import Path

    from engine.agents.runs.turn_trace import list_traces, safe_name

    folder = tmp_path / safe_name("chat")
    folder.mkdir()
    (folder / "a.jsonl").write_text("{}\n", encoding="utf-8")
    (folder / "gone.jsonl").write_text("{}\n", encoding="utf-8")
    real_stat = Path.stat

    def stat(self, *args, **kwargs):
        if self.name == "gone.jsonl":                              # deleted by the cleanup after the listing
            raise FileNotFoundError(self)
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)
    assert [item["name"] for item in list_traces(tmp_path, "chat")] == ["a.jsonl"]
