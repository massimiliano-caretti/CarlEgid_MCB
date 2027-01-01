"""
A blueprint drafted from a coding request, one part at a time, by the turn's own model under a constrained output
(the parts' JSON schemas as Ollama `format`): small models fill short, typed fields far more reliably than they write
long documents.

    light   ONE call: the needs (sentence, priority, scenarios, measures), at most three questions with their
            suggested answers, the assumptions
    full    a SECOND call: the steps (what, which needs, after which steps, which files), given the needs and the
            project's existing modules

Everything a rule can do is done by code, never by a model round: ids renumbered in order (N-01..., S-01...), a
step's references to unknown needs / steps dropped, empty scenarios and needs dropped, questions cut to three with a
suggested answer taken from the first choice when missing. Then the audit; ONE repair call at most, only for the
stop / high findings a model can mend (REPAIRABLE), of the part that holds them.

The prompts are short and fixed (the same system text every time: the model's prompt cache keeps it); the request,
the existing-facts block (facts.render: existing code is context, never a need) and the charter's principles go in
the user message. `ask(system, user, schema, max_tokens)` is the caller's model call; it returns the raw text.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from engine.coding.blueprint import audit as auditing
from engine.coding.blueprint.charter import Charter
from engine.coding.blueprint.finding import Finding
from engine.coding.blueprint.model import (MAX_QUESTIONS, NEED_SCHEMA, QUESTION_SCHEMA, STEP_SCHEMA, Blueprint, Need,
                                           Question, Step)
from engine.coding.blueprint.sizing import FULL, LIGHT

Ask = Callable[[str, str, dict, int], Awaitable[str]]

NEEDS_SYSTEM = (
    "You write the NEEDS of a coding request as JSON. A need is one sentence a test can check, with a priority "
    "(1 = the smallest useful delivery), one or more scenarios (given / when / then: concrete values, no adjectives "
    "like fast or robust) and, only when it has one, a measure with a number and its unit. The existing code listed "
    "is context: reuse it, never list it as a need. Ask at most three questions, only when the answer changes the "
    "code; each has short choices and the answer you suggest. Every other doubt is an assumption you state. JSON only.")
STEPS_SYSTEM = (
    "You split the needs into STEPS of work as JSON. A step says what it does, which needs it serves (their ids), "
    "which steps must come first (their ids) and which files it touches (paths relative to the project; existing "
    "files from the list when they fit). Two steps with no order between them never touch the same file. Few, "
    "concrete steps. JSON only.")
REPAIR_LINE = "Your previous JSON had these problems; send it again with them fixed:\n"
NEEDS_PART = {"type": "object", "properties": {
    "title": {"type": "string"}, "intent": {"type": "string"},
    "needs": {"type": "array", "items": NEED_SCHEMA, "minItems": 1},
    "questions": {"type": "array", "items": QUESTION_SCHEMA, "maxItems": MAX_QUESTIONS},
    "assumptions": {"type": "array", "items": {"type": "string"}}},
    "required": ["title", "needs"], "additionalProperties": False}
STEPS_PART = {"type": "object", "properties": {"steps": {"type": "array", "items": STEP_SCHEMA, "minItems": 1}},
              "required": ["steps"], "additionalProperties": False}
NEEDS_TOKENS, STEPS_TOKENS = 900, 700
REPAIRABLE = {"need.no_text", "need.no_scenario", "need.no_step", "step.no_text", "step.no_need", "steps.cycle",
              "steps.shared_files"}
NEEDS_CODES = {"need.no_text", "need.no_scenario"}
LIGHT_SKIP = {"need.no_step", "needs.no_first"}         # a light blueprint has no steps by design
MAX_REQUEST_CHARS, MAX_FACTS_CHARS = 4000, 3000


@dataclass
class DraftStats:
    calls: int = 0
    repairs: int = 0
    prompt_chars: int = 0
    reply_chars: int = 0
    invalid: int = 0                     # replies that were not the JSON asked for
    millis: float = 0.0
    fixed: list[str] = field(default_factory=list)      # what code mended without a model call

    @property
    def tokens(self) -> int:             # the usual 4 characters per token, prompt and reply
        return (self.prompt_chars + self.reply_chars) // 4

    def to_dict(self) -> dict:
        return {"calls": self.calls, "repairs": self.repairs, "tokens": self.tokens, "invalid": self.invalid,
                "millis": self.millis, "fixed": list(self.fixed)}


def _json(text: str) -> dict:
    text = str(text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```\w*\s*|\s*```$", "", text)
    try:
        value = json.loads(text)
    except ValueError:
        found = re.search(r"\{.*\}", text, re.DOTALL)
        try:
            value = json.loads(found.group(0)) if found else {}
        except ValueError:
            value = {}
    return value if isinstance(value, dict) else {}


async def _call(ask: Ask, stats: DraftStats, system: str, user: str, schema: dict, tokens: int) -> dict:
    stats.calls += 1
    stats.prompt_chars += len(system) + len(user)
    reply = await ask(system, user, schema, tokens)
    stats.reply_chars += len(reply or "")
    data = _json(reply)
    stats.invalid += not data
    return data


# --- what code mends -------------------------------------------------------------------------------------------------

def needs_from(data: dict, stats: DraftStats) -> tuple[list[Need], list[Question], list[str], str, str]:
    needs = []
    for item in data.get("needs") or []:
        if not isinstance(item, dict):
            continue
        need = Need.from_dict({**item, "id": "N-00"})
        need.scenarios = [s for s in need.scenarios if s.when.strip() or s.then.strip()]
        if need.text:
            needs.append(need)
    for position, need in enumerate(needs, 1):
        need.id = f"N-{position:02d}"
    questions = [Question.from_dict(item) for item in data.get("questions") or []]
    questions = [q for q in questions if q.ask]
    if len(questions) > MAX_QUESTIONS:
        stats.fixed.append(f"questions cut to {MAX_QUESTIONS}")
    questions = questions[:MAX_QUESTIONS]
    for question in questions:
        if not question.suggested and question.choices:
            question.suggested = question.choices[0]
            stats.fixed.append("a suggested answer from the first choice")
    assumptions = list(dict.fromkeys(str(item).strip() for item in data.get("assumptions") or [] if str(item).strip()))
    return needs, questions, assumptions, str(data.get("title") or "").strip(), str(data.get("intent") or "").strip()


def steps_from(data: dict, needs: list[Need], stats: DraftStats) -> list[Step]:
    known = {need.id for need in needs}
    raw = [Step.from_dict(item) for item in data.get("steps") or [] if isinstance(item, dict)]
    raw = [step for step in raw if step.does]
    renamed = {step.id: f"S-{position:02d}" for position, step in enumerate(raw, 1) if step.id}
    steps = []
    for position, step in enumerate(raw, 1):
        serves = [need for need in dict.fromkeys(step.serves) if need in known]
        after = [renamed[item] for item in dict.fromkeys(step.after) if item in renamed and renamed[item] !=
                 f"S-{position:02d}"]
        if len(serves) < len(step.serves) or len(after) < len(step.after):
            stats.fixed.append(f"S-{position:02d}: references to unknown needs or steps dropped")
        files = list(dict.fromkeys(re.sub(r"^\./", "", path) for path in step.files if path))
        steps.append(Step(f"S-{position:02d}", step.does, serves, after, files))
    return steps


# --- the draft -------------------------------------------------------------------------------------------------------

def _findings(blueprint: Blueprint, charter: Charter | None, size: str) -> list[Finding]:
    report = auditing.audit(blueprint, charter)
    return [item for item in report.findings if not (size == LIGHT and (item.code in LIGHT_SKIP or
                                                                         item.code.startswith("step")))]


def _problems(findings: list[Finding], codes: set[str]) -> str:
    return "\n".join(f"- {item.code} {item.subject}: {item.message}" for item in findings
                     if item.severity in ("stop", "high") and item.code in codes)


def _needs_message(request: str, facts: str, principles: list[str]) -> str:
    parts = [f"Request:\n{request[:MAX_REQUEST_CHARS]}"]
    if facts:
        parts.append(facts[:MAX_FACTS_CHARS])
    if principles:
        parts.append("Project principles:\n" + "\n".join(f"- {line}" for line in principles))
    return "\n\n".join(parts)


def _steps_message(needs: list[Need], facts: str) -> str:
    listed = [{"id": need.id, "text": need.text} for need in needs]
    return "Needs:\n" + json.dumps(listed, ensure_ascii=False) + ("\n\n" + facts[:MAX_FACTS_CHARS] if facts else "")


async def draft(ask: Ask, slug: str, request: str, size: str, facts: str = "", charter: Charter | None = None,
                ) -> tuple[Blueprint, DraftStats, list[Finding]]:
    """A blueprint for the request at a size (light / full), its cost, and the audit's findings left."""
    started = time.perf_counter()
    stats = DraftStats()
    principles = charter.prose() if charter is not None else []
    message = _needs_message(request, facts, principles)
    data = await _call(ask, stats, NEEDS_SYSTEM, message, NEEDS_PART, NEEDS_TOKENS)
    needs, questions, assumptions, title, intent = needs_from(data, stats)
    blueprint = Blueprint(slug, title or slug.replace("-", " "), intent, needs, [], questions, assumptions)
    steps_data: dict = {}
    if size == FULL and needs:
        steps_data = await _call(ask, stats, STEPS_SYSTEM, _steps_message(needs, facts), STEPS_PART, STEPS_TOKENS)
        blueprint.steps = steps_from(steps_data, needs, stats)
    findings = _findings(blueprint, charter, size)
    needs_problems = _problems(findings, NEEDS_CODES) if needs else "- no need could be read"
    steps_problems = _problems(findings, REPAIRABLE - NEEDS_CODES) if size == FULL else ""
    if needs_problems:                                   # one repair at most: the part that holds the problems
        stats.repairs += 1
        again = await _call(ask, stats, NEEDS_SYSTEM, message + "\n\n" + REPAIR_LINE + needs_problems
                            + "\n" + json.dumps(data, ensure_ascii=False)[:3000], NEEDS_PART, NEEDS_TOKENS)
        needs, questions, assumptions, title, intent = needs_from(again, stats)
        if needs:
            blueprint.needs, blueprint.questions, blueprint.assumptions = needs, questions, assumptions
            blueprint.title, blueprint.intent = title or blueprint.title, intent or blueprint.intent
            if size == FULL:
                blueprint.steps = steps_from(steps_data, blueprint.needs, stats)
    elif steps_problems:
        stats.repairs += 1
        again = await _call(ask, stats, STEPS_SYSTEM, _steps_message(needs, facts) + "\n\n" + REPAIR_LINE
                            + steps_problems + "\n" + json.dumps(steps_data, ensure_ascii=False)[:3000],
                            STEPS_PART, STEPS_TOKENS)
        steps = steps_from(again, needs, stats)
        if steps:
            blueprint.steps = steps
    stats.millis = round((time.perf_counter() - started) * 1000, 1)
    return blueprint, stats, _findings(blueprint, charter, size)


async def add_steps(ask: Ask, blueprint: Blueprint, facts: str = "") -> DraftStats:
    """A light blueprint grown to full: only its steps drafted (its needs, questions and proofs are kept)."""
    started = time.perf_counter()
    stats = DraftStats()
    data = await _call(ask, stats, STEPS_SYSTEM, _steps_message(blueprint.needs, facts), STEPS_PART, STEPS_TOKENS)
    blueprint.steps = steps_from(data, blueprint.needs, stats)
    stats.millis = round((time.perf_counter() - started) * 1000, 1)
    return stats


def blocking(findings: list[Finding], size: str) -> list[Finding]:
    """The findings that stop the work at this size (a light blueprint has no steps by design)."""
    return [item for item in findings if item.severity == "stop"
            and not (size == LIGHT and (item.code in LIGHT_SKIP or item.code.startswith("step")))]


__all__ = ["DraftStats", "NEEDS_PART", "NEEDS_SYSTEM", "REPAIRABLE", "STEPS_PART", "STEPS_SYSTEM", "add_steps",
           "blocking", "draft", "needs_from", "steps_from"]
