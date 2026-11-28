"""
The parts of a blueprint, read from and written to plain dicts (YAML / JSON), with their JSON schemas.

A need's hash covers what it asks (its sentence, scenarios and measures), not its id or priority: when the hash moves
the need asks something else, and the proofs that settled it no longer prove it (trace.drift). The schemas are the
same shapes, strict enough to serve as a model's constrained output format (Ollama `format`) one part at a time.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

NEED_ID = re.compile(r"^N-\d{2,3}$")
STEP_ID = re.compile(r"^S-\d{2,3}$")
MAX_QUESTIONS = 3
PRIORITIES = (1, 2, 3)                  # 1 = the smallest useful delivery, 3 = nice to have
FORMAT = 1                              # the blueprint file's format version


def _texts(value: Any) -> list[str]:
    return [str(item).strip() for item in (value or []) if str(item).strip()]


@dataclass
class Scenario:
    given: str = ""
    when: str = ""
    then: str = ""

    def to_dict(self) -> dict:
        return {"given": self.given, "when": self.when, "then": self.then}

    @classmethod
    def from_dict(cls, data: Any) -> Scenario:
        data = data if isinstance(data, dict) else {}
        return cls(*(str(data.get(key) or "").strip() for key in ("given", "when", "then")))


@dataclass
class Measure:
    what: str = ""
    target: str = ""                    # a number with its unit: "< 200 ms", ">= 95 %", "0 errors"

    def to_dict(self) -> dict:
        return {"what": self.what, "target": self.target}

    @classmethod
    def from_dict(cls, data: Any) -> Measure:
        data = data if isinstance(data, dict) else {"what": str(data or "")}
        return cls(str(data.get("what") or "").strip(), str(data.get("target") or "").strip())


@dataclass
class Need:
    id: str
    text: str
    priority: int = 1
    scenarios: list[Scenario] = field(default_factory=list)
    measures: list[Measure] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"id": self.id, "text": self.text, "priority": self.priority,
                "scenarios": [item.to_dict() for item in self.scenarios],
                "measures": [item.to_dict() for item in self.measures]}

    @classmethod
    def from_dict(cls, data: dict) -> Need:
        priority = data.get("priority", 1)
        return cls(str(data.get("id") or "").strip(), str(data.get("text") or "").strip(),
                   int(priority) if str(priority).isdigit() else 1,
                   [Scenario.from_dict(item) for item in data.get("scenarios") or []],
                   [Measure.from_dict(item) for item in data.get("measures") or []])

    def digest(self) -> str:
        """What the need asks, hashed: its sentence, scenarios and measures (not its id nor its priority)."""
        body = {"text": " ".join(self.text.split()),
                "scenarios": [item.to_dict() for item in self.scenarios],
                "measures": [item.to_dict() for item in self.measures]}
        return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


@dataclass
class Question:
    ask: str
    choices: list[str] = field(default_factory=list)
    suggested: str = ""                 # the answer taken if nobody answers
    answer: str = ""                    # empty = still open: it blocks the steps

    def to_dict(self) -> dict:
        return {"ask": self.ask, "choices": list(self.choices), "suggested": self.suggested, "answer": self.answer}

    @classmethod
    def from_dict(cls, data: Any) -> Question:
        data = data if isinstance(data, dict) else {"ask": str(data or "")}
        return cls(str(data.get("ask") or "").strip(), _texts(data.get("choices")),
                   str(data.get("suggested") or "").strip(), str(data.get("answer") or "").strip())


@dataclass
class Step:
    id: str
    does: str
    serves: list[str] = field(default_factory=list)       # the needs it delivers
    after: list[str] = field(default_factory=list)        # the steps that must come first
    files: list[str] = field(default_factory=list)        # the files it touches (posix, relative to the project)

    def to_dict(self) -> dict:
        return {"id": self.id, "does": self.does, "serves": list(self.serves), "after": list(self.after),
                "files": list(self.files)}

    @classmethod
    def from_dict(cls, data: dict) -> Step:
        return cls(str(data.get("id") or "").strip(), str(data.get("does") or "").strip(), _texts(data.get("serves")),
                   _texts(data.get("after")), [path.replace("\\", "/") for path in _texts(data.get("files"))])


@dataclass
class Blueprint:
    slug: str
    title: str = ""
    intent: str = ""                                       # one paragraph: who wants what, and why
    needs: list[Need] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    questions: list[Question] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    settled: dict = field(default_factory=dict)            # need id -> {"digest", "files": {path: sha}, "at"}

    def to_dict(self) -> dict:
        return {"format": FORMAT, "slug": self.slug, "title": self.title, "intent": self.intent,
                "needs": [item.to_dict() for item in self.needs], "steps": [item.to_dict() for item in self.steps],
                "questions": [item.to_dict() for item in self.questions], "assumptions": list(self.assumptions),
                "settled": {key: self.settled[key] for key in sorted(self.settled)}}

    @classmethod
    def from_dict(cls, data: dict) -> Blueprint:
        data = data if isinstance(data, dict) else {}
        settled = data.get("settled") if isinstance(data.get("settled"), dict) else {}
        return cls(str(data.get("slug") or "").strip(), str(data.get("title") or "").strip(),
                   str(data.get("intent") or "").strip(),
                   [Need.from_dict(item) for item in data.get("needs") or [] if isinstance(item, dict)],
                   [Step.from_dict(item) for item in data.get("steps") or [] if isinstance(item, dict)],
                   [Question.from_dict(item) for item in data.get("questions") or []],
                   _texts(data.get("assumptions")), dict(settled))

    def need(self, need_id: str) -> Need | None:
        return next((item for item in self.needs if item.id == need_id), None)

    def next_need_id(self) -> str:
        return _next_id("N", [item.id for item in self.needs])

    def next_step_id(self) -> str:
        return _next_id("S", [item.id for item in self.steps])


def _next_id(prefix: str, taken: list[str]) -> str:
    numbers = [int(item.split("-", 1)[1]) for item in taken if re.fullmatch(rf"{prefix}-\d+", item)]
    return f"{prefix}-{max(numbers, default=0) + 1:02d}"


# --- JSON schemas: one per part, for a constrained model output and for validation ---------------------------------

_TEXT = {"type": "string"}
_LIST = {"type": "array", "items": _TEXT}
SCENARIO_SCHEMA = {"type": "object", "properties": {"given": _TEXT, "when": _TEXT, "then": _TEXT},
                   "required": ["given", "when", "then"], "additionalProperties": False}
MEASURE_SCHEMA = {"type": "object", "properties": {"what": _TEXT, "target": _TEXT}, "required": ["what", "target"],
                  "additionalProperties": False}
NEED_SCHEMA = {"type": "object", "properties": {
    "id": {"type": "string", "pattern": NEED_ID.pattern}, "text": _TEXT,
    "priority": {"type": "integer", "enum": list(PRIORITIES)},
    "scenarios": {"type": "array", "items": SCENARIO_SCHEMA, "minItems": 1},
    "measures": {"type": "array", "items": MEASURE_SCHEMA}},
    "required": ["id", "text", "priority", "scenarios"], "additionalProperties": False}
QUESTION_SCHEMA = {"type": "object", "properties": {"ask": _TEXT, "choices": _LIST, "suggested": _TEXT,
                                                    "answer": _TEXT},
                   "required": ["ask", "suggested"], "additionalProperties": False}
STEP_SCHEMA = {"type": "object", "properties": {
    "id": {"type": "string", "pattern": STEP_ID.pattern}, "does": _TEXT, "serves": _LIST, "after": _LIST,
    "files": _LIST}, "required": ["id", "does", "serves"], "additionalProperties": False}
BLUEPRINT_SCHEMA = {"type": "object", "properties": {
    "format": {"type": "integer"}, "slug": _TEXT, "title": _TEXT, "intent": _TEXT,
    "needs": {"type": "array", "items": NEED_SCHEMA}, "steps": {"type": "array", "items": STEP_SCHEMA},
    "questions": {"type": "array", "items": QUESTION_SCHEMA, "maxItems": MAX_QUESTIONS},
    "assumptions": _LIST, "settled": {"type": "object"}}, "required": ["slug", "needs"]}
SCHEMAS = {"scenario": SCENARIO_SCHEMA, "measure": MEASURE_SCHEMA, "need": NEED_SCHEMA, "question": QUESTION_SCHEMA,
           "step": STEP_SCHEMA, "blueprint": BLUEPRINT_SCHEMA}


__all__ = ["BLUEPRINT_SCHEMA", "Blueprint", "FORMAT", "MAX_QUESTIONS", "Measure", "NEED_ID", "NEED_SCHEMA", "Need",
           "PRIORITIES", "Question", "SCHEMAS", "STEP_ID", "Scenario", "Step"]
