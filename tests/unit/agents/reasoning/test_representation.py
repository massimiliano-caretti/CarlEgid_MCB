"""
RSN-1, problem representation (engine/agents/reasoning/representation.py, switch reasoning.problem_structure): the
STRUCTURE line's schema check, the side question byte-identical when off and on simple turns, the structure in the
Intent note and the contract's state on hard turns, the difficulty gate through the real ChatRunner, and the measured
cost on hard turns (scripts/eval/reasoning_overhead.py, a recorded fake model).
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from engine.agents.intent import IntentContract, build_contract
from engine.agents.modes import requirements as R
from engine.agents.reasoning import representation as rep
from engine.agents.reasoning import turn as reasoning_turn
from engine.agents.reasoning.exposure import INVALID, NO_STRUCTURE, VALID

ROOT = Path(__file__).resolve().parents[4]
REQUEST = ("In planner/exams.py write assign_sessions(courses, conflicts) that puts every exam into a session so that "
           "two courses sharing a student never sit in the same session, using as few sessions as possible, and "
           "prove the number is minimal for courses A to F where A conflicts with D and F, B with C and E, C with F "
           "and D with E. Add tests and do not change the public API of planner/rooms.py at all please.")
LIST = "1. Write assign_sessions in planner/exams.py\n2. Use as few sessions as possible\nGOAL: minimal sessions"
STRUCTURE = {"entities": ["A", "B", "C", "D", "E", "F"],
             "relations": [{"kind": "conflict", "between": list(p)} for p in ("AD", "AF", "BC", "BE", "CF", "DE")],
             "objective": {"sense": "min", "of": "sessions"}, "variables": [{"name": "session", "domain": "category"}],
             "properties": ["small_instance"], "essential": ["which pairs conflict"], "conventions": ["letters"]}


def run(coro):
    return asyncio.run(coro)


def recorder(answer: str):
    seen: list[tuple[str, int]] = []

    async def ask(prompt: str, max_answer_tokens: int = 0) -> str:
        seen.append((prompt, max_answer_tokens))
        return answer
    return ask, seen


# --------------------------------------------------------------------------- #
# The schema
# --------------------------------------------------------------------------- #

def test_a_valid_line_gives_a_checked_structure():
    structure, errors = rep.parse(json.dumps(STRUCTURE))
    assert errors == [] and structure.objective == "min" and structure.objective_of == "sessions"
    assert structure.relation_kinds() == {"conflict"} and len(structure.relations) == 6
    assert structure.domains() == {"category"} and structure.properties == ["small_instance"]
    features = structure.features()
    assert features["feature_version"] == rep.FEATURE_VERSION and features["relation=conflict"] == 6
    assert all(isinstance(v, (int, float)) for v in features.values())       # flags and counts, never free text
    assert rep.ProblemStructure.from_state(structure.to_state()) == structure


def test_the_schema_refuses_or_drops_what_does_not_fit():
    assert rep.parse(None) == (None, ["no STRUCTURE line"])
    assert rep.parse("none")[0] is None
    assert rep.parse('{"objective": {"sense": "min"')[0] is None                      # invalid JSON
    assert rep.parse('["min"]')[0] is None                                            # not an object
    assert rep.parse('{"entities": ["a"]}')[0] is None                                # no objective
    assert rep.parse('{"objective": {"sense": "maximise"}}')[0] is None              # unknown objective
    structure, errors = rep.parse(json.dumps({
        "objective": "find", "relations": [{"kind": "likes", "between": ["a", "b"]}, {"kind": "precedes",
                                                                                      "between": ["a", "b"]}],
        "variables": [{"name": "x", "domain": "complex"}], "properties": ["monotone", "magic"],
        "quantities": {"n": 3, "bad": "many", "flag": True}, "colour": "blue"}))
    assert structure.relation_kinds() == {"precedes"} and structure.variables == []
    assert structure.properties == ["monotone"] and structure.quantities == {"n": 3.0}
    assert {"dropped kind likes", "dropped domain complex", "dropped property magic", "dropped quantity bad",
            "dropped quantity flag", "unknown field colour"} <= set(errors)


def test_the_line_is_found_in_the_answer_and_removed():
    answer = LIST + "\n- **STRUCTURE:** " + json.dumps(STRUCTURE)
    kept, raw = rep.split_line(answer)
    assert kept == LIST and json.loads(raw) == STRUCTURE
    assert rep.split_line(LIST) == (LIST, None)


def test_wanted_only_with_the_switch_on_and_a_hard_turn():
    def loop(on, hard):
        settings = SimpleNamespace(reasoning=SimpleNamespace(problem_structure=on))
        return SimpleNamespace(reasoning_hard=hard, _services=SimpleNamespace(settings=settings))
    assert rep.wanted(loop(True, True))
    assert not rep.wanted(loop(True, False)) and not rep.wanted(loop(False, True)) and not rep.wanted(loop(False, False))
    assert not rep.wanted(SimpleNamespace())                                         # no settings, no flag


# --------------------------------------------------------------------------- #
# The side question: byte-identical unless asked
# --------------------------------------------------------------------------- #

def test_the_side_question_is_byte_identical_when_not_asked():
    for kwargs in ({}, {"contract_fields": {}}, {"contract_fields": {}, "readings": True}):
        base_ask, base = recorder(LIST)
        run(R.extract_requirements(REQUEST, base_ask, **kwargs))
        off_ask, off = recorder(LIST)
        fields = kwargs.get("contract_fields")
        run(R.extract_requirements(REQUEST, off_ask, **{**kwargs, "structure": False}))
        assert off == base                                                       # same prompt, same answer cap
        if fields is not None:
            assert "structure" not in fields
    # asked without a contract (agent.intent_contract off): ignored
    plain_ask, plain = recorder(LIST)
    run(R.extract_requirements(REQUEST, plain_ask))
    ignored_ask, ignored = recorder(LIST)
    run(R.extract_requirements(REQUEST, ignored_ask, structure=True))
    assert ignored == plain


def test_a_hard_turn_asks_for_the_line_and_reads_it():
    ask, seen = recorder(LIST + "\nSTRUCTURE: " + json.dumps(STRUCTURE))
    fields: dict = {}
    requirements = run(R.extract_requirements(REQUEST, ask, contract_fields=fields, structure=True))
    prompt, cap = seen[0]
    assert "STRUCTURE: <only for a problem" in prompt and prompt.index("STRUCTURE:") < prompt.index(R.CONTRACT_TAIL)
    assert cap == R.EXTRACTION_ANSWER_TOKENS + rep.STRUCTURE_ANSWER_TOKENS
    assert json.loads(fields["structure"]) == STRUCTURE and fields["goal"] == "minimal sessions"
    assert not any("STRUCTURE" in item.text for item in requirements.items)
    # asked, not answered: the key says it was asked
    fields = {}
    run(R.extract_requirements(REQUEST, recorder(LIST)[0], contract_fields=fields, structure=True))
    assert "structure" in fields and fields["structure"] is None


# --------------------------------------------------------------------------- #
# The contract and the turn
# --------------------------------------------------------------------------- #

def _loop(contract, problem_structure=True, method_hints=False):
    settings = SimpleNamespace(reasoning=SimpleNamespace(problem_structure=problem_structure,
                                                         method_hints=method_hints))
    events = []
    trace = SimpleNamespace(event=lambda kind, text="", problem=True, **data: events.append((kind, text, data)))
    return SimpleNamespace(intent=contract, _trace=trace, _services=SimpleNamespace(settings=settings)), events


def test_the_structure_joins_the_note_last_and_survives_the_state():
    fields = {"goal": "minimal sessions", "structure": json.dumps(STRUCTURE)}
    contract = build_contract(REQUEST, model_fields=fields, coding=True)
    before = contract.note()
    loop, events = _loop(contract)
    exposure = reasoning_turn.after_contract(loop, fields)
    assert exposure.structure_status == VALID and exposure.failure_kind() == ""
    after = contract.note()
    assert after.startswith(before) and rep.TITLE in after and "conflict A-D, A-F, B-C, B-E, C-F, D-E" in after
    assert "conventions (do not decide the answer): letters" in after
    assert events and events[0][0] == "reasoning" and events[0][2]["structure_status"] == VALID
    state = contract.to_state()
    assert IntentContract.from_state(state).structure == contract.structure
    plain = build_contract(REQUEST, model_fields={"goal": "minimal sessions"}, coding=True)
    assert "structure" not in plain.to_state() and "hint" not in plain.to_state()


def test_a_bad_or_missing_line_leaves_the_contract_as_before():
    for raw, status in (('{"objective": "win"}', INVALID), (None, "absent")):
        fields = {"goal": "minimal sessions", "structure": raw}
        contract = build_contract(REQUEST, model_fields=fields, coding=True)
        before = contract.note()
        exposure = reasoning_turn.after_contract(_loop(contract)[0], fields)
        assert contract.structure is None and contract.note() == before
        assert exposure.structure_status == status and exposure.failure_kind() == NO_STRUCTURE
    assert reasoning_turn.after_contract(_loop(None)[0], {"goal": "x"}) is None    # not asked: nothing at all


def test_the_loop_asks_only_on_a_hard_turn(services, monkeypatch):
    from tests.unit.agents.intent.test_intent_contract import _no_localization, make_loop

    monkeypatch.setattr("engine.coding.analysis.localization.turn.prepare_turn", _no_localization)
    answer = LIST + "\nSTRUCTURE: " + json.dumps(STRUCTURE)
    notes, prompts = {}, {}
    for name, on, hard in (("off", False, True), ("on_simple", True, False), ("on_hard", True, True)):
        services.settings.reasoning.problem_structure = on
        loop = make_loop(services, REQUEST)
        loop.reasoning_hard = hard
        ask, seen = recorder(answer if hard and on else LIST)
        run(loop._extract_requirements(REQUEST, ask, False))
        notes[name], prompts[name] = loop._pending_notes[0], seen
    assert prompts["on_simple"] == prompts["off"] and notes["on_simple"] == notes["off"]     # byte-identical
    assert "STRUCTURE:" in prompts["on_hard"][0][0] and rep.TITLE in notes["on_hard"]
    assert notes["on_hard"].startswith(notes["off"])


def test_the_difficulty_gate_through_the_real_chat_runner(services):
    """A deep-effort coding turn is hard (complex_task_of): the side question carries the STRUCTURE request; a normal
    one with the switch on is byte for byte the turn with the switch off."""
    from tests.unit.agents.intent.test_intent_contract import contract_runner
    from tests.unit.agents.strategy.test_requirements_attempts import MODEL, drain
    from engine.agents.chat.runner import ChatTurnRequest

    def turn(on: bool, effort: str):
        services.settings.reasoning.problem_structure = on
        runner, fake = contract_runner(services)
        events = run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=None, message=REQUEST, model=MODEL, language="en",
                                                              effort=effort, verification="light"))))
        assert events[-1]["type"] == "done"
        questions = [q for q in fake.side_questions if q.startswith("[Requirements]")]
        notes = [str(m["content"]) for call in fake.calls for m in call
                 if m["role"] == "user" and str(m["content"]).startswith(R.NOTE_TITLE)]
        return questions, notes

    off_questions, off_notes = turn(False, "normal")
    on_questions, on_notes = turn(True, "normal")
    assert off_questions and on_questions == off_questions and on_notes == off_notes
    hard_questions, _notes = turn(True, "deep")
    assert hard_questions and "STRUCTURE:" in hard_questions[0]


def test_the_cost_on_hard_turns_is_measured_and_bounded():
    sys.path.insert(0, str(ROOT / "scripts" / "eval"))
    import reasoning_overhead as overhead

    rows = [overhead.measure(case) for case in overhead.load()]
    assert len(rows) >= 6 and all(row["structure"] == VALID for row in rows)
    request_line = rep.REQUEST_LINE.strip()
    from engine.llm.context.context_builder import estimate_text_tokens
    assert all(abs(row["added_prompt_tokens"] - estimate_text_tokens(request_line)) <= 2 for row in rows)
    assert all(0 < row["added_answer_tokens"] <= rep.STRUCTURE_ANSWER_TOKENS for row in rows)
    assert all(0 < row["added_note_tokens"] <= 160 for row in rows)
    assert all(row["added_model_s"] < 6 for row in rows)
