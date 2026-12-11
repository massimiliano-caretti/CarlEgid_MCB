"""
Delegation round I183-I190 (engine/agents/delegation):

  I183 brief      the sub-agent's first message carries the user's request verbatim, attachments, Intent Contract,
                  earlier messages and language within a budget; off / no turn = the task alone (byte-identical)
  I184 outcome    status / steps / tool errors header, acceptance check, ONE retry as a continuation (never fast)
  I185 offers     chosen / ignored / other per offered agent, regenerate = misroute signal, tie-break lines, report
  I186 eval       the case file is valid and the offline grading works
  I187 guided     "delegate it" for one agent offered by a file (a trigger: stronger recommendation), off = as before
  I188 budget     steps per effort, agent minimum, configured value, context cap; no model swap below deep effort
  I189 resume     continue=<run> continues a kept run of the turn; at most MAX_KEPT_RUNS; dropped at turn end
  I190 nested     declared helpers only, depth 1, steps charged to the caller, off = no delegation tool
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup
from tests.unit.domains.framework.test_framework_on_demand import _only_test_agents, _turn
from tests.unit.agents.chat.test_workflow_examples import MODEL, call

PROJECT_DIR = Path(__file__).resolve().parents[4]


def _settings(**agent):
    return SimpleNamespace(agent=SimpleNamespace(**agent))


def _turn_state(**fields):
    from engine.agents.delegation.turn import DelegationTurn, FileRef

    defaults = {"request_text": "Calcola il pH della soluzione nel file campione.csv e fammi un PDF",
                "attachments": [FileRef("campione.csv", "/tmp/chat/campione.csv")],
                "earlier": ["Ieri ho preparato una soluzione di acido acetico", "Era 0,1 M"],
                "language": "it", "effort": "normal"}
    defaults.update(fields)
    return DelegationTurn(**defaults)


def _contract(**fields):
    from engine.agents.intent.contract import IntentContract

    return IntentContract(**fields)


def _context(services, project=None, delegation=None, effort="normal"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    conversation = services.conversations.create_conversation(model=MODEL)
    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          project_root=project)
    context.effort = effort
    context.delegation = delegation
    return context


# --------------------------------------------------------------------------- #
# Switches
# --------------------------------------------------------------------------- #

def test_switch_defaults_and_retry_policy():
    from engine.agents.delegation import options
    from engine.core.settings import AgentSettings

    defaults = AgentSettings()
    assert (defaults.delegation_brief, defaults.delegation_acceptance, defaults.delegation_retry,
            defaults.delegation_outcomes, defaults.delegation_guided, defaults.delegation_model_residency,
            defaults.delegation_resume, defaults.nested_delegation) == (True, True, "auto", True, "files_mentions",
                                                                         True, False, True)
    auto = _settings(delegation_retry="auto")
    assert [options.retry_allowed(auto, e) for e in ("fast", "normal", "deep", "heavy")] == [False, True, True, True]
    assert options.retry_allowed(_settings(delegation_retry="on"), "fast")
    assert not options.retry_allowed(_settings(delegation_retry="off"), "deep")
    assert not options.retry_allowed(_settings(delegation_retry="on", delegation_acceptance=False), "deep")
    assert options.guided_mode(_settings(delegation_guided=False)) == "off"
    assert options.guided_mode(_settings(delegation_guided="nonsense")) == "files_mentions"
    assert options.guided_mode(_settings()) == "files_mentions" and options.resume_enabled(_settings()) is False


# --------------------------------------------------------------------------- #
# I183 brief
# --------------------------------------------------------------------------- #

def test_brief_carries_the_users_context():
    from engine.agents.delegation.brief import TITLE, build_brief, context_section

    contract = _contract(goal="pH of the sample", constraints=["no internet"], success_criteria=["a PDF report"],
                         unknowns=["temperature"], clarify="ask")
    turn = _turn_state(intent=lambda: contract)
    brief = build_brief("compute the pH", turn, _settings(delegation_brief=True), 32768)
    assert brief.startswith("compute the pH\n\n" + TITLE)
    assert 'User\'s request (verbatim):\n"""\nCalcola il pH della soluzione nel file campione.csv' in brief
    assert "- campione.csv: /tmp/chat/campione.csv" in brief
    assert "- Goal: pH of the sample" in brief and "- Constraints: no internet" in brief
    assert "- Done when: a PDF report" in brief and "temperature" in brief
    assert "Clarify first" not in brief and "ask_user" not in brief            # a sub-agent cannot ask the user
    assert "- Ieri ho preparato una soluzione di acido acetico\n- Era 0,1 M" in brief
    assert "The user writes in Italian" in brief
    # the task already quotes the request (best-of-N, arena): not repeated
    assert "verbatim" not in context_section("do this: " + turn.request_text, turn)


def test_brief_off_or_without_a_turn_is_the_task_alone():
    from engine.agents.delegation.brief import build_brief
    from engine.agents.delegation.turn import DelegationTurn

    assert build_brief("the task", _turn_state(), _settings(delegation_brief=False)) == "the task"
    assert build_brief("the task", None, _settings(delegation_brief=True)) == "the task"
    assert build_brief("the task", DelegationTurn(), _settings(delegation_brief=True)) == "the task"   # nothing to add


def test_brief_budget_cuts_earlier_messages_first_and_keeps_the_request():
    from engine.agents.delegation.brief import brief_budget, context_section
    from engine.llm.context.context_builder import estimate_text_tokens

    assert brief_budget(8192) == 204 and brief_budget(65536) == 600 and brief_budget(1000) == 150
    contract = _contract(goal="g " * 50, constraints=["c " * 40])
    turn = _turn_state(earlier=["older " * 60, "newer " * 60], intent=lambda: contract, request_text="REQ " * 60)
    section = context_section("task", turn, 200)
    assert estimate_text_tokens(section) <= 200
    assert "REQ REQ" in section and "older" not in section
    tiny = context_section("task", _turn_state(request_text="R" * 3000, earlier=[]), 150)
    assert "R" * 100 in tiny and tiny.count("R") < 3000 and "[…]" in tiny


def test_turn_state_from_chat_reads_attachments_and_earlier_messages(services):
    from engine.agents.delegation.turn import MAX_KEPT_RUNS, KeptRun, from_chat

    conversation = services.conversations.create_conversation(model=MODEL)
    chat = conversation["id"]
    for text in ("first", "second", "third"):
        services.conversations.add_message(chat, "user", text)
    services.conversations.add_message(chat, "assistant", "ok")
    services.conversations.add_message(chat, "user", "now with a file",
                                       attachments=[{"name": "a.fit", "path": "/x/a.fit", "id": "f1"}])
    turn = from_chat(services, chat, "now with a file", language="en", effort="deep")
    assert [ref.name for ref in turn.attachments] == ["a.fit"] and turn.attachments[0].path == "/x/a.fit"
    assert turn.earlier == ["second", "third"] and turn.effort == "deep"
    for index in range(MAX_KEPT_RUNS + 2):
        turn.keep_run(KeptRun(f"r-{index}", "x", object()))
    assert turn.kept_run("r-0") is None and turn.kept_run(f"r-{MAX_KEPT_RUNS + 1}") is not None
    turn.close()
    assert turn.kept_run(f"r-{MAX_KEPT_RUNS + 1}") is None


# --------------------------------------------------------------------------- #
# I184 outcome and acceptance
# --------------------------------------------------------------------------- #

def test_outcome_header_per_status():
    from engine.agents.delegation.outcome import SpecialistOutcome, from_loop

    done = SpecialistOutcome("chemistry", "pH 2.88", status="finished", steps=4, max_steps=20, tool_calls=3,
                             failed_calls=1, run_id="chemistry-1", accepted=True)
    header = done.header()
    assert header.startswith("[Delegation outcome] agent chemistry · run chemistry-1 · status COMPLETE · 4/20 steps")
    assert "3 tool calls (1 failed)" in header and "Do NOT present" not in header
    limit = SpecialistOutcome("physics", "I reached the limit", status="step_limit", steps=20, max_steps=20,
                              problems=["it stopped at its step limit before finishing"])
    text = limit.text_for_model(resumable=True)
    assert "INCOMPLETE (stopped at its step limit)" in text and "Do NOT present this as done" in text
    assert "Report of the physics agent:\nI reached the limit" in text and "continue=" not in text   # no run id
    refused = SpecialistOutcome("x", "r", status="finished", accepted=False, run_id="x-2", problems=["no file"])
    assert "DONE BUT NOT ACCEPTED" in refused.header(resumable=True) and "continue='x-2'" in refused.header(True)
    loop = SimpleNamespace(tool_log=[("a", True), ("b", False)], steps=7, stop_reason="strategy_stop",
                           _config=SimpleNamespace(max_steps=9))
    outcome = from_loop("y", loop, "rep", [], computing={"b"})
    assert (outcome.status, outcome.steps, outcome.max_steps, outcome.failed_calls, outcome.computed) == \
        ("stuck", 7, 9, 1, False)
    assert from_loop("y", loop, "rep", []).computed is None


def test_acceptance_deterministic_checks(tmp_path):
    from engine.agents.delegation.acceptance import (computing_tools, deterministic_problems, retry_steps,
                                                     worth_judging)
    from engine.agents.delegation.outcome import SpecialistOutcome

    produced = tmp_path / "report.pdf"
    produced.write_text("x")
    empty = tmp_path / "empty.csv"
    empty.write_text("")
    good = SpecialistOutcome("c", f"Saved {produced}.", files=[produced], computed=True)
    assert deterministic_problems(good, criteria=["a pdf report"], task="write the pdf",
                                  numbers_must_be_computed=True) == []
    bad = SpecialistOutcome("c", f"pH 2.88 and 4.76, see {tmp_path}/ghost.png", files=[empty], status="step_limit",
                            computed=False)
    problems = deterministic_problems(bad, criteria=["an xlsx table"], task="make the xlsx table",
                                      numbers_must_be_computed=True)
    joined = " | ".join(problems)
    assert "step limit" in joined and "empty.csv is empty" in joined and "ghost.png" in joined
    assert "none of your computing tools" in joined and ".xlsx file" in joined
    assert deterministic_problems(SpecialistOutcome("c", "  "))[0] == "the report is empty"
    dates = SpecialistOutcome("h", "On 4 October 1582 (year 2026)", computed=False)
    assert deterministic_problems(dates, numbers_must_be_computed=True) == []          # no decimals: not judged
    quoted = SpecialistOutcome("s", "Inflation 2.1 and 1.8 per cent", computed=False, sourced=True)
    assert deterministic_problems(quoted, numbers_must_be_computed=True) == []         # read from a source
    only_compute = SpecialistOutcome("c", "pH computed", computed=True)
    assert deterministic_problems(only_compute, criteria=["a PDF report"], task="compute the pH") == []
    assert "read_file" not in computing_tools({"chem_compute"}, {"read_file", "run_python"})
    assert {"chem_compute", "run_python"} <= computing_tools({"chem_compute"}, {"read_file", "run_python"})
    assert not worth_judging("short task", "normal") and worth_judging("short", "normal", ["a pdf"])
    assert not worth_judging("word " * 40, "fast") and worth_judging("word " * 40, "deep")
    assert retry_steps(20) == 6 and retry_steps(2) == 4


def test_acceptance_side_question_verdict():
    from engine.agents.delegation.acceptance import judged_verdict

    class Loop:
        def __init__(self, answer):
            self.answer = answer

        async def side_query(self, request, max_answer_tokens=600):
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

    assert asyncio.run(judged_verdict(Loop('{"ok": false, "problems": ["the PDF is missing"]}'))).problems == \
        ("the PDF is missing",)
    assert asyncio.run(judged_verdict(Loop('{"ok": true, "problems": []}'))).passed
    assert not asyncio.run(judged_verdict(Loop(RuntimeError("down")))).verified     # never a pass (audit #4)


# --------------------------------------------------------------------------- #
# I188 budget and model
# --------------------------------------------------------------------------- #

def test_step_budget():
    from engine.agents.delegation.budget import configured_steps, step_budget

    assert [step_budget(e) for e in ("fast", "normal", "deep", "heavy")] == [8, 20, 35, 35]
    assert step_budget("fast", agent_minimum=12) == 12
    assert step_budget("deep", configured=5) == 5
    assert step_budget("normal", context_tokens=8192) == 8 and step_budget("normal", context_tokens=65536) == 20
    assert step_budget("deep", context_tokens=4096) == 8                     # never below MIN_CAP_STEPS
    settings = SimpleNamespace(agent=SimpleNamespace(specialists={"physics": {"max_steps": "12"}}))
    assert configured_steps(settings, "physics") == 12 and configured_steps(settings, "x") == 0


def test_resident_choice_avoids_a_swap_below_deep_effort():
    from engine.agents.delegation.budget import resident_choice

    chat = SimpleNamespace(name="chat:4b", has_tools=True)
    big = SimpleNamespace(name="big:30b", has_tools=True)
    fits = {"value": False}

    class Residency:
        async def is_resident(self, name):
            return False

        async def fits_alongside(self, name):
            return fits["value"]

    async def get(name):
        return chat if name == "chat:4b" else big

    services = SimpleNamespace(settings=_settings(delegation_model_residency=True), residency=Residency(),
                               models=SimpleNamespace(get=get))
    model, reason = asyncio.run(resident_choice(services, big, "chat:4b", "normal"))
    assert model is chat and reason == "big:30b"
    assert asyncio.run(resident_choice(services, big, "chat:4b", "deep")) == (big, "")
    fits["value"] = True
    assert asyncio.run(resident_choice(services, big, "chat:4b", "normal")) == (big, "")
    fits["value"] = False
    services.settings = _settings(delegation_model_residency=False)
    assert asyncio.run(resident_choice(services, big, "chat:4b", "normal")) == (big, "")


# --------------------------------------------------------------------------- #
# I185 offers, I187 guided
# --------------------------------------------------------------------------- #

def _offer(name, reason, kind="domain"):
    from engine.domains.framework.on_demand import Offer

    return Offer(name, kind, reason, summary=f"domain agent ({name})")


def test_guided_line_and_tie_break_in_the_turn_note():
    from engine.domains.framework.on_demand import GUIDED_FILE_LINE, STRONG_TRIGGER_LINE, Decision, turn_note

    one_file = Decision(offered=[_offer("garmin", "file")])
    plain = turn_note(one_file)
    assert turn_note(one_file, "off", "answer") == plain                      # off: the note as before
    assert turn_note(one_file, "files_mentions", "answer") == plain + "\n" + GUIDED_FILE_LINE.format(name="garmin")
    assert turn_note(one_file, "files_mentions", "explain") == plain          # a question ABOUT the file
    trigger = Decision(offered=[_offer("chemistry", "trigger")])
    assert turn_note(trigger, "files_mentions", "answer").endswith(STRONG_TRIGGER_LINE.format(name="chemistry"))
    assert "delegate it to chemistry with delegate_task" in turn_note(trigger, "all", "answer")
    assert turn_note(Decision(offered=[_offer("x", "similarity")]), "all", "answer") == \
        turn_note(Decision(offered=[_offer("x", "similarity")]))
    two = Decision(offered=[_offer("chemistry", "trigger"), _offer("biology", "trigger")])
    note = turn_note(two, "all", "answer", {"chemistry": "pH and buffers", "biology": "enzymes"})
    assert "When more than one fits, choose by what each one owns:\n- chemistry: pH and buffers\n- biology: enzymes" \
        in note and "delegate it to" not in note                             # two offers: no guided line
    assert turn_note(two, "all", "answer", {}) == turn_note(two)


def test_offer_outcomes_part_and_report():
    from engine.agents.delegation import offers

    turn = _turn_state()
    turn.set_offers([_offer("chemistry", "trigger"), _offer("biology", "similarity")])
    turn.record({"agent": "chemistry", "kind": "domain", "status": "step_limit", "steps": 8, "retried": True,
                 "accepted": False})
    part = offers.turn_part(turn)
    assert [(o["name"], o["outcome"]) for o in part["offers"]] == [("chemistry", "chosen"), ("biology", "other")]
    regen = offers.turn_part(_turn_state(), previous=part, regenerate=True)
    assert regen["signals"] == ["regenerate"] and regen["previous"]["offers"][0]["name"] == "chemistry"
    ignored = _turn_state()
    ignored.set_offers([_offer("garmin", "file")])
    rates = offers.delegation_rates([part, regen, offers.turn_part(ignored)])
    chem = rates["agents"]["chemistry"]
    assert (chem["offered"], chem["chosen"], chem["step_limit"], chem["retried"], chem["misroutes"]) == (1, 1, 1, 1, 1)
    assert rates["agents"]["garmin"]["ignored"] == 1 and rates["reasons"]["file"]["choice_rate"] == 0.0
    report = offers.format_report([part])
    assert "| chemistry | 1 | 1 | 0 | 0 | 100% | 1 | 1 | 1 | 0 | 1 | 1 | 0 |" in report
    assert "No delegation recorded yet." in offers.format_report([])

    class Recorder:
        def __init__(self):
            self.parts, self.decisions = {}, []

        def set_part(self, name, value):
            self.parts[name] = value

        def decision(self, kind, text="", **data):
            self.decisions.append((kind, text))

    recorder = Recorder()
    offers.record(recorder, turn, _settings(delegation_outcomes=False))
    assert recorder.parts == {}
    offers.record(recorder, turn, _settings(delegation_outcomes=True))
    assert recorder.parts["delegation"]["offers"][0]["outcome"] == "chosen"
    assert recorder.decisions[0][1].startswith("offers: chemistry chosen, biology other; delegations: chemistry")
    empty = Recorder()
    offers.record(empty, _turn_state(), _settings(delegation_outcomes=True))
    assert empty.parts == {} and empty.decisions == []                         # nothing offered, nothing delegated


def test_tool_output_off_is_the_old_text_and_resume_parameter():
    from engine.agents.delegation.outcome import SpecialistOutcome
    from engine.tools.orchestration.delegation import DelegateParallelTool, DelegateTaskTool, render_outcome, with_resume

    outcome = SpecialistOutcome("researcher", "the facts", run_id="researcher-1")
    context = SimpleNamespace(services=SimpleNamespace(settings=_settings(delegation_acceptance=False)),
                              delegation_depth=0)
    assert render_outcome(outcome, context) == "Report of the researcher agent:\nthe facts"
    context.services.settings = _settings(delegation_acceptance=True, delegation_resume=True)
    assert "continue='researcher-1'" in render_outcome(outcome, context)
    task, parallel = DelegateTaskTool(), DelegateParallelTool()
    assert "continue" in with_resume(task).input_schema["properties"] and "continue" not in task.input_schema["properties"]
    assert with_resume(parallel) is parallel


# --------------------------------------------------------------------------- #
# I190 helpers
# --------------------------------------------------------------------------- #

def _agent(name, **fields):
    from engine.domains.framework.spec import DomainAgent

    return DomainAgent(name=name, label=name.title(), description=f"{name} test agent", triggers=(f"zz{name}zz",),
                       **fields)


def test_helper_declarations_validated():
    from engine.agents.delegation.helpers import helper_problems
    from engine.domains.framework import registry

    assert helper_problems(registry.all_agents()) == []
    problems = helper_problems([_agent("aa", can_call=("bb", "aa", "ghost", "explorer")), _agent("bb", can_call=("aa",))])
    joined = " | ".join(problems)
    assert "aa lists itself" in joined and "unknown helper 'ghost'" in joined and "unknown helper 'explorer'" in joined
    assert "aa and bb call each other" in joined
    assert registry.validate(_agent("cc", can_call=("Bad Name",))) == ["can_call 'Bad Name': not a valid helper name"]
    declared = {a.name: a.can_call for a in registry.all_agents() if a.can_call}
    assert declared["biology"] == ("bioinformatics",) and declared["physics"] == ("julia",)
    assert all(registry.get(a.name).boundary for a in registry.all_agents())   # every built-in has a tie-break line


@pytest.fixture()
def helper_agents():
    from engine.domains.framework import registry

    caller = registry.register(_agent("tcaller", can_call=("thelper",)))
    helper = registry.register(_agent("thelper"))
    yield caller, helper
    registry.unregister("tcaller")
    registry.unregister("thelper")


def test_helpers_for_depth_setting_and_disabled(services, helper_agents):
    from engine.agents.delegation.helpers import helper_allowed, helpers_for, remaining_steps, charge
    from engine.domains.framework.registry import domain_run

    caller, _ = helper_agents
    context = _context(services)
    assert helpers_for(caller, context) == ["thelper"]
    run = domain_run("tcaller", context)
    tool = next(t for t in run.extra_tools if t.name == "delegate_task")
    assert tool.input_schema["properties"]["agent"]["enum"] == ["thelper"] and "isolated" not in tool.input_schema["properties"]
    context.delegation_depth = 1
    assert helpers_for(caller, context) == [] and not any(t.name == "delegate_task" for t in domain_run("tcaller", context).extra_tools)
    context.delegation_depth = 0
    services.settings.agent.domain_agents_disabled = ["thelper"]
    assert helpers_for(caller, context) == []
    services.settings.agent.domain_agents_disabled = []
    services.settings.agent.nested_delegation = False
    assert domain_run("tcaller", context).helpers == ()
    services.settings.agent.nested_delegation = True
    sub = SimpleNamespace(delegation_depth=1, delegation_helpers=("thelper",))
    assert helper_allowed(sub, "thelper") and not helper_allowed(sub, "chemistry")
    assert not helper_allowed(SimpleNamespace(delegation_depth=2, delegation_helpers=("thelper",)), "thelper")
    assert helper_allowed(SimpleNamespace(delegation_depth=0), "anything")
    loop = SimpleNamespace(_config=SimpleNamespace(max_steps=10), steps=3, external_steps=0)
    assert remaining_steps(loop) == 7 and remaining_steps(None) is None
    charge(loop, 4)
    assert loop.external_steps == 4 and remaining_steps(loop) == 3


def test_julia_helper_only_when_julia_is_found(services, monkeypatch):
    from engine.agents.delegation import helpers
    from engine.domains.framework import registry

    context = _context(services)
    monkeypatch.setattr(helpers, "_julia_found", lambda settings: False)
    assert helpers.helpers_for(registry.get("physics"), context) == []
    monkeypatch.setattr(helpers, "_julia_found", lambda settings: True)
    assert helpers.helpers_for(registry.get("physics"), context) == ["julia"]


# --------------------------------------------------------------------------- #
# Runs with the scripted model
# --------------------------------------------------------------------------- #

def test_specialist_gets_the_brief_and_off_is_byte_identical(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist_outcome

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    turn = _turn_state(request_text="Trova i prezzi dei biglietti per Salone del Libro")
    fake.scripts = [{"message": {"content": "Prices: 20 EUR."}, "done": True}]
    start = len(seen)
    outcome = asyncio.run(run_specialist_outcome("researcher", "find ticket prices", _context(services, project, turn)))
    first = seen[start]["messages"][1]["content"]
    assert first.startswith("find ticket prices\n\n## Context from the main agent")
    assert '"""\nTrova i prezzi dei biglietti per Salone del Libro\n"""' in first
    assert outcome.status == "finished" and outcome.report == "Prices: 20 EUR." and outcome.run_id == "researcher-1"

    services.settings.agent.delegation_brief = False
    fake.scripts = [{"message": {"content": "Prices: 20 EUR."}, "done": True}]
    start = len(seen)
    asyncio.run(run_specialist_outcome("researcher", "find ticket prices", _context(services, project, turn)))
    assert seen[start]["messages"][1]["content"].split("\n\n[Context provided by the system")[0] == "find ticket prices"


def _two_step_specialist(services, project):
    """
    The email specialist (few tool schemas: no compaction on the 8k test model) with a 2-step budget and two small
    files to read, one step each.
    """
    services.settings.agent.specialists = {"email": {"max_steps": 2}}
    services.permissions.set_policy("read_file", "auto")
    (project / "a.txt").write_text("alpha", encoding="utf-8")
    (project / "b.txt").write_text("beta", encoding="utf-8")
    return [call("read_file", path=str(project / "a.txt")), call("read_file", path=str(project / "b.txt"))]


def test_step_limit_gets_one_retry_as_a_continuation(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist_outcome

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    reads = _two_step_specialist(services, project)
    turn = _turn_state(effort="normal")
    fake.scripts = reads + [{"message": {"content": "All done: nothing else to list."}, "done": True}]
    start = len(seen)
    outcome = asyncio.run(run_specialist_outcome("email", "read the two notes", _context(services, project, turn),
                                                 accept=True))
    assert outcome.retried and outcome.status == "finished" and outcome.accepted is True
    assert outcome.report == "All done: nothing else to list." and outcome.max_steps == 6 and outcome.tool_calls == 2
    notes = json.dumps([item["messages"] for item in seen[start:]], ensure_ascii=False)
    assert "[Acceptance check of your work" in notes and "it stopped at its step limit" in notes
    assert len({item["messages"][1]["content"] for item in seen[start:]}) == 1     # the same run, same first message
    assert turn.outcomes[-1]["retried"] is True and "retried once" in outcome.header()


def test_a_chat_turn_run_keeps_its_limit_and_reports_what_it_found(services, tmp_path, monkeypatch):
    """Live 2026-10-31: "21/5 steps": 16 of the run, 5 of the retry, and a report saying only that the limit was hit."""
    from engine.agents.specialists.specialist_runner import run_specialist_outcome

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    turn = _turn_state(effort="normal")
    turn.chat_turn = True
    fake.scripts = _two_step_specialist(services, project)

    async def closing(*args, **kwargs):                  # AgentLoop.side_query, no tools
        assert kwargs["tools"] is None
        return {"content": "The notes say alpha and beta; the rest is missing."}

    monkeypatch.setattr(services.ollama, "chat", closing)
    outcome = asyncio.run(run_specialist_outcome("email", "read the two notes", _context(services, project, turn),
                                                 accept=True))
    assert outcome.status == "step_limit" and not outcome.retried and (outcome.steps, outcome.max_steps) == (2, 2)
    assert outcome.report == "The notes say alpha and beta; the rest is missing."
    assert "do not ask this agent again" in outcome.text_for_model()


def test_no_retry_with_fast_effort(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist_outcome

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    turn = _turn_state(effort="fast")
    fake.scripts = _two_step_specialist(services, project)
    outcome = asyncio.run(run_specialist_outcome("email", "read the two notes", _context(services, project, turn),
                                                 accept=True))
    assert outcome.status == "step_limit" and not outcome.retried and outcome.accepted is False
    assert "INCOMPLETE (stopped at its step limit)" in outcome.text_for_model()


def test_nested_helper_runs_at_depth_two_and_charges_the_caller(services, tmp_path, monkeypatch, helper_agents):
    from engine.agents.specialists.specialist_runner import run_specialist_outcome

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("delegate_task", "auto")
    services.settings.agent.specialists = {"tcaller": {"max_steps": 6}}
    turn = _turn_state(request_text="compute it with the helper")
    fake.scripts = [call("delegate_task", agent="thelper", task="compute 6*7"),
                    {"message": {"content": "42"}, "done": True},
                    {"message": {"content": "The helper computed 42."}, "done": True}]
    start = len(seen)
    outcome = asyncio.run(run_specialist_outcome("tcaller", "compute 6*7", _context(services, project, turn),
                                                 accept=True))
    caller_first, helper_first = seen[start], seen[start + 1]
    assert "delegate_task" in caller_first["tools"] and "delegate_task" not in helper_first["tools"]
    schema = next(s for s in json.loads(caller_first["schemas"]) if s["function"]["name"] == "delegate_task")
    assert schema["function"]["parameters"]["properties"]["agent"]["enum"] == ["thelper"]
    assert outcome.report == "The helper computed 42." and outcome.status == "finished"
    helper_outcome = next(o for o in turn.outcomes if o["agent"] == "thelper")
    assert helper_outcome["helper_of"] == "tcaller" and helper_outcome["max_steps"] == 5   # 6 - the caller's step
    result = json.dumps(seen[start + 2]["messages"], ensure_ascii=False)
    assert "[Delegation outcome] agent thelper" in result and "Report of the thelper agent:\\n42" in result


def test_helper_refused_outside_the_declared_list(services, tmp_path, monkeypatch, helper_agents):
    from engine.tools.orchestration.delegation import DelegateTaskTool

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    context = _context(services, project)
    context.delegation_depth, context.delegation_helpers = 1, ("thelper",)
    result = asyncio.run(DelegateTaskTool().run({"agent": "researcher", "task": "x"}, context))
    assert not result.ok and "not one of the helper agents" in result.output


def test_resume_continues_the_same_run(services, tmp_path, monkeypatch):
    from engine.tools.orchestration.delegation import DelegateTaskTool

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.delegation_resume = True
    turn = _turn_state()
    context = _context(services, project, turn)
    fake.scripts = [{"message": {"content": "First answer."}, "done": True}]
    first = asyncio.run(DelegateTaskTool().run({"agent": "researcher", "task": "find A"}, context))
    assert "continue='researcher-1'" in first.output
    fake.scripts = [{"message": {"content": "And the second point is B."}, "done": True}]
    start = len(seen)
    second = asyncio.run(DelegateTaskTool().run({"agent": "researcher", "task": "and the second point?",
                                                 "continue": "researcher-1"}, context))
    assert "And the second point is B." in second.output and "run researcher-1" in second.output
    messages = seen[start]["messages"]
    assert "First answer." in json.dumps(messages) and "[Follow-up from the main agent] and the second point?" in \
        json.dumps(messages)
    third = asyncio.run(DelegateTaskTool().run({"agent": "researcher", "task": "x", "continue": "ghost-9"}, context))
    assert not third.ok and "run ghost-9 cannot be continued (unknown or expired)" in third.output
    assert "Resumable runs of this chat: researcher-1 (researcher," in third.output       # kept on disk (T22)


def test_turn_records_offers_and_guided_note(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies, registry
    from tests.support.samples.domain_agent_sample import AGENT
    from tests.unit.domains.framework.test_framework_domain_agents import _with_delegation

    registry.register(AGENT)
    dependencies.clear_cache()
    try:
        project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
        _only_test_agents(services)
        services.tool_selector.select = _with_delegation(services)
        chat = services.conversations.create_conversation(model=MODEL)
        _turn(runner, fake, chat, "open orion.skyw and count the stars")
        everything = json.dumps(first_request(seen, 0)["messages"], ensure_ascii=False)
        assert 'The request concerns a file of the \\"skywatch\\" agent: delegate it to skywatch' in everything
        run = runner.task_store.runs(chat["id"])[-1]
        part = runner.task_store.state(run["id"]).get("delegation")
        assert part["offers"] == [{"name": "skywatch", "kind": "domain", "reason": "file", "outcome": "ignored"}]

        services.settings.agent.delegation_guided = "off"
        start = len(seen)
        _turn(runner, fake, chat, "open orion.skyw and count the stars")
        # Turn 1's note stays in its message (prefix stable); turn 2's own messages carry no guided note
        messages = first_request(seen, start)["messages"]
        latest = max(i for i, m in enumerate(messages) if m["role"] == "user" and "count the stars" in str(m["content"]))
        assert "The request concerns a file" not in json.dumps(messages[latest:])
    finally:
        registry.unregister(AGENT.name)
        dependencies.clear_cache()


# --------------------------------------------------------------------------- #
# I186 eval
# --------------------------------------------------------------------------- #

def test_delegation_eval_cases_and_offline_grading():
    from tests.support.script_folders import add_script_folders
    add_script_folders("eval")
    import run_delegation_eval as ev
    from engine.domains.framework import registry

    cases = ev.load_cases()
    assert ev.validate_cases(cases, registry.domain_names()) == [] and len(cases) >= 30
    assert {c["kind"] for c in cases} == set(ev.KINDS)
    bad = [{"id": "a", "kind": "x", "message": "", "expect": {"delegate": "ghost", "no_delegation": True}}]
    assert len(ev.validate_cases(bad, {"chemistry"})) == 4
    case = {"id": "c", "kind": "trigger", "message": "m",
            "expect": {"offered": ["chemistry"], "not_offered": ["analyst"], "delegate": "chemistry"}}
    assert ev.grade(case, ["chemistry"], ["chemistry"])["passed"]
    wrong = ev.grade(case, ["chemistry", "analyst"], ["biology"])
    assert not wrong["passed"] and wrong["wrong_agent"] and wrong["checks"]["not_offered"] is False
    assert ev.grade(case, ["chemistry"], [], live=False)["checks"]["delegated"] is None
    assert ev.parse_header("[Delegation outcome] agent x · status INCOMPLETE (stopped at its step limit) · 20/20 steps"
                           " · retried once") == {"status": "step_limit", "retried": True, "steps": 20, "max_steps": 20}
    rows = ev.run_offline([c for c in cases if c["kind"] in ("file", "mention")])
    assert all(row["passed"] for row in rows)
    summary = ev.summarize(rows)
    assert summary["offer_recall"] == 1.0 and summary["delegation_rate_when_expected"] is None
