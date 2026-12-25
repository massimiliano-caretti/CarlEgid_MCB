"""
Intent Contract wave 2: names checked against the repository index (P7), references resolved before the turn (P12)
and the decision to ask ONE targeted question (P8). Asking too much is a regression: most cases here are negative.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from engine.agents.intent import IntentContract, build_contract
from engine.agents.intent import clarify
from engine.agents.intent.clarify import ASK, ASSUME
from engine.agents.intent.contract import SECTION_TITLE
from engine.agents.intent.resolve import (ReferenceContext, Resolution, check_names, last_error, mentions,
                                          resolve_references)
from engine.integrations.editor_context import EditorContext

PARSING = ("import re\n\n\nclass Ledger:\n    def total(self):\n        return 0\n\n\n"
           "def parse_date(text):\n    \"\"\"Parse a date.\"\"\"\n    return text.strip()\n\n\n"
           "def parse_amount(text):\n    return float(text)\n")


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A small project with a COMPLETE repository index (built here, never by the code under test)."""
    from engine.coding import repo_index

    monkeypatch.setenv("CARLEGID_REPO_INDEX_DIR", str(tmp_path / "index"))
    root = tmp_path / "proj"
    (root / "ledger").mkdir(parents=True)
    (root / "ledger" / "parsing.py").write_text(PARSING)
    (root / "ledger" / "__init__.py").write_text("")
    (root / "main.py").write_text("from ledger.parsing import parse_date\n\n\ndef main():\n    print(parse_date(' x '))\n")
    (root / "data.csv").write_text("a,b\n1,2\n")
    index = repo_index.get_index(root)
    index.refresh()
    assert index.complete
    yield root, index
    repo_index.forget(root)


def _line_of(name: str) -> int:
    return next(i for i, line in enumerate(PARSING.splitlines(), start=1) if f"def {name}(" in line)


# --------------------------------------------------------------------------- #
# P7: names checked against the index
# --------------------------------------------------------------------------- #

def test_found_symbols_and_files_become_compact_refs(project):
    root, index = project
    result = check_names("Fix `parse_date` so that it accepts ISO dates; see parsing.py and main.py", root, index=index)
    assert f"`parse_date` = ledger/parsing.py:{_line_of('parse_date')}" in result.refs
    assert "`parsing.py` = ledger/parsing.py" in result.refs
    assert not any(ref.startswith("`main.py`") for ref in result.refs)     # found where named: nothing to add
    assert result.unknowns == [] and result.anchors == 3


def test_existing_index_is_used_but_never_built(project, tmp_path):
    root, _index = project
    assert check_names("Fix `parse_date` please", root).refs == [f"`parse_date` = ledger/parsing.py:{_line_of('parse_date')}"]
    other = tmp_path / "fresh"
    other.mkdir()
    (other / "tool.py").write_text("def run_all():\n    pass\n")
    from engine.coding import repo_index
    result = check_names("Fix `run_al` in tool.py and `ghost.py`", other)
    # no index: only file names are checked (bounded listing); symbols are not looked up, nothing is built
    assert repo_index.get_index(other, create=False) is None
    assert result.unknowns == [] and "`ghost.py`: not found in the project" in result.refs


def test_close_match_is_one_unknown_no_match_only_noted(project):
    root, index = project
    result = check_names("Why does `parse_dat` crash? Also check `parse_amout` and `frobnicate_all`", root, index=index)
    assert len(result.unknowns) == 1
    unknown = result.unknowns[0]
    assert "`parse_dat` not found — did you mean `parse_date` (ledger/parsing.py)?" in unknown
    assert "`parse_amout` not found — did you mean `parse_amount` (ledger/parsing.py)?" in unknown
    assert "`frobnicate_all`: not found in the project" in result.refs        # remark only, never a question
    typo_file = check_names("Look at parsng.py", root, index=index)
    assert typo_file.unknowns == ["`parsng.py` not found — did you mean `ledger/parsing.py`?"]


@pytest.mark.parametrize("text", [
    "Add a function `square(x)` to main.py",
    "Create helpers.py with a function slugify_title(text)",
    "Aggiungi una funzione chiamata `somma_tutto` in main.py",
    "Rename parse_date to parse_iso_date",
    "Write a new class called `LedgerWriter`",
])
def test_names_the_request_creates_are_not_looked_up(project, text):
    root, index = project
    result = check_names(text, root, index=index)
    assert result.unknowns == []
    assert not any("not found" in ref for ref in result.refs), result.refs


def test_mentions_skip_code_blocks_and_file_stems():
    names = [m.name for m in mentions("In math_utils.py call `helper_one`:\n```python\nother_name()\n```")]
    assert names == ["math_utils.py", "helper_one"]


# --------------------------------------------------------------------------- #
# P12: references resolved before the turn
# --------------------------------------------------------------------------- #

def editor_at(root: Path, line: int, text: str = "") -> EditorContext:
    return EditorContext(workspace=str(root), file=str(root / "ledger" / "parsing.py"), language="python",
                         selection={"start_line": line, "end_line": line + 1, "text": text})


def test_this_function_from_the_editor_selection_and_cursor(project):
    root, index = project
    line = _line_of("parse_date") + 1
    selected = resolve_references("What does this function return for an empty string?",
                                  ReferenceContext(editor=editor_at(root, line, "return text.strip()"),
                                                   project_root=root, index=index))
    assert selected.refs == ["'this function' = ledger/parsing.py:parse_date (selection in the editor)"]
    cursor = resolve_references("Spiegami questa funzione", ReferenceContext(editor=editor_at(root, line),
                                                                              project_root=root, index=index))
    assert cursor.refs == ["'questa funzione' = ledger/parsing.py:parse_date (cursor in the editor)"]
    the_file = resolve_references("Add type hints to this file", ReferenceContext(editor=editor_at(root, 1),
                                                                                  project_root=root, index=index,
                                                                                  action="modify"))
    assert the_file.refs == ["'this file' = ledger/parsing.py (active in the editor)"] and not the_file.unknowns


def test_this_function_without_any_cue_is_an_unknown_with_a_cue_is_not(project):
    root, index = project
    alone = resolve_references("What does this function return?", ReferenceContext(project_root=root, index=index))
    assert alone.unknowns and "which function 'this function'" in alone.unknowns[0]
    for text in ("What does this function return?\n```python\ndef f(x):\n    return x\n```",
                 "What does this function return? `parse_date` in ledger/parsing.py"):
        assert resolve_references(text, ReferenceContext(project_root=root, index=index)).unknowns == []


def test_previous_error_from_the_chat(project):
    root, _ = project
    recent = [{"role": "user", "content": "run the tests"},
              {"role": "tool", "tool_name": "run_tests", "tool_ok": False,
               "content": "Traceback (most recent call last):\n  File \"main.py\", line 5, in main\n"
                          "ValueError: invalid date '31/02'"},
              {"role": "assistant", "content": "The tests failed."}]
    result = resolve_references("Come risolvo l'errore di prima?", ReferenceContext(recent=recent, project_root=root,
                                                                                    has_earlier_chat=True))
    assert result.unknowns == []
    assert result.refs == ["'l'errore di prima' = ValueError: invalid date '31/02' (output of run_tests)"]
    assert last_error([{"role": "user", "content": "I get this:\n  File \"a.py\", line 1\nKeyError: 'x'"}]) == \
        "KeyError: 'x' (your earlier message)"
    nothing = resolve_references("How do I fix the previous error?", ReferenceContext())
    assert nothing.unknowns and "which error 'the previous error'" in nothing.unknowns[0]
    pasted = resolve_references("How do I fix this error: TypeError: unsupported operand", ReferenceContext())
    assert pasted.unknowns == [] and pasted.refs == []


def test_editor_diagnostics_resolve_this_error(project):
    root, _ = project
    editor = EditorContext(file=str(root / "main.py"), diagnostics=[
        {"file": str(root / "main.py"), "line": 3, "severity": "Error", "message": "name 'x' is not defined"}])
    result = resolve_references("Fix this error please", ReferenceContext(editor=editor, project_root=root,
                                                                          action="modify"))
    assert result.refs == ["'this error' = main.py:3: name 'x' is not defined (reported by the editor)"]


def test_past_references_get_a_pointer_not_a_search():
    yesterday = resolve_references("Prepare the weekly report like yesterday", ReferenceContext(action="create"))
    assert yesterday.refs == ["'like yesterday' = a past chat: recall_context / search_conversations can find it"]
    assert yesterday.unknowns == []
    discussed_here = resolve_references("Rename the variable as we discussed",
                                        ReferenceContext(has_earlier_chat=True, action="modify"))
    assert discussed_here.refs == ["'as we discussed' = earlier in this chat"] and not discussed_here.unknowns
    discussed_nowhere = resolve_references("Rename the variable as we discussed", ReferenceContext(action="modify"))
    assert discussed_nowhere.unknowns == ["what 'as we discussed' refers to (nothing earlier in this chat)"]
    named = resolve_references("Rename `total` to `amount` as we discussed", ReferenceContext(action="modify"))
    assert named.unknowns == []


def test_project_and_file_references(project):
    root, _ = project
    assert resolve_references("Make my app faster", ReferenceContext(project_root=root, action="create")).refs == \
        [f"'my app' = the open project ({root.name})"]
    assert resolve_references("Make this API faster", ReferenceContext(action="create")).unknowns
    assert not resolve_references("How do I make my app faster?", ReferenceContext(action="answer")).unknowns
    for text in ("How do I read the file line by line in Python?", "What is the file system of a USB stick?",
                 "Explain the difference between the file name and the path"):
        assert not resolve_references(text, ReferenceContext(action="answer")).unknowns, text
    attached = resolve_references("Convert the file to PDF", ReferenceContext(
        attachments=[{"name": "report.docx", "path": "/tmp/report.docx", "kind": "file"}], action="modify"))
    assert attached.refs == ["'the file' = report.docx (attached to the request)"] and not attached.unknowns
    ambiguous = resolve_references("Convert the file to JSON", ReferenceContext(project_root=root, action="modify"))
    assert ambiguous.unknowns and "which file 'the file' is (" in ambiguous.unknowns[0]


# --------------------------------------------------------------------------- #
# P8: the decision table
# --------------------------------------------------------------------------- #

def decide_for(text: str, *, resolution: Resolution | None = None, model_unknowns=(), setting="auto",
               autonomous=False, previous: IntentContract | None = None, coding=False, project_open=False,
               earlier_chat=False, recent_text=""):
    contract = build_contract(text, coding=coding, autonomous=autonomous, previous=previous,
                              model_fields={"unknowns": list(model_unknowns)} if model_unknowns else None)
    resolution = resolution or resolve_references(text, ReferenceContext(action=contract.action,
                                                                         has_earlier_chat=earlier_chat))
    slots = clarify.missing_details(text, contract.action) if not coding and not earlier_chat else []
    contract.context_refs += resolution.refs
    contract.clarify = clarify.decide(contract, text, resolution=resolution, slots=slots, setting=setting,
                                      recent_text=recent_text, project_open=project_open)
    return contract


@pytest.mark.parametrize("text", [
    "Organizzami un viaggio a Tokyo.",
    "Book a meeting with Marco next week.",
    "Fissa una riunione con il team.",
    "Scrivi la mail al cliente.",
    "Send an email to Laura.",
    "Prepara la presentazione per lunedì.",
    "Make this API faster.",
    "Set up the database for my app.",
    "Come risolvo l'errore di prima?",
    "What does this function return when the input is empty?",
    "Rename the variable as we discussed.",
])
def test_ask_once_when_a_material_detail_is_missing(text):
    contract = decide_for(text)
    assert contract.clarify == ASK and 1 <= len(contract.unknowns) <= 3, (contract.clarify, contract.unknowns)


@pytest.mark.parametrize("text", [
    "What is the capital of Australia? Answer in one sentence.",
    "Plan a 3-day trip to Tokyo.",
    "Organizza un weekend a Roma",
    "Book a meeting with Marco tomorrow at 10.",
    "Fissa una riunione con il team lunedì alle 15",
    "Scrivi una mail al cliente per comunicare un ritardo nella consegna.",
    "Write an email to the client: the delivery slips to Friday.",
    "Send an email to Laura about the invoice",
    "Prepare a presentation on our Q3 results",
    "Prepara la presentazione del progetto Atlas",
    "How do I make my app faster?",
    "How do I read the file line by line in Python?",
    "Explain this error: TypeError: unsupported operand type(s)",
    "Ordina in ordine alfabetico: pera, mela, banana, kiwi.",
    "Scrivi una funzione Python `reverse_words(s)` che inverte le parole. Solo il codice.",
    "Fix the call to parse_date in main.py",
    "Prepare the weekly report like yesterday",
    "Translate this text into French: good morning",
    "What's the best season for a trip to Japan?",
])
def test_no_question_for_clear_or_general_requests(text):
    contract = decide_for(text)
    assert contract.clarify != ASK, (text, contract.unknowns)


def test_never_setting_autonomous_and_second_question_only_assume():
    text = "Organizzami un viaggio a Tokyo."
    assert decide_for(text).clarify == ASK
    never = decide_for(text, setting="never")
    assert never.clarify == ASSUME and never.unknowns
    auto = decide_for(text, autonomous=True)
    assert auto.clarify == ASSUME
    asked = decide_for(text)
    answer = decide_for("Dal 3 al 6 maggio, budget 2000 euro, siamo in due", previous=asked)
    assert answer.clarify_asked and answer.follows_up and answer.clarify != ASK
    again = decide_for("Organizzami anche un viaggio a Osaka.", previous=answer, earlier_chat=True)
    assert again.clarify != ASK                         # a chat with history: its details come from the chat
    follow = decide_for("Do the same for Kyoto", previous=asked)
    assert follow.clarify_asked and follow.clarify != ASK
    later = IntentContract.from_state(answer.to_state())
    assert later.clarify_asked and later.clarify in ("", ASSUME)


def test_trivially_executable_coding_request_never_asks(project):
    root, index = project
    text = "Fix `parse_dat` in ledger/parsing.py so it accepts ISO dates"
    names = check_names(text, root, index=index)
    assert names.unknowns                                          # the typo is an unknown...
    contract = decide_for(text, resolution=names, coding=True, project_open=True)
    assert contract.clarify == ASSUME                              # ...but a named file + a change: assume and state it
    note = contract.section()
    assert "Make reasonable assumptions for: `parse_dat` not found — did you mean `parse_date`" in note
    assert "Clarify first" not in note
    bare = "Fix `parse_dat` so it accepts ISO dates"
    asked = decide_for(bare, resolution=check_names(bare, root, index=index), coding=True, project_open=True)
    assert asked.clarify == ASK and "did you mean `parse_date`" in asked.unknowns[0]


def test_model_unknowns_material_only_without_anchors_and_project():
    unknown = ["which database engine to use"]
    vague = "Build the reporting backend for the sales team with the usual exports and dashboards"
    assert decide_for(vague, model_unknowns=unknown).clarify == ASK
    assert decide_for(vague, model_unknowns=unknown, project_open=True, coding=True).clarify == ASSUME
    commands = vague + " and make sure `python -m pytest -q` passes"
    assert decide_for(commands, model_unknowns=unknown).clarify == ASSUME
    answered = decide_for(vague, model_unknowns=["which database engine"], recent_text="use the postgres database engine")
    assert answered.clarify == "" and answered.unknowns == []


def test_slots_are_skipped_in_coding_turns_and_in_a_chat_with_history():
    assert decide_for("Scrivi la mail al cliente.", coding=True).clarify == ""
    assert decide_for("Scrivi la mail al cliente.", earlier_chat=True).clarify == ""


def test_ask_note_is_one_question_with_a_default_and_survives_a_tight_budget():
    contract = decide_for("Organizzami un viaggio a Tokyo.")
    section = contract.section(120)
    assert section.startswith(SECTION_TITLE)
    assert "Clarify first: before any other tool, ask the user exactly ONE short question" in section
    full = contract.section()
    assert "The question covers: dates or length of the trip" in full
    assert "I'll proceed with X unless you say otherwise" in full
    assert "Unknowns (" not in full and "Make reasonable assumptions" not in full


# --------------------------------------------------------------------------- #
# The comprehension eval cases decidable offline
# --------------------------------------------------------------------------- #

def test_decision_matches_the_comprehension_eval(tmp_path, monkeypatch):
    """Every case with expect_question true/false: the offline decision (no model) matches it."""
    from engine.agents.loop.common import analysis_worthwhile
    from engine.coding import repo_index
    from engine.coding.turn.task_detection import is_coding_request

    monkeypatch.setenv("CARLEGID_REPO_INDEX_DIR", str(tmp_path / "index"))
    cases = [json.loads(line) for line in (Path(__file__).resolve().parents[4] / "eval" / "comprehension" / "cases.jsonl").read_text().splitlines() if line.strip()]
    decided, mismatches = 0, []
    for number, case in enumerate(cases):
        if case.get("expect_question") is None:
            continue
        root = index = None
        if case.get("project"):
            root = tmp_path / f"case{number}"
            for name, content in case["project"].items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(content)
            index = repo_index.get_index(root)
            index.refresh()
        text = case["prompt"]
        coding = is_coding_request(text, project_open=root is not None)
        contract = build_contract(text, coding=coding, autonomous=bool(case.get("autonomous")))
        decision = ""
        if analysis_worthwhile(text, 20) or clarify.worth_checking(text):     # as the chat runner gates it
            resolution = Resolution()
            if coding and root is not None:
                resolution.extend(check_names(text, root, index=index))
            resolution.extend(resolve_references(text, ReferenceContext(project_root=root, index=index,
                                                                        action=contract.action)))
            contract.context_refs += resolution.refs
            slots = clarify.missing_details(text, contract.action) if not coding else []
            decision = clarify.decide(contract, text, resolution=resolution, slots=slots,
                                      project_open=root is not None)
        decided += 1
        if (decision == ASK) != case["expect_question"]:
            mismatches.append((case["id"], decision, contract.unknowns))
        if root is not None:
            repo_index.forget(root)
    assert decided >= 35 and mismatches == []


# --------------------------------------------------------------------------- #
# The loop: settings, sub-agents, off
# --------------------------------------------------------------------------- #

def test_loop_decision_follows_settings_and_sub_agents(services):
    from tests.unit.agents.intent.test_intent_contract import make_loop

    text = "Organizzami un viaggio a Tokyo."
    loop = make_loop(services, text, coding=False)
    loop.prepare_intent(text)
    assert loop.intent.clarify == ASK and "Clarify first" in loop._pending_notes[0]
    services.settings.agent.ask_clarification = "never"
    never = make_loop(services, text, coding=False)
    never.prepare_intent(text)
    assert never.intent.clarify == ASSUME and "Clarify first" not in never._pending_notes[0]
    assert "Make reasonable assumptions for: dates or length of the trip" in never._pending_notes[0]
    services.settings.agent.ask_clarification = "auto"
    sub = make_loop(services, text, coding=False, stream_to_user=False)
    sub.prepare_intent(text)
    assert sub.intent.clarify == ASSUME
    services.settings.agent.intent_contract = False
    off = make_loop(services, text, coding=False)
    off.prepare_intent(text)
    assert off.intent is None and off._pending_notes == []


# --------------------------------------------------------------------------- #
# MULTI-TURN through the real ChatRunner: one question, then the answer is used
# --------------------------------------------------------------------------- #

def ask_call(question, options):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": "ask_user",
                                                                     "arguments": {"question": question,
                                                                                   "options": options}}}]},
            "done": True}


def test_multi_turn_one_question_then_the_answer_is_used(services):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import MODEL, drain, offline_runner

    runner, fake = offline_runner(services)

    async def select(*args, **kwargs):
        return [services.tools.get("read_file"), services.tools.get("ask_user")]
    services.tool_selector.select = select
    first = "Organizzami un viaggio a Tokyo."
    second = "Dal 3 al 6 maggio, budget 2000 euro, siamo in due."
    third = "Ora fallo anche per Osaka"

    async def turn(conversation_id, message, script):
        fake.scripts = script
        before = len(fake.calls)
        events = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=message,
                                                                model=MODEL, language="it")))
        return events, fake.calls[before:]

    async def scenario():
        events1, calls1 = await turn(None, first, [ask_call(
            "Per quali date e con che budget? Procedo con 5 giorni a maggio, budget medio, salvo indicazioni diverse.",
            ["5 giorni a maggio, budget medio", "Altre date"])])
        conversation_id = events1[0]["conversation"]["id"]
        events2, calls2 = await turn(conversation_id, second, [
            {"message": {"content": "Ecco l'itinerario dal 3 al 6 maggio..."}, "done": True}])
        events3, calls3 = await turn(conversation_id, third, [
            {"message": {"content": "Ecco l'itinerario per Osaka..."}, "done": True}])
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation_id, (events1, events2, events3), (calls1, calls2, calls3)

    conversation_id, events, calls = run(scenario())
    for turn_events in events:
        assert turn_events[-1]["type"] == "done" and not [e for e in turn_events if e["type"] == "error"]

    def notes_after(turn_calls, request):
        texts = [str(m["content"]) for m in turn_calls[0] if m["role"] == "user"]
        start = max(i for i, t in enumerate(texts) if request in t and SECTION_TITLE not in t)
        return [t for t in texts[start + 1:] if SECTION_TITLE in t]

    # Turn 1: ONE note right after the request asks for ONE question; the model asked it with ask_user
    notes1 = notes_after(calls[0], first)
    assert len(notes1) == 1 and "Clarify first" in notes1[0] and "dates or length of the trip" in notes1[0]
    assert len(calls[0]) == 1                                         # the question ended the turn
    choices = [e for e in events[0] if e["type"] == "attachment" and (e.get("file") or {}).get("kind") == "choices"]
    assert choices or any("Per quali date" in json.dumps(e) for e in events[0])
    # Turn 2: the answer, never a second question; it continues the task (inherited goal)
    notes2 = notes_after(calls[1], second)
    assert not any("Clarify first" in note for note in notes2)
    assert any("Continues the previous task" in note for note in notes2)
    assert any("Ecco l'itinerario dal 3 al 6 maggio" in json.dumps(e) for e in events[1])
    # Turn 3: a follow-up of the same task: still no question
    assert not any("Clarify first" in note for note in notes_after(calls[2], third))
    store = runner.task_store
    states = [store.state(r["id"]).get("intent") or {} for r in store.runs(conversation_id)]
    assert states[0]["clarify"] == "ask" and not states[0]["clarify_asked"]
    assert states[1]["clarify_asked"] and states[1]["clarify"] != "ask"
    assert states[2]["clarify_asked"] and states[2]["clarify"] != "ask"
    # Turn 1's note is rendered byte-identical in the next turns (prefix stable)
    assert any(notes1[0] == str(m["content"]) for m in calls[1][0])


def test_hidden_file_names_keep_their_dot(tmp_path):
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "ci.yml").write_text("on: push\n")
    (tmp_path / "app.py").write_text("x = 1\n")
    result = check_names("Fix .github/ci.yml and ./app.py", tmp_path)
    assert result.unknowns == [] and result.anchors == 2 and result.refs == []


def test_short_requests_with_something_to_act_on_get_a_contract():
    from engine.agents.intent.clarify import worth_checking

    assert worth_checking("make sure `python greet.py` prints Hello")
    assert worth_checking("dammi solo il comando per listare i file")
    assert worth_checking("parse('1h30m') = 5400, fix it")
    assert worth_checking("spiegami cosa fa, non modificare nulla")
    assert not worth_checking("ciao, come stai?")


def test_a_package_named_in_a_command_is_found(tmp_path):
    from engine.agents.intent.resolve import _ProjectNames
    (tmp_path / "src" / "ledger_report").mkdir(parents=True)
    (tmp_path / "src" / "ledger_report" / "parsing.py").write_text("x = 1\n")
    names = _ProjectNames(tmp_path)
    assert names.find_module("ledger_report") == "src/ledger_report/"
    assert names.find_module("ledger_report.parsing") == names.find_module("parsing") == "src/ledger_report/parsing.py"
    assert names.find_module("ledger") is None
