"""
One plan per coding turn (agent.one_plan_per_turn, off by default).

A coding turn of the full harness writes its plan three times before the first edit: the requirements side question
(engine/agents/modes/requirements.py, one model call), the initial analysis (engine/agents/loop/prompting.py, one
model call) and the PLAN step of the coding method, which asks for an update_working_memory plan at step 2 (one more
generation of several hundred tokens). With the setting on and an initial analysis due:

  - the analysis call asks for the requirements too: ONE request that extends the prompt of step 1 exactly as the
    analysis always did, answered as a JSON object (Ollama / llama-server `format` with the schema below) when the
    client's streaming call accepts `format`, else as text with a "REQUIREMENTS:" line between the analysis and the
    numbered list; the Intent Contract lines (GOAL / UNKNOWN / ASSUME / DONE WHEN) come in the same answer when
    agent.intent_contract is on;
  - the requirements part of the answer is rendered as the numbered list the extraction parser already reads
    (requirements.extract_requirements with a canned answer: same parsing, same merge with the deterministic
    constraints, same deterministic fallback when the model lists nothing, never a second call);
  - the PLAN step of CODING_MODE is rendered without the update_working_memory plan (prompts.without_plan_step): the
    analysis, appended as a step note, is the plan. The working-memory tool stays available.

With the setting off nothing here is called: every prompt and call is byte-identical to before.
"""

from __future__ import annotations

import inspect
import json
import re
from dataclasses import dataclass

from engine.agents.modes.requirements import MAX_REQUIREMENTS

# Answer budget of the merged call (tokens): the analysis (150 words), the requirements (12 lines) and the contract lines
PREDICT, PREDICT_THINKING = 800, 1800
REQUIREMENTS_HEADING = "REQUIREMENTS:"

ANALYSIS_POINTS = (
    "1. Goal: what exactly the user wants.\n2. What you must find out in the code before changing it.\n"
    "3. Main hypothesis (for a bug: the most likely cause).\n4. Plan in a few steps.\n"
    "5. How you will verify that it works (tests, running the code)."
)
REQUIREMENTS_ASK = (
    "the concrete, checkable requirements of the user's request{plan}: one per line, numbered (1., 2., ...), in the "
    "user's own words. Include EVERY constraint, also the negative ones (what must not change, files not to touch, "
    "API to keep, language, style, tests). At most {max} lines."
)
# Intent Contract lines, as the requirements question asks for them (text answer) / as JSON fields (structured answer)
CONTRACT_ASK = (
    " After the list you MAY add these lines (omit any that has nothing to say):\n"
    "GOAL: <the goal in one sentence>\n"
    "UNKNOWN: <a fact that is neither in the request nor in the project and would change the result> (at most 3)\n"
    "ASSUME: <an assumption you will make instead of asking> (at most 4)\n"
    "DONE WHEN: <a checkable success criterion> (at most 5)"
)
CONTRACT_FIELDS_ASK = (
    ' Fill "goal" (the goal in one sentence), "unknowns" (facts neither in the request nor in the project that would '
    'change the result, at most 3), "assumptions" (what you will assume instead of asking, at most 4) and '
    '"success_criteria" (checkable success criteria, at most 5) only when they have something to say.'
)
TEXT_REQUEST = (
    "[Before using the tools] Write, without calling tools, a short ANALYSIS (at most 150 words):\n{points}\n"
    "Then a line \"" + REQUIREMENTS_HEADING + "\" followed by {requirements}{contract}\n"
    "Only this: no tools, no comments."
)
STRUCTURED_REQUEST = (
    "[Before using the tools] Write, without calling tools, a short ANALYSIS (at most 150 words):\n{points}\n"
    "and the REQUIREMENTS: {requirements}{contract}\n"
    'Answer as a JSON object with the fields "analysis" (the analysis, points 1-5, as text) and "requirements" '
    "(an array of strings, one requirement each). No tools, no other text."
)

THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL)
CODE_FENCE = re.compile(r"^\s*```[a-zA-Z]*\s*|\s*```\s*$")
# "REQUIREMENTS:" on a line of its own (markdown heading / bold tolerated), or followed by the first item
HEADING_LINE = re.compile(r"^\s*(?:#+\s*)?\**\s*REQUIREMENTS\s*\**\s*:?\s*\**\s*(.*?)\s*$", re.IGNORECASE | re.MULTILINE)
ANALYSIS_HEADING = re.compile(r"^\s*(?:#+\s*)?\**\s*ANALYSIS\b[^\n]*\n", re.IGNORECASE)
# JSON field -> the contract line the extraction parser reads (requirements.split_contract_lines)
CONTRACT_LINES = (("goal", "GOAL"), ("unknowns", "UNKNOWN"), ("assumptions", "ASSUME"), ("success_criteria", "DONE WHEN"))


@dataclass
class Deferred:
    """The requirements extraction a one-plan turn leaves to the analysis call (prepare_requirements -> _initial_analysis)."""
    request: str
    plan: bool = False           # the turn carries out an approved plan (the question says so)


@dataclass
class Answer:
    analysis: str = ""           # the analysis text (the step note)
    requirements: str = ""       # the requirements part as numbered lines + contract lines ("" = nothing listed)
    structured: bool = False     # read from a JSON object


def accepts_format(method) -> bool:
    """True when the client's call takes `format` (a JSON schema answer); test doubles and optional backends may not."""
    try:
        parameters = inspect.signature(method).parameters
    except (TypeError, ValueError):
        return False
    return "format" in parameters or any(p.kind is p.VAR_KEYWORD for p in parameters.values())


def request_text(plan: bool, contract: bool, structured: bool) -> str:
    """The merged request: the analysis points, the requirements question and (contract) the Intent Contract lines."""
    requirements = REQUIREMENTS_ASK.format(plan=" and of the plan being carried out" if plan else "", max=MAX_REQUIREMENTS)
    if structured:
        return STRUCTURED_REQUEST.format(points=ANALYSIS_POINTS, requirements=requirements,
                                         contract=CONTRACT_FIELDS_ASK if contract else "")
    return TEXT_REQUEST.format(points=ANALYSIS_POINTS, requirements=requirements, contract=CONTRACT_ASK if contract else "")


def schema(contract: bool) -> dict:
    """JSON schema of the structured answer (`format`): the analysis text and the requirements; the contract fields optional."""
    strings = {"type": "array", "items": {"type": "string"}}
    properties = {"analysis": {"type": "string"}, "requirements": {**strings, "maxItems": MAX_REQUIREMENTS}}
    if contract:
        properties.update({"goal": {"type": "string"}, "unknowns": {**strings, "maxItems": 3},
                           "assumptions": {**strings, "maxItems": 4}, "success_criteria": {**strings, "maxItems": 5}})
    return {"type": "object", "properties": properties, "required": ["analysis", "requirements"]}


def _one_line(value) -> str:
    return " ".join(str(value or "").split())


def _json_object(text: str) -> dict | None:
    """The JSON object of the answer (bare, fenced, or with text around it); None when there is none."""
    candidate = CODE_FENCE.sub("", text).strip()
    for attempt in (candidate, candidate[candidate.find("{"):candidate.rfind("}") + 1]):
        if attempt.startswith("{"):
            try:
                data = json.loads(attempt)
            except ValueError:
                continue
            if isinstance(data, dict):
                return data
    return None


def render_list(data: dict) -> str:
    """The JSON fields as the lines the extraction parser reads: the numbered requirements, then the contract lines."""
    items = data.get("requirements")
    if isinstance(items, str):                         # a model that wrote the list as one text: already numbered lines
        lines = [items.strip()] if items.strip() else []
    else:
        texts = [_one_line(item) for item in (items if isinstance(items, list) else [])]
        lines = [f"{n}. {text}" for n, text in enumerate([t for t in texts if t], 1)]
    for key, label in CONTRACT_LINES:
        values = data.get(key)
        for value in ([values] if isinstance(values, str) else values if isinstance(values, list) else []):
            if _one_line(value):
                lines.append(f"{label}: {_one_line(value)}")
    return "\n".join(lines)


def _analysis_text(text: str) -> str:
    return ANALYSIS_HEADING.sub("", text.strip(), count=1).strip()


def parse_answer(text: str) -> Answer:
    """
    The two parts of the merged answer. A JSON object (structured mode, or a model that answered in JSON anyway)
    gives both from its fields; a text answer gives the analysis before the REQUIREMENTS heading and the list after
    it; without the heading the whole text is the analysis (the caller then builds the deterministic checklist).
    """
    clean = THINK_BLOCK.sub("", text or "").strip()
    data = _json_object(clean)
    if data is not None:
        return Answer(_analysis_text(str(data.get("analysis") or "")), render_list(data), True)
    match = HEADING_LINE.search(clean)
    if match is None:
        return Answer(_analysis_text(clean), "")
    listed = "\n".join(part for part in (match.group(1), clean[match.end():].strip()) if part)
    return Answer(_analysis_text(clean[:match.start()]), listed)
