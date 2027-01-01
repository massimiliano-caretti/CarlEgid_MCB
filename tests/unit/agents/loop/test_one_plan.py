"""
One plan per coding turn (agent.one_plan_per_turn, engine/agents/loop/one_plan.py) through the real ChatRunner /
AgentLoop with a fake model (the harness of tests/unit/llm/context/test_turn_prefix_extension.py).

On: the requirements side question is not asked; the initial analysis call also lists the requirements (as text, or as
a JSON object when the client's streaming call accepts `format`); the checklist and the analysis are appended as notes
in that order; the PLAN step of CODING_MODE no longer asks for an update_working_memory plan (the tool stays in the
memory guide); every step still extends the previous request byte for byte. A merged answer without a requirements
part gives the deterministic checklist, never a second call.
Off (the default): the requirements question, the ANALYSIS request and the coding method are exactly as before.
"""

from __future__ import annotations

import asyncio
import copy
import json

from engine.agents.chat.runner import ChatRunner
from engine.agents.loop import agent_loop as al
from engine.agents.loop import one_plan
from engine.agents.modes.requirements import extract_requirements
from engine.agents.prompts import prompts as P
from engine.llm.catalogue.model_registry import ModelInfo
from tests.unit.llm.context import test_turn_prefix_extension as base

ITEMS = ["Accented titles become plain ASCII slugs (test_accented_titles passes)",
         "Plain titles keep the existing behaviour", "Do not rename the public functions of slugkit"]
MERGED_TEXT = (base.ANALYSIS + "\n" + one_plan.REQUIREMENTS_HEADING + "\n" + base.REQUIREMENTS
               + "\nGOAL: accented titles become ASCII slugs\nDONE WHEN: test_accented_titles passes")
MERGED_JSON = json.dumps({"analysis": base.ANALYSIS, "requirements": ITEMS, "goal": "accented titles become ASCII slugs",
                          "success_criteria": ["test_accented_titles passes"]})
MERGED_START = "[Before using the tools] Write, without calling tools, a short ANALYSIS"


def is_merged(messages) -> bool:
    return str(messages[-1].get("content") or "").startswith(MERGED_START)


class TextModel(base.RecordingModel):
    """Fake backend without a `format` parameter: the merged request is answered as text."""

    answer = MERGED_TEXT

    def _kind(self, messages):
        if str(messages[0].get("content") or "").startswith(base.MAIN_SYSTEM_START) and is_merged(messages):
            return "analysis"
        return super()._kind(messages)

    def _record(self, kind, messages, tools, options, **extra):
        self.requests.append({"kind": kind, "messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools),
                              "options": dict(options or {}), **extra})

    @staticmethod
    def _stream(chunks):
        async def stream():
            for chunk in chunks:
                yield chunk
        return stream()

    def chat_stream(self, model, messages, tools=None, think=None, options=None):
        if self._kind(messages) != "analysis":
            return super().chat_stream(model, messages, tools, think, options)
        self._record("analysis", messages, tools, options)
        return self._stream(base.text_chunk(self.answer))


class StructuredModel(TextModel):
    """Fake backend whose streaming call accepts `format`: the merged request is answered as the JSON object."""

    answer = MERGED_JSON

    def chat_stream(self, model, messages, tools=None, think=None, options=None, *, format=None):
        if self._kind(messages) != "analysis":
            assert format is None                       # only the merged call asks for a schema
            return super().chat_stream(model, messages, tools, think, options)
        self._record("analysis", messages, tools, options, format=copy.deepcopy(format))
        return self._stream(base.text_chunk(self.answer))


def run_turn(services, tmp_path, recorder, on: bool):
    model_info = ModelInfo(name=base.MODEL, capabilities=["tools"], context_length=65536)
    base.offline(services, model_info, recorder, num_ctx=32768)
    services.settings.agent.one_plan_per_turn = on
    services.settings.agent.coding_single_plan = on
    project = base.make_project(tmp_path)
    cid = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(cid, code_folder=str(project))
    events = asyncio.run(base.drain(ChatRunner(services).stream_turn(base.turn_request(cid, base.REQUEST))))
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    assert "unicodedata" in (project / "slugkit" / "__init__.py").read_text(encoding="utf-8")
    return events


def requirements_questions(recorder) -> list[dict]:
    return [r for r in recorder.of("side") if r["messages"][-1]["content"].startswith("[Requirements]")]


def notes_of(step: dict) -> list[str]:
    return [m["content"] for m in step["messages"] if m["role"] == "user"]


def note_starting(notes: list[str], marker: str) -> str:
    return next(n for n in notes if n.startswith(marker))


# --------------------------------------------------------------------------- #
# 1. The turn with the setting on
# --------------------------------------------------------------------------- #

def test_one_call_lists_analysis_and_requirements_and_the_plan_step_changes(services, tmp_path):
    recorder = TextModel(base.debugging_script())
    events = run_turn(services, tmp_path, recorder, on=True)
    steps, analysis = recorder.of("step"), recorder.of("analysis")

    # ONE pre-step call instead of two: no requirements question, the merged request on the prefix of step 1
    assert requirements_questions(recorder) == [] and len(analysis) == 1
    assert analysis[0]["messages"][-1]["content"] == one_plan.request_text(False, True, False)
    assert "format" not in analysis[0]                                   # the client takes no `format`: text answer
    assert analysis[0]["options"]["num_predict"] == one_plan.PREDICT
    assert base.extends(analysis[0]["messages"][:-1], steps[0]["messages"])
    assert recorder.requests.index(analysis[0]) < recorder.requests.index(steps[0])
    assert base.boundaries(steps) == []                                  # every step extends the previous one

    # The PLAN step no longer asks for an update_working_memory plan; the tool stays in the memory guide
    system = steps[0]["messages"][0]["content"]
    assert P.PLAN_STEP_ANALYSED in system and P.PLAN_STEP not in system
    assert "3. EDIT with" in system and "(update_working_memory)" in system
    assert len({s["messages"][0]["content"] for s in steps}) == 1

    # The checklist note (model items + Intent Contract lines) precedes the analysis note; both stay at every step
    notes = notes_of(steps[-1])
    checklist = note_starting(notes, "## Requirements of this request")
    assert "Accented titles become plain ASCII slugs" in checklist
    assert "Do not rename the public functions of slugkit" in checklist
    assert "test_accented_titles passes" in checklist                    # DONE WHEN line -> Intent section
    analysis_note = note_starting(notes, al.ANALYSIS_TITLE)
    assert "Hypothesis: the regex drops the non-ASCII letters" in analysis_note
    assert one_plan.REQUIREMENTS_HEADING not in analysis_note and "GOAL:" not in analysis_note
    assert notes.index(checklist) < notes.index(analysis_note)
    assert all(checklist in notes_of(s) and analysis_note in notes_of(s) for s in steps)
    # The live requirements panel was still shown
    assert any(e["type"] == "attachment" and '"requirements"' in json.dumps(e) for e in events)


def test_structured_answer_through_the_json_schema(services, tmp_path):
    recorder = StructuredModel(base.debugging_script())
    events = run_turn(services, tmp_path, recorder, on=True)
    steps, analysis = recorder.of("step"), recorder.of("analysis")
    assert requirements_questions(recorder) == [] and len(analysis) == 1
    assert analysis[0]["messages"][-1]["content"] == one_plan.request_text(False, True, True)
    schema = analysis[0]["format"]
    assert schema["required"] == ["analysis", "requirements"]
    assert {"analysis", "requirements", "goal", "unknowns", "assumptions", "success_criteria"} <= set(schema["properties"])
    assert base.extends(analysis[0]["messages"][:-1], steps[0]["messages"]) and base.boundaries(steps) == []
    notes = notes_of(steps[-1])
    checklist = note_starting(notes, "## Requirements of this request")
    assert all(item.split(" (")[0] in checklist for item in ITEMS)
    analysis_note = note_starting(notes, al.ANALYSIS_TITLE)
    assert analysis_note == al.ANALYSIS_TITLE + "\n" + base.ANALYSIS      # the JSON field, not the raw JSON
    assert notes.index(checklist) < notes.index(analysis_note)
    # The analysis is shown to the user once, as reasoning, after the JSON was parsed
    shown = [e for e in events if e["type"] == "thinking"]
    assert any("Hypothesis: the regex drops" in json.dumps(e) for e in shown)
    assert not any('"analysis":' in json.dumps(e) for e in shown)


def test_answer_without_requirements_gives_the_deterministic_checklist(services, tmp_path):
    recorder = TextModel(base.debugging_script())
    recorder.answer = base.ANALYSIS                                      # the model ignored the second part
    run_turn(services, tmp_path, recorder, on=True)
    steps = recorder.of("step")
    assert requirements_questions(recorder) == [] and len(recorder.of("analysis")) == 1   # never a second call
    notes = notes_of(steps[-1])
    checklist = note_starting(notes, "## Requirements of this request")
    assert "transliterating them" in checklist                           # split from the request itself
    assert note_starting(notes, al.ANALYSIS_TITLE).endswith(base.ANALYSIS)


# --------------------------------------------------------------------------- #
# 2. Off = unchanged
# --------------------------------------------------------------------------- #

def test_off_keeps_the_two_pre_step_calls_and_the_coding_method(services, tmp_path):
    recorder = base.RecordingModel(base.debugging_script())
    run_turn(services, tmp_path, recorder, on=False)
    steps, analysis, questions = recorder.of("step"), recorder.of("analysis"), requirements_questions(recorder)
    assert len(questions) == 1 and len(analysis) == 1
    assert analysis[0]["messages"][-1]["content"] == al.ANALYSIS_REQUEST
    assert analysis[0]["options"]["num_predict"] == 400
    assert "format" not in analysis[0]
    assert recorder.requests.index(questions[0]) < recorder.requests.index(analysis[0]) < recorder.requests.index(steps[0])
    system = steps[0]["messages"][0]["content"]
    assert P.PLAN_STEP in system and P.PLAN_STEP_ANALYSED not in system
    notes = notes_of(steps[-1])
    assert "Accented titles become plain ASCII slugs" in note_starting(notes, "## Requirements of this request")
    assert note_starting(notes, al.ANALYSIS_TITLE).endswith(base.ANALYSIS)
    assert base.boundaries(steps) == []


# --------------------------------------------------------------------------- #
# 3. The texts and the parser
# --------------------------------------------------------------------------- #

def test_plan_step_texts():
    assert P.PLAN_STEP in P.CODING_MODE
    changed = P.without_plan_step(P.CODING_MODE)
    assert P.PLAN_STEP_ANALYSED in changed and "write with update_working_memory" not in changed
    assert "1. EXPLORE" in changed and "3. EDIT with" in changed            # numbering kept
    assert P.without_plan_step(P.LEAN_CODING_MODE) == P.LEAN_CODING_MODE   # nothing to replace elsewhere
    assert P.without_plan_step("other text") == "other text"


def test_request_text_and_schema():
    text = one_plan.request_text(False, False, False)
    assert text.startswith(MERGED_START) and one_plan.REQUIREMENTS_HEADING in text and "GOAL:" not in text
    assert "At most 12 lines" in text and "plan being carried out" not in text
    with_contract = one_plan.request_text(True, True, False)
    assert "GOAL: <the goal in one sentence>" in with_contract and "DONE WHEN:" in with_contract
    assert "and of the plan being carried out" in with_contract
    structured = one_plan.request_text(False, True, True)
    assert "JSON object" in structured and '"success_criteria"' in structured and "GOAL:" not in structured
    assert one_plan.schema(False)["properties"].keys() == {"analysis", "requirements"}
    assert one_plan.schema(True)["required"] == ["analysis", "requirements"]
    assert one_plan.schema(True)["properties"]["requirements"]["maxItems"] == 12


def test_parse_answer_text_variants():
    parsed = one_plan.parse_answer(MERGED_TEXT)
    assert parsed.analysis == base.ANALYSIS and not parsed.structured
    assert parsed.requirements.startswith("1. Accented titles") and "DONE WHEN: test_accented_titles passes" in parsed.requirements
    # heading with the first item on the same line, markdown heading, bold, think block, "ANALYSIS" heading
    same_line = one_plan.parse_answer("<think>hm</think>ANALYSIS (at most 150 words):\n1. Goal: x.\n## Requirements: 1. keep the API\n2. add tests")
    assert same_line.analysis == "1. Goal: x." and same_line.requirements == "1. keep the API\n2. add tests"
    bold = one_plan.parse_answer("1. Goal: y.\n**REQUIREMENTS**\n1. one thing\n")
    assert bold.analysis == "1. Goal: y." and bold.requirements == "1. one thing"
    none = one_plan.parse_answer("1. Goal: z. The requirements: none special.")
    assert none.analysis == "1. Goal: z. The requirements: none special." and none.requirements == ""
    assert one_plan.parse_answer("") == one_plan.Answer("", "", False)


def test_parse_answer_json_variants():
    parsed = one_plan.parse_answer(MERGED_JSON)
    assert parsed.structured and parsed.analysis == base.ANALYSIS
    assert parsed.requirements.splitlines()[:3] == [f"{n}. {item}" for n, item in enumerate(ITEMS, 1)]
    assert parsed.requirements.splitlines()[3:] == ["GOAL: accented titles become ASCII slugs",
                                                   "DONE WHEN: test_accented_titles passes"]
    fenced = one_plan.parse_answer("```json\n" + MERGED_JSON + "\n```")
    assert fenced == parsed
    around = one_plan.parse_answer("Here it is:\n" + MERGED_JSON + "\nDone.")
    assert around == parsed
    as_text = one_plan.parse_answer(json.dumps({"analysis": "A.", "requirements": "1. first\n2. second", "unknowns": "the Python version"}))
    assert as_text.requirements == "1. first\n2. second\nUNKNOWN: the Python version"
    assert one_plan.parse_answer("[1, 2]").requirements == "" and not one_plan.parse_answer("[1, 2]").structured


def test_requirements_part_goes_through_the_extraction_parser():
    listed = one_plan.parse_answer(MERGED_JSON).requirements

    async def canned(prompt, max_answer_tokens=0):
        return listed

    fields: dict = {}
    requirements = asyncio.run(extract_requirements(base.REQUEST, canned, contract_fields=fields))
    assert requirements.source == "model" and [item.text for item in requirements.items][:3] == ITEMS
    assert fields["goal"] == "accented titles become ASCII slugs" and fields["success_criteria"] == ["test_accented_titles passes"]


def test_accepts_format():
    def with_format(model, messages, tools=None, *, format=None):
        return None

    def without(model, messages, tools=None):
        return None

    def kwargs(model, messages, **extra):
        return None

    assert one_plan.accepts_format(with_format) and one_plan.accepts_format(kwargs)
    assert not one_plan.accepts_format(without) and not one_plan.accepts_format(None)
