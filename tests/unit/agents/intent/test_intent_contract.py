"""
Intent Contract (engine/agents/intent): deterministic detectors (positive and negative cases), the note and its
budget, the backward-compatible parser of the requirements answer, on/off guarantee (agent.intent_contract false =
the requirements question and note exactly as before), continuity of a follow-up, contract of non-coding turns,
autonomous turns, and a multi-turn chat through the real ChatRunner.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.agents.modes import requirements as R
from engine.agents.intent import IntentContract, build_contract, note_budget
from engine.agents.intent import detectors as D
from engine.agents.intent.builder import answered_by
from engine.agents.intent.contract import SECTION_TITLE
from engine.llm.context.context_builder import estimate_text_tokens


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# Detectors
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text", [
    "Spiegami cosa fa la funzione parse_date in dates.py",
    "Explain how the cache layer works",
    "Don't change anything, just tell me why parse() is slow",
    "Non modificare nulla, dimmi solo perché fallisce il test",
    "Proponi prima una soluzione, poi vediamo",
    "Propose a fix first",
    "What does the retry decorator in http.py do?",
    "Come funziona il parser di config.py?",
    "Do not make any changes yet, I want to understand the bug",
    "Ne modifie rien, explique-moi seulement le problème",
    "No modifiques nada, solo explícame el error",
])
def test_read_only_positive(text):
    assert D.read_only_of(text)
    assert D.action_of(text) in (D.EXPLAIN, D.PLAN)


@pytest.mark.parametrize("text", [
    "Fix the bug in calc.py. Don't touch anything else.",
    "Don't change anything in utils.py, fix calc.py",
    "Non toccare nient'altro e correggi il bug",
    "Non modificare i file di test, sistema parser.py",
    "Explain why the test fails and fix it",
    "Explain the error and then update the docstring",
    "Make sure there are no changes to the public API",
    "The page should only show active users",
    "Make the config file read-only after saving",
    "Add a column to the users table",
    "Keep the rest unchanged and rename foo to bar",
    "Without changing anything else, add logging to fetch()",
])
def test_read_only_negative(text):
    assert not D.read_only_of(text)


@pytest.mark.parametrize("text, action", [
    ("Send an email to Bob with the report", D.ACT_OUTSIDE),
    ("Please publish the post on the blog", D.ACT_OUTSIDE),
    ("Prenota un tavolo per due stasera", D.ACT_OUTSIDE),
    ("How do I send an email with Python?", D.ANSWER),
    ("Write a script that sends an email every morning", D.CREATE),
    ("Find the bug in parser.py and fix it", D.MODIFY),
    ("Fix the bug in calc.py. Don't touch anything else.", D.MODIFY),
    ("Correggi il bug in calc.py", D.MODIFY),
    ("Crea un nuovo progetto Flask con una pagina di login", D.CREATE),
    ("Research the best Python HTTP library and compare them", D.RESEARCH),
    ("What's the capital of France?", D.ANSWER),
    ("Explain how the cache layer works", D.EXPLAIN),
    ("Post-process the CSV and write the totals", D.CREATE),
])
def test_action_class(text, action):
    assert D.action_of(text) == action


@pytest.mark.parametrize("text, expected", [
    ("Give me only the command to list hidden files", "command_only"),
    ("Solo il comando per vedere i file nascosti", "command_only"),
    ("Rispondi in una frase: cos'è una monade?", "max_sentences:1"),
    ("Answer in two sentences please", "max_sentences:2"),
    ("Summarize it in 3 sentences", "max_sentences:3"),
    ("Explain it in one line", "one_line"),
    ("Show the results as a table", "table"),
    ("Mostrami i risultati in una tabella", "table"),
    ("Give me the whole file updated", "full_file"),
    ("Just the code please, no explanations", "no_explanations"),
    ("Senza spiegazioni, solo il codice", "no_explanations"),
])
def test_answer_format_positive(text, expected):
    assert D.answer_format_of(text) == expected


@pytest.mark.parametrize("text", [
    "Add a column to the users table",
    "Read the whole file and find the bug",
    "Run the command and tell me what happens",
    "Explain the line that fails",
    "The table component renders twice: why?",
])
def test_answer_format_negative(text):
    assert D.answer_format_of(text) is None


def test_answer_language():
    assert D.answer_language_of("Answer in two sentences, in Italian") == "Italian"
    assert D.answer_language_of("Rispondi in inglese per favore") == "English"
    assert D.answer_language_of("Translate this sentence in German") is None      # the task, not the answer language
    assert D.answer_language_of("Write the docs") is None


def test_vague_terms():
    assert D.vague_terms_of("Make load_data faster") == ["faster"]
    assert D.vague_terms_of("Rendi più veloce la funzione load_data") == ["più veloce"]
    assert D.vague_terms_of("Make the code cleaner") == ["cleaner"]
    assert D.vague_terms_of("Make load_data faster, it must take under 200 ms") == []
    assert D.vague_terms_of("Speed up the import: it takes 3 seconds now, target 1 s") == []
    assert D.vague_terms_of("Add a retry to fetch()") == []
    assert D.is_performance_term("faster") and not D.is_performance_term("cleaner")


def test_quoted_commands_and_expected_output():
    commands, expected = D.commands_of(
        "Make sure `python -m tool sample.csv` prints 42 and `pytest -q` passes. The `config` key stays.")
    assert commands == ["python -m tool sample.csv", "pytest -q"]
    assert expected == {"python -m tool sample.csv": "42"}
    commands, expected = D.commands_of("Il comando `npm run build` deve stampare `OK`")
    assert commands == ["npm run build"] and expected == {"npm run build": "OK"}
    commands, _ = D.commands_of("Run this:\n```bash\n$ make test\ncd src\n```\nthanks")
    assert commands == ["make test"]
    assert D.commands_of("Rename `foo` to `bar` in utils.py") == ([], {})      # code names, not commands
    assert D.commands_of("No commands here") == ([], {})
    # prose after "prints" is not an expected output (night trial 2026-12-20, v2/02: "prints `the`")
    assert D.commands_of("Fix it, then make sure `python -m report sample.csv` prints the right totals.") == (
        ["python -m report sample.csv"], {})
    assert D.commands_of("`./run.sh` prints PASSED") == (["./run.sh"], {"./run.sh": "PASSED"})
    assert D.commands_of("`node cli.js` prints hello-world") == (["node cli.js"], {"node cli.js": "hello-world"})
    assert D.commands_of("`python app.py` should print True") == (["python app.py"], {"python app.py": "True"})


def test_examples():
    assert D.examples_of("parse('1h30m') = 5400 and parse('2m') -> 120") == [
        {"input": "parse('1h30m')", "output": "5400"}, {"input": "parse('2m')", "output": "120"}]
    assert D.examples_of("`slugify('Hello World')` returns `'hello-world'`") == [
        {"input": "slugify('Hello World')", "output": "'hello-world'"}]
    assert D.examples_of("con input 'abc' deve restituire 'cba'") == [{"input": "'abc'", "output": "'cba'"}]
    assert D.examples_of("def foo(x) -> int is the signature") == []
    assert D.examples_of("Call fetch() twice and log the result") == []


def test_constraints():
    found = D.constraints_of("Add safe_div to calc.py. Don't touch anything else. Keep the API unchanged. Thanks!")
    assert found == ["Don't touch anything else.", "Keep the API unchanged."]
    assert D.constraints_of("Add safe_div to calc.py.") == []


@pytest.mark.parametrize("text", [
    "Do it for the Y module too", "anche per il modulo Y", "same for orders.py", "Now do the same with export()",
    "e per utils.py?", "Fai lo stesso per la classe Order", "yes", "continua", "do the same for the tests",
])
def test_follow_up_positive(text):
    assert D.is_follow_up(text)


@pytest.mark.parametrize("text", [
    "ok now write a poem about cats please and make it rhyme every line",
    "Write a parser for the log files in logs/",
    "What's the weather tomorrow in Rome?",
    "",
    "Also, " + "a very long new request with many different words " * 4,
])
def test_follow_up_negative(text):
    assert not D.is_follow_up(text)


# --------------------------------------------------------------------------- #
# Contract, note and budget
# --------------------------------------------------------------------------- #

def full_contract(requirements=None) -> IntentContract:
    return IntentContract(
        goal="Make parse_date accept ISO week dates " * 3, action="modify", read_only=False,
        constraints=["Don't touch anything else."] * 1, unknowns=["Which week numbering applies " * 3] * 3,
        assumptions=["Python 3.10 or newer " * 4] * 4, success_criteria=["All tests pass " * 4] * 5,
        commands=["pytest -q", "python -m dates 2024-W01"], expected_outputs={"python -m dates 2024-W01": "2024-01-01"},
        examples=[{"input": "parse('2024-W01')", "output": "date(2024, 1, 1)"}] * 3, answer_format="no_explanations",
        answer_language="Italian", vague_terms=["faster", "cleaner"], source="model", follows_up="Previous goal",
        requirements=requirements)


def test_note_budget_scales_and_caps():
    assert note_budget(None) == 300 and note_budget(0) == 300
    assert note_budget(2048) == 120 and note_budget(8192) == 204 and note_budget(131072) == 400
    contract = full_contract()
    for budget in (120, 204, 300, 400):
        section = contract.section(budget)
        assert section.startswith(SECTION_TITLE) and estimate_text_tokens(section) <= budget + 5
    assert len(contract.section(120)) < len(contract.section(400))
    # Priority: the goal of the previous task and the format survive a tight budget, assumptions come last
    tight = contract.section(120)
    assert "Continues the previous task" in tight and "Assumptions" not in tight


def test_note_keeps_the_requirements_block_first_and_unchanged():
    requirements = R.deterministic_requirements("Add safe_div to calc.py. Don't touch anything else.")
    contract = build_contract("Add safe_div to calc.py. Don't touch anything else. Answer with no explanations.",
                              requirements=requirements, coding=True)
    note = contract.note()
    assert note.startswith(requirements.note() + "\n\n" + SECTION_TITLE)
    assert "Answer format: no explanations" in note
    # Nothing new beyond the checklist: the note IS the checklist (no Intent section)
    plain = build_contract("Add safe_div to calc.py. Don't touch anything else.", requirements=requirements, coding=True)
    assert plain.note() == requirements.note()


def test_note_lines_of_detection_only_fields():
    contract = build_contract("Spiegami perché `pytest -q` fallisce e rendi più veloce load_data(); "
                              "parse('1h') = 3600", coding=True)
    section = contract.section()
    assert "Action: explain (read-only requested" not in section or contract.read_only
    assert "Vague goal 'più veloce': measure a baseline before changing" in section
    assert "Commands to verify at the end: `pytest -q`" in section
    assert "Examples: parse('1h') -> 3600" in section
    read_only = build_contract("Spiegami cosa fa parse_date in dates.py, non modificare nulla")
    assert read_only.read_only and "Action: explain (read-only requested" in read_only.section()


def test_state_round_trip():
    contract = full_contract()
    restored = IntentContract.from_state(contract.to_state())
    assert restored.to_state() == IntentContract.from_state(restored.to_state()).to_state()
    assert restored.goal == contract.goal and restored.expected_outputs == contract.expected_outputs
    assert len(restored.unknowns) == 3 and len(restored.assumptions) == 4 and len(restored.success_criteria) == 5
    assert IntentContract.from_state({"action": "nonsense"}).action == "answer"
    assert IntentContract.from_state(None).goal == ""
    assert {row["kind"] for row in contract.summary_rows()} == {"assumption", "unknown"}
    assert IntentContract().summary_rows() == []


# --------------------------------------------------------------------------- #
# Model part: same side question, backward-compatible parser
# --------------------------------------------------------------------------- #

LONG = ("Refactor the storage layer in store.py so that every query goes through one helper with retries, "
        "log every retry with the attempt number, keep the public API unchanged because other teams import it, "
        "and do not touch the migrations folder at all. The helper must be covered by unit tests that "
        "simulate a locked database, and the docstrings must be written in English like the rest of the code.")


def test_parser_backward_compatible():
    plain = "1. One helper\n2. Keep the public API unchanged"
    assert R.split_contract_lines(plain) == (plain, {})
    answer = ("1. One helper\n- GOAL: retries everywhere\n2. Keep the public API unchanged\n**UNKNOWN:** max retries\n"
              "ASSUME: 3 retries\nASSUME: none\nDONE WHEN: tests pass\nGOAL:\nNOTE: whatever")
    rest, fields = R.split_contract_lines(answer)
    assert R.parse_model_list(rest) == ["One helper", "Keep the public API unchanged"]
    assert fields == {"goal": "retries everywhere", "unknowns": ["max retries"], "assumptions": ["3 retries"],
                      "success_criteria": ["tests pass"]}


def test_extraction_prompt_off_is_exactly_the_old_one_and_on_asks_for_the_contract_lines():
    asked = []

    async def ask(prompt, max_tokens):
        asked.append(prompt)
        return "1. One helper with retries\n2. Keep the public API unchanged\nGOAL: one retrying helper\nUNKNOWN: x"

    off = run(R.extract_requirements(LONG, ask))
    assert asked[0] == R.EXTRACTION_REQUEST.format(plan="", max=R.MAX_REQUIREMENTS, request=R.prose_of(LONG).strip())
    assert off.source == "model" and [i.text for i in off.items][:2] == ["One helper with retries",
                                                                        "Keep the public API unchanged"]
    fields: dict = {}
    on = run(R.extract_requirements(LONG, ask, contract_fields=fields))
    assert asked[1].startswith("[Requirements]") and "GOAL:" in asked[1] and "DONE WHEN:" in asked[1]
    assert [i.text for i in on.items] == [i.text for i in off.items]          # same checklist
    assert fields == {"goal": "one retrying helper", "unknowns": ["x"]}
    assert len(asked) == 2                                                    # one question per extraction


def test_model_fields_are_capped_and_answered_unknowns_dropped():
    fields = {"goal": "retrying helper", "unknowns": ["Should migrations be touched?", "Maximum number of retries",
                                                     "Backoff strategy", "Log format", "Timeout value"],
              "assumptions": [f"a{i} assumption" for i in range(7)], "success_criteria": [f"c{i} ok" for i in range(9)]}
    contract = build_contract(LONG, model_fields=fields, coding=True)
    assert contract.source == "model" and contract.goal == "retrying helper"
    assert "Should migrations be touched?" not in contract.unknowns      # the request answers it
    assert len(contract.unknowns) == 3 and len(contract.assumptions) == 4 and len(contract.success_criteria) == 5
    assert answered_by("the migrations folder", LONG) and not answered_by("Which database engine?", LONG)


# --------------------------------------------------------------------------- #
# Continuity
# --------------------------------------------------------------------------- #

def test_follow_up_inherits_goal_and_constraints_new_request_starts_fresh():
    first = build_contract("Add safe_div to calc.py. Don't touch anything else. Only the command, no explanations.",
                           coding=True)
    follow = build_contract("Do the same for utils.py too", previous=first, coding=True)
    assert follow.follows_up == first.goal and "Don't touch anything else." in follow.constraints
    assert follow.action == first.action == D.MODIFY and follow.answer_format == first.answer_format
    assert "Continues the previous task" in follow.section()
    chained = build_contract("anche per orders.py", previous=follow, coding=True)
    assert chained.follows_up == first.goal                                 # the root task, not "Do the same..."
    fresh = build_contract("Write a parser for the log files in logs/ with tests", previous=first, coding=True)
    assert not fresh.follows_up and "Don't touch anything else." not in fresh.constraints
    # A proposal approved with "now do it" does not stay read-only
    proposal = build_contract("Propose a fix first for the bug in calc.py")
    approved = build_contract("ok now do it for calc.py", previous=proposal)
    assert proposal.read_only and not approved.read_only and approved.action != D.EXPLAIN


# --------------------------------------------------------------------------- #
# The loop: one note, on/off, non-coding contract, autonomous
# --------------------------------------------------------------------------- #

async def _prompt():
    from engine.agents.prompts.prompts import PromptParts
    return PromptParts("You are a test agent.", "time: now")


def make_loop(services, request, coding=True, stream_to_user=True):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}
    services.memory_planner.options_for = options_for
    model = ModelInfo(name="m", capabilities=["tools"], context_length=8192)
    context = ToolContext(conversation_id="chat-intent", model_name="m", services=services, emit=emit)
    return AgentLoop(services, AgentConfig(model=model, tools=[], coding=coding, initial_analysis=False,
                                           stream_to_user=stream_to_user),
                     EphemeralTranscript(request, 32768), context, lambda: _prompt())


def test_loop_note_off_is_the_checklist_on_merges_once(services, monkeypatch):
    monkeypatch.setattr("engine.coding.analysis.localization.turn.prepare_turn", _no_localization)
    request = "Add safe_div to calc.py. Don't touch anything else. `safe_div(1, 0)` returns None."
    services.settings.agent.intent_contract = False
    off = make_loop(services, request)
    run(off.prepare_requirements(request))
    assert off.intent is None and off._pending_notes[0] == off.requirements.note()
    services.settings.agent.intent_contract = True
    on = make_loop(services, request)
    run(on.prepare_requirements(request))
    assert on.intent is not None and on.intent.requirements is on.requirements
    note = on._pending_notes[0]
    assert note.startswith(on.requirements.note()) and "Examples: safe_div(1, 0) -> None" in note
    on._note_requirements()
    on._flush_notes()
    assert sum(SECTION_TITLE in text for text in on._pending_notes) <= 1     # never repeated


async def _no_localization(loop, request_text, **options):
    return None


def test_non_coding_contract_is_deterministic_and_noted_once(services):
    request = "Tell me in two sentences, in Italian, why the sky is blue during the day and red at sunset please"
    loop = make_loop(services, request, coding=False)
    loop.prepare_intent(request)
    assert loop.intent.answer_format == "max_sentences:2" and loop.requirements is None
    assert loop._pending_notes == [loop.intent.note(loop._intent_budget())]
    assert "Answer format: at most 2 sentences; answer in Italian" in loop._pending_notes[0]
    loop.prepare_intent(request)
    assert len(loop._pending_notes) == 1
    quiet = make_loop(services, "Tell me why the sky is blue during the day and red at sunset, with details", coding=False)
    quiet.prepare_intent("Tell me why the sky is blue during the day and red at sunset, with details")
    assert quiet.intent is not None and quiet._pending_notes == []          # nothing new: no note at all
    services.settings.agent.intent_contract = False
    off = make_loop(services, request, coding=False)
    off.prepare_intent(request)
    assert off.intent is None and off._pending_notes == []


def test_sub_agents_are_autonomous(services):
    sub = make_loop(services, "Explain how parse works", coding=False, stream_to_user=False)
    sub.prepare_intent("Explain how parse works in parser.py, step by step, without changing anything please")
    assert sub.intent.autonomous
    main = make_loop(services, "x", coding=False)
    assert not main.intent_is_autonomous()


def test_automations_are_autonomous(services):
    from engine.assistant.scheduler.scheduler_service import RunningJob

    captured = []

    class Runner:
        async def stream_turn(self, request):
            captured.append(request)
            yield 'data: {"type": "token", "text": "Backups fine."}\n\n'
            yield 'data: {"type": "done"}\n\n'                              # the end every real stream has
    from engine.assistant.scheduler.scheduler_service import SchedulerService

    scheduler = SchedulerService(services, None)
    scheduler._runner = Runner()
    run(scheduler.run_agent_task({"conversation_id": None, "title": "Backups", "user_id": None,
                                           "prompt": "Check the backups"}, RunningJob("t1", "Backups", "agent", None)))
    assert captured and captured[0].autonomous


# --------------------------------------------------------------------------- #
# MULTI-TURN through the real ChatRunner
# --------------------------------------------------------------------------- #

FIRST = ("Add a safe_div function to calc.py that returns None when the divisor is zero, so that callers can check "
         "the result instead of catching ZeroDivisionError everywhere in the code base, which today is repeated in "
         "many modules and makes the callers hard to read. For example "
         "`safe_div(1, 0)` returns `None` and `safe_div(6, 3)` returns `2.0`. Don't touch anything else. "
         "Keep the public API unchanged. At the end `python -m pytest -q` must pass.")
SECOND = "Do the same for utils.py too"
THIRD = ("Tell me in two sentences, in Italian, why the sky is blue during the day and red at sunset, "
         "with a simple explanation for a child please")


def contract_runner(services):
    from tests.unit.agents.strategy.test_requirements_attempts import offline_runner

    runner, fake = offline_runner(services)
    plain_chat = fake.chat

    async def chat(model, messages, tools=None, think=None, options=None, **kwargs):
        last = str(messages[-1]["content"]) if messages else ""
        if last.startswith("[Requirements]"):
            fake.side_questions.append(last)
            return {"content": "1. Add safe_div to calc.py returning None for a zero divisor\n"
                               "2. Don't touch anything else\n3. Keep the public API unchanged\n"
                               "GOAL: safe division helper in calc.py\nASSUME: integer inputs are fine\n"
                               "UNKNOWN: whether safe_div should log\nDONE WHEN: python -m pytest -q passes"}
        return await plain_chat(model, messages, tools=tools, think=think, options=options, **kwargs)
    services.ollama.chat = chat
    return runner, fake


def user_texts(calls):
    return [str(m["content"]) for m in calls[-1] if m["role"] == "user"]


def test_multi_turn_chat_with_contract(services):
    from tests.unit.agents.strategy.test_requirements_attempts import MODEL, drain, write_call
    from engine.agents.chat.runner import ChatTurnRequest

    runner, fake = contract_runner(services)

    async def turn(conversation_id, message, script, **options):
        fake.scripts = script
        before = len(fake.calls)
        events = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=message,
                                                                model=MODEL, language="en", **options)))
        return events, fake.calls[before:]

    async def scenario():
        events1, calls1 = await turn(None, FIRST, [
            write_call("calc.py", "def div(a, b):\n    return a / b\n\n\ndef safe_div(a, b):\n"
                                  "    return None if b == 0 else a / b\n"),
            {"message": {"content": "Done: safe_div added."}, "done": True}], verification="light")
        conversation_id = events1[0]["conversation"]["id"]
        events2, calls2 = await turn(conversation_id, SECOND, [
            write_call("utils.py", "def safe_mod(a, b):\n    return None if b == 0 else a % b\n"),
            {"message": {"content": "Done for utils.py."}, "done": True}], verification="light")
        events3, calls3 = await turn(conversation_id, THIRD, [
            {"message": {"content": "Il cielo è blu... Al tramonto è rosso..."}, "done": True}])
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation_id, (events1, events2, events3), (calls1, calls2, calls3)

    conversation_id, events, calls = run(scenario())
    for turn_events in events:
        assert turn_events[-1]["type"] == "done"
        assert not [e for e in turn_events if e["type"] == "error"]
    # Turn 1: ONE side question carried the contract lines; one note = checklist + Intent section
    contract_questions = [q for q in fake.side_questions if q.startswith("[Requirements]")]
    assert len(contract_questions) == 1 and "GOAL:" in contract_questions[0]
    texts1 = user_texts(calls[0])
    notes1 = [t for t in texts1 if t.startswith(R.NOTE_TITLE)]
    assert len(notes1) == 1 and sum(SECTION_TITLE in t for t in texts1) == 1
    note1 = notes1[0]
    assert "1. Add safe_div to calc.py returning None for a zero divisor" in note1
    assert "Goal: safe division helper in calc.py" in note1
    assert "Examples: safe_div(1, 0) -> None; safe_div(6, 3) -> 2.0" in note1
    assert "Commands to verify at the end: `python -m pytest -q`" in note1
    assert "Assumptions (state them in the final answer): integer inputs are fine" in note1
    assert texts1.index(note1) == next(i for i, t in enumerate(texts1) if FIRST in t) + 1   # right after the request
    reports = [e["file"] for e in events[0] if e["type"] == "attachment" and e["file"].get("kind") == "delivery_report"]
    if reports:
        assert {"kind": "assumption", "text": "integer inputs are fine"} in reports[-1]["limits"]
    # Turn 2: short follow-up, inherits goal + constraints (deterministic: no new side question)
    texts2 = user_texts(calls[1])
    intent2 = [t for t in texts2[texts2.index(next(t for t in texts2 if SECOND in t)):] if SECTION_TITLE in t]
    assert len(intent2) == 1
    assert "Continues the previous task: safe division helper in calc.py" in intent2[0]
    assert "Don't touch anything else." in intent2[0]
    assert len([q for q in fake.side_questions if q.startswith("[Requirements]")]) == 1
    # Turn 3: non-coding, new request: fresh contract with the answer format
    texts3 = user_texts(calls[2])
    intent3 = [t for t in texts3[texts3.index(next(t for t in texts3 if THIRD in t)):] if SECTION_TITLE in t]
    assert len(intent3) == 1 and "Answer format: at most 2 sentences; answer in Italian" in intent3[0]
    assert "Continues the previous task" not in intent3[0]
    # Turn 1's note is still rendered byte-identical in the next turn (prefix stable)
    assert any(note1 in t for t in texts2), [t[:80] for t in texts2]
    # The contract is saved with the run (resume, continuity); questions stay possible by default
    run_state = runner.task_store.state(runner.task_store.runs(conversation_id)[0]["id"])
    assert run_state["intent"]["goal"] == "safe division helper in calc.py" and not run_state["intent"]["autonomous"]


def test_multi_turn_off_is_the_old_behaviour(services):
    from tests.unit.agents.strategy.test_requirements_attempts import MODEL, drain, write_call
    from engine.agents.chat.runner import ChatTurnRequest

    services.settings.agent.intent_contract = False
    runner, fake = contract_runner(services)

    async def scenario():
        fake.scripts = [write_call("calc.py", "def safe_div(a, b):\n    return None if b == 0 else a / b\n"),
                        {"message": {"content": "Done."}, "done": True}]
        events = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=None, message=FIRST, model=MODEL,
                                                                language="en", verification="light")))
        conversation_id = events[0]["conversation"]["id"]
        fake.scripts = [{"message": {"content": "Il cielo..."}, "done": True}]
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=SECOND, model=MODEL,
                                                       language="en", verification="light")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation_id

    conversation_id = run(scenario())
    question = next(q for q in fake.side_questions if q.startswith("[Requirements]"))
    assert question == R.EXTRACTION_REQUEST.format(plan="", max=R.MAX_REQUIREMENTS, request=R.prose_of(FIRST).strip())
    assert not any(SECTION_TITLE in str(m.get("content")) for messages in fake.calls for m in messages)
    for run_info in runner.task_store.runs(conversation_id):
        assert "intent" not in runner.task_store.state(run_info["id"])


def test_freeze_memory_does_not_make_a_turn_autonomous(services):
    from tests.unit.agents.strategy.test_requirements_attempts import MODEL, drain
    from engine.agents.chat.runner import ChatTurnRequest

    runner, fake = contract_runner(services)

    async def one(autonomous):
        fake.scripts = [{"message": {"content": "Il cielo..."}, "done": True}]
        events = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=None, message=THIRD, model=MODEL,
                                                                language="en", freeze_memory=True,
                                                                autonomous=autonomous)))
        conversation_id = events[0]["conversation"]["id"]
        return runner.task_store.state(runner.task_store.runs(conversation_id)[-1]["id"])["intent"]

    assert run(one(False))["autonomous"] is False                 # evaluation with frozen memory: questions possible
    assert run(one(True))["autonomous"] is True


def test_autonomous_contract_says_nobody_can_answer():
    from engine.agents.intent.contract import AUTONOMOUS_LINE

    contract = IntentContract(goal="Write the email", autonomous=True)
    assert contract.informative() and AUTONOMOUS_LINE in contract.note()
    assert AUTONOMOUS_LINE not in IntentContract(goal="Write the email", read_only=True).note()
