"""
Custom agents offered to delegate_task only when relevant (agent.custom_agents_delegate: on_demand,
engine/domains/framework/on_demand.py):

  - matching: triggers (whole words, several languages, "re:" patterns), files (attached or written, extensions and
    globs), an explicit "@name" for domain agents, similarity with a clear margin over the reference median (unsure
    band recorded, not offered), at most MAX_OFFERS, the strongest reasons first;
  - agent files: the optional `triggers` / `files` keys are read, exported and never change what the agent may do;
  - modes: false / true keep their behaviour, on_demand lists nothing in the stable prompt;
  - ChatRunner, multi-turn: an unrelated turn is byte-identical to the setting off (prompt and tool schemas); a
    matching turn gets the agent in the turn note only, IDENTICAL for every request of the turn, with the tool schemas
    of the unrelated turns; the next unrelated turn is back to the plain prompt; the decision is on the run page; an explicit "@name"
    still makes the agent the agent of the whole turn; the delegated agent runs with its allowlist.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from tests.unit.agents.chat.test_agents_turns import first_request, new_chat, setup, stable, this_turn
from tests.unit.agents.chat.test_workflow_examples import MODEL, bag_of_words, call

AGENT = """---
name: reviewer
description: reviews code for bugs
tools: [Read, Grep]
triggers: [code review, revisione del codice, "re:\\\\bbug ?hunt"]
files: ["*.diff", .patch]
---
Look for bugs only. Never rewrite code.
"""


def fake_services(vectors=None):
    async def embed(model, texts):
        return [vectors[t] for t in texts] if vectors is not None else bag_of_words(texts)
    return SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                           ollama=SimpleNamespace(embed=embed))


# --------------------------------------------------------------------------- #
# Matching
# --------------------------------------------------------------------------- #

def test_triggers_files_and_mentions():
    from engine.domains.framework.on_demand import Candidate, decide, file_match, file_names_in, mentioned, trigger_match

    reviewer = Candidate("reviewer", "", triggers=("code review", "revisione del codice", "re:\\bbug ?hunt"),
                         files=("*.diff", ".patch"))
    assert trigger_match(reviewer, "Please do a Code   Review of this") == "Code   Review"
    assert trigger_match(reviewer, "fai una revisione del codice") == "revisione del codice"
    assert trigger_match(reviewer, "time for a bughunt") == "bughunt"
    assert trigger_match(reviewer, "a codereview") == ""                         # whole words only
    assert file_names_in("apply ~/x/fix_01.PATCH and 3.5 then") == ["fix_01.patch"]
    assert file_match(reviewer, ["fix.patch"]) == "fix.patch" and file_match(reviewer, ["notes.txt"]) == ""
    assert mentioned("@skywatch look up") == "skywatch" and mentioned("hi @agent:skywatch now") == "skywatch"
    assert mentioned("mail me at a@b.com") == ""
    sky = Candidate("skywatch", "", kind="domain", triggers=("telescope",))
    decision = asyncio.run(decide(fake_services(), [reviewer, sky], "@skywatch check changes.diff with the telescope",
                                  files=[]))
    # the agent named with @ is the only offer: the file of another agent does not add a second one
    assert [(o.name, o.reason) for o in decision.offered] == [("skywatch", "mention")]
    decision = asyncio.run(decide(fake_services(), [reviewer, sky], "check changes.diff with the telescope"))
    assert [(o.name, o.reason) for o in decision.offered] == [("reviewer", "file"), ("skywatch", "trigger")]
    # a custom agent named with @ is the agent of the whole turn (custom/turn.py), not a mention offer
    custom = Candidate("helper", "", triggers=("zzz",))
    assert asyncio.run(decide(fake_services(), [custom], "@helper hi")).offered == []


def test_similarity_needs_a_clear_margin_over_the_reference():
    """agent.similarity_offers: legacy, the fixed margin (the calibrated rule: test_similarity_calibration.py)."""
    from engine.domains.framework import on_demand
    from engine.domains.framework.on_demand import Candidate, decide

    request = "which stars can I see tonight"
    vectors = {request[:on_demand.QUERY_CHARS]: [1.0, 0.0], "astronomy agent": [0.95, 0.31], "cooking agent": [0.6, 0.8],
               "garden agent": [0.66, 0.75], "ref a": [0.0, 1.0], "ref b": [0.1, 1.0], "ref c": [0.6, 0.8]}
    candidates = [Candidate("astro", "astronomy agent"), Candidate("cook", "cooking agent"),
                  Candidate("garden", "garden agent")]
    on_demand._vectors.clear()
    services = fake_services(vectors)
    services.settings.agent = SimpleNamespace(similarity_offers="legacy")
    decision = asyncio.run(decide(services, candidates, request, reference_texts=["ref a", "ref b", "ref c"]))
    assert decision.names == ["astro"] and decision.offered[0].reason == "similarity"
    assert decision.reference is not None and decision.scores["astro"] > decision.reference + on_demand.MARGIN
    # garden sits just under the bar: unsure, recorded, not offered
    bar = max(on_demand.MIN_SIMILARITY, decision.reference + on_demand.MARGIN)
    assert decision.scores["garden"] < bar
    assert [o.name for o in decision.unsure] == ["garden"] and decision.scores["garden"] >= bar - on_demand.MARGIN / 2
    # no embeddings: only deterministic matches
    async def broken(model, texts):
        raise RuntimeError("no embedding model")
    services = fake_services()
    services.ollama.embed = broken
    assert asyncio.run(decide(services, candidates, request)).offered == []


def test_at_most_max_offers_strongest_first():
    from engine.domains.framework.on_demand import MAX_OFFERS, Candidate, decide

    candidates = [Candidate(f"a{i}", "", triggers=("orbit",)) for i in range(5)] + [Candidate("f", "", files=(".fit",))]
    decision = asyncio.run(decide(fake_services(), candidates, "orbit of run.fit"))
    assert len(decision.offered) == MAX_OFFERS and decision.offered[0].name == "f"


def test_agent_file_triggers_and_files_round_trip():
    from engine.agents.custom.definition import parse_agent_file, render_agent_file

    definition = parse_agent_file(AGENT)
    assert definition.triggers == ("code review", "revisione del codice", "re:\\bbug ?hunt")
    assert definition.files == ("*.diff", ".patch") and definition.ignored == ()
    assert definition.tools == ("read_file", "search_code")                       # unchanged: they only offer it
    again = parse_agent_file(render_agent_file(definition))
    assert again.triggers == definition.triggers and again.files == definition.files
    assert parse_agent_file("---\nname: x\ntriggers: a, b\n---\nbody").triggers == ("a", "b")


def test_delegation_modes():
    from engine.agents.custom.turn import delegation_mode

    def settings(value, custom=True):
        return SimpleNamespace(agent=SimpleNamespace(custom_agents=custom, custom_agents_delegate=value))
    assert [delegation_mode(settings(v)) for v in (False, True, "on_demand", "on-demand", "true", "false", None)] == \
        ["off", "always", "on_demand", "on_demand", "always", "off", "off"]
    assert delegation_mode(settings("on_demand", custom=False)) == "off"


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def _only_test_agents(services):
    """The built-in domain agents (BUILTIN_MODULES) stay out of these tests: with the bag-of-words test embeddings
    their similarity to any sentence is noise. Only the agents of the tests (sample / custom) are compared."""
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"skywatch"})


def _select_with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "run_tests",
                                                      "delegate_task")]
    return select


def _turn(runner, fake, conversation, message, scripts=None, **options):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    fake.scripts = list(scripts or [{"message": {"content": "Done."}, "done": True}])
    return asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message=message, model=MODEL, language="en", verification="light",
        **options))))


def _requests(seen, start):
    return [item for item in seen[start:]
            if not str(item["messages"][-1].get("content") or "").startswith("[Before using the tools]")]


def _enum(item):
    """
    The agents this request may delegate to beyond the built-in specialists: the helper enum of a sub-agent's run
    (its own fixed delegate_task), otherwise the agents the turn note offers (the main loop's delegate_task schema has
    no per-turn enum: the offers are named only in the note of the turn's own request).
    """
    agent = _agent(item)
    if "enum" in agent:
        return list(agent["enum"])
    from engine.llm.context.context_builder import TURN_NOTE_LABEL

    notes = [str(m.get("content") or "") for m in item["messages"]
             if m.get("role") == "user" and TURN_NOTE_LABEL in str(m.get("content") or "")]
    if not notes or "## Agents available for this request (delegate_task)" not in notes[-1]:
        return []
    section = notes[-1].split("## Agents available for this request (delegate_task)", 1)[1].split("\n## ", 1)[0]
    names = [line[2:].split(":", 1)[0].strip() for line in section.splitlines()
             if line.startswith("- ") and ":" in line and " " not in line[2:].split(":", 1)[0].strip()]
    return list(dict.fromkeys(names))                     # the tie-break lines repeat the names


def _agent(item):
    delegate = next(s for s in json.loads(item["schemas"]) if s["function"]["name"] == "delegate_task")
    return delegate["function"]["parameters"]["properties"]["agent"]


def _whole(item, *ids):
    return stable(json.dumps(item["messages"], ensure_ascii=False), *ids)


def _home_agent(tmp_path):
    folder = tmp_path / "home" / ".agents" / "agents"
    folder.mkdir(parents=True)
    (folder / "reviewer.md").write_text(AGENT, encoding="utf-8")


def test_unrelated_turn_byte_identical_and_matching_turn_fixed(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _home_agent(tmp_path)
    _only_test_agents(services)
    services.tool_selector.select = _select_with_delegation(services)
    # The code review below is a coding turn: its own think tool (agent.think_tool auto, small model without thinking)
    # is not part of the offer this test is about, so the schemas compared stay those of the selector
    services.settings.agent.think_tool = "off"
    services.settings.agent.coding_single_plan = False   # the same: a coding turn drops update_working_memory
    unrelated = "tell me about the history of rome please"
    services.settings.agent.custom_agents_delegate = False             # the default is true (2026-11-06)
    services.settings.agent.coding_agent_offers = "all"     # the code review below is a coding turn: offers as any turn
    off_chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, off_chat, unrelated)
    off = first_request(seen, 0)

    services.settings.agent.custom_agents_delegate = "on_demand"
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    plain = first_request(seen, start)
    ids = (off_chat["id"], chat["id"])
    assert plain["schemas"] == off["schemas"] and "enum" not in _agent(plain)
    assert _whole(plain, *ids) == _whole(off, *ids)                               # byte-identical (prompt and note)

    # A matching turn with two requests (a tool call, then the answer): the same note in both, and the very same tool
    # schemas as the unrelated turns (the offer is named only in the turn note: the prefix never changes)
    start = len(seen)
    _turn(runner, fake, chat, "please do a code review of calc.py",
          scripts=[call("read_file", path="calc.py"), {"message": {"content": "Reviewed."}, "done": True}])
    requests = _requests(seen, start)
    assert len(requests) >= 2
    assert all(r["schemas"] == off["schemas"] for r in requests)
    notes = [r["messages"][0]["content"] for r in requests]
    assert len(set(notes)) == 1
    everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
    assert "## Agents available for this request (delegate_task)" in everything
    assert "- reviewer: custom agent: reviews code for bugs" in everything
    carrying = [[m["content"] for m in r["messages"] if "## Agents available" in str(m.get("content"))] for r in requests]
    assert all(len(c) == 1 for c in carrying) and len({c[0] for c in carrying}) == 1   # the same turn note each time
    assert "## Specialist agents" not in notes[0] or "- reviewer" not in notes[0]   # never in the stable list
    runs = runner.task_store.runs(chat["id"])
    decisions = [e for e in runner.task_store.events(runs[-1]["id"]) if e.get("type") == "on_demand_agents"]
    assert decisions and decisions[0]["offered"][0]["name"] == "reviewer" and decisions[0]["offered"][0]["reason"] == "trigger"

    # Next unrelated turn of the same chat: back to the plain schema, no listing
    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert "Agents available for this request" not in json.dumps(this_turn(after["messages"], unrelated))


def test_mention_still_makes_the_agent_of_the_turn_and_delegation_runs(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.tools.framework.base import ToolContext

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.custom_agents_delegate = "on_demand"
    conversation = new_chat(services, project)
    _turn(runner, fake, conversation, "@reviewer what does average do in calc.py?")
    agent = first_request(seen, 0)
    assert '## Custom agent "reviewer" [agent file:' in agent["messages"][0]["content"]
    assert "Agents available for this request" not in json.dumps(agent["messages"])   # not offered to itself

    async def emit(event):
        return None

    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          project_root=project)
    start = len(seen)
    fake.scripts = [{"message": {"content": "No bugs."}, "done": True}]
    report, _ = asyncio.run(run_specialist("reviewer", "check calc.py", context))
    assert report == "No bugs." and set(seen[start]["tools"]) == {"read_file", "search_code"}


def test_always_mode_unchanged(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _home_agent(tmp_path)
    _only_test_agents(services)
    services.tool_selector.select = _select_with_delegation(services)
    services.settings.agent.custom_agents_delegate = True
    chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, chat, "tell me about the history of rome please")
    request = first_request(seen, 0)
    assert "enum" not in _agent(request)                                          # the names: in the prompt only
    assert "- reviewer: custom agent: reviews code for bugs" in request["messages"][0]["content"]
    assert "Agents available for this request" not in json.dumps(request["messages"])


def test_precompile_fills_the_trigger_cache_for_the_first_turn():
    """Engine start compiles the triggers in a thread: the first turn's Agent Gate found them compiled (264 ms)."""
    from engine.domains.framework import on_demand as od

    candidate = od.Candidate(name="weather_x", description="", kind="domain", triggers=("previsioni del tempo", "re:meteo\\w*"))
    od._compiled.pop(candidate.triggers, None)
    assert od.precompile([candidate]) == 1 and candidate.triggers in od._compiled
    assert od.trigger_hits(candidate, "Le previsioni del tempo e il meteorologo") == ["previsioni del tempo", "meteorologo"]
