"""
The method library (RSN-2): one versioned data card per method in cards/<id>.json, validated when loaded. A card is
data, never code: the matcher (matcher.py) reads its signature and its applicability conditions; the model only ever
sees one short hint built from it. The system never edits a card (the owner's rule: it never edits its own rules); a
new or changed card is a reviewed commit, and a learned method stays a candidate outside this folder until it passes
held-out problems (TODO_LIST 1.0b).

  {"id", "version",                 the versioned id is "<id>@<version>" (RSN-M3's candidates, the exposure record)
   "name",
   "signature": {"objective": [S], "any": ["relation:K" | "property:P" | "constraint:C" | "domain:D"]},
                                    a structure resembles the method when its objective is listed and one atom holds
   "applicable_when": [{"id", "text", "test"}],   every one must hold, else the analogy is refused (matcher.TESTS)
   "limitations": [text], "principle", "prerequisite", "counterexample",   the abstracted experience (RSN-8's format)
   "solver": {"kind": "math_lab", "operation"} | {"kind": "methods", "function"}, "call": how the model runs it},
   "domains": [domain],             where it is known to apply (never the benchmark's held-out domain)
   "example": {"problem", "structure", "solver_args", "expected": [[path, value, tolerance]], "answer", "variants"?}}
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from engine.agents.reasoning import representation as rep

CARDS_DIR = Path(__file__).resolve().parent / "cards"
REQUIRED = ("id", "version", "name", "signature", "applicable_when", "limitations", "principle", "prerequisite",
            "counterexample", "solver", "domains", "example")
TEXT_LIMIT = 200
ATOMS = {"relation": rep.RELATIONS, "property": rep.PROPERTIES, "constraint": rep.CONSTRAINTS, "domain": rep.DOMAINS}
# condition test -> the vocabulary its argument comes from (None: quantity names or counts)
TESTS = {"relation": rep.RELATIONS, "no_relation": rep.RELATIONS, "property": rep.PROPERTIES,
         "no_property": rep.PROPERTIES, "constraint": rep.CONSTRAINTS, "no_constraint": rep.CONSTRAINTS,
         "domain": rep.DOMAINS, "no_domain": rep.DOMAINS, "objective": rep.OBJECTIVES, "less": None, "at_least": None,
         "quantities": None, "constraints_at_least": None, "entities_at_least": None, "any_of": None}
OPTIONS = {"times", "or_minimised"}           # less / at_least: right side times a quantity; held when it is chosen
SOLVER_KINDS = {"math_lab": "operation", "methods": "function"}


@dataclass(frozen=True)
class Card:
    data: dict

    @property
    def id(self) -> str:
        return self.data["id"]

    @property
    def version(self) -> int:
        return int(self.data["version"])

    @property
    def key(self) -> str:
        return f"{self.id}@{self.version}"

    def __getitem__(self, name: str) -> Any:
        return self.data[name]


def _test_problems(test: Any, where: str) -> list[str]:
    if not isinstance(test, dict) or not test or not set(list(test)[1:]) <= OPTIONS:
        return [f"{where}: a test is one {{kind: argument}} (options: {', '.join(sorted(OPTIONS))})"]
    kind = next(iter(test))
    if kind not in TESTS:
        return [f"{where}: unknown test {kind}"]
    if kind == "any_of":
        return [p for i, sub in enumerate(test[kind]) for p in _test_problems(sub, f"{where}.any_of[{i}]")]
    vocabulary, argument = TESTS[kind], test[kind]
    values = argument if isinstance(argument, list) else [argument]
    if vocabulary is not None and not all(v in vocabulary for v in values):
        return [f"{where}: {kind} {argument} not in the structure's vocabulary"]
    if kind in ("less", "at_least") and not (isinstance(argument, list) and len(argument) == 2):
        return [f"{where}: {kind} compares two quantities"]
    return []


def validate(data: Any) -> list[str]:
    """The problems of one card ([] = a valid card)."""
    if not isinstance(data, dict):
        return ["not a JSON object"]
    problems = [f"missing {key}" for key in REQUIRED if key not in data]
    if problems:
        return problems
    if not isinstance(data["version"], int) or data["version"] < 1:
        problems.append("version must be a positive integer")
    signature = data["signature"]
    if not set(signature.get("objective") or []) <= set(rep.OBJECTIVES) or not signature.get("objective"):
        problems.append("signature.objective must list objectives")
    for atom in signature.get("any") or []:
        kind, _, value = str(atom).partition(":")
        if value not in ATOMS.get(kind, ()):
            problems.append(f"signature atom {atom} unknown")
    if not signature.get("any"):
        problems.append("signature.any must list at least one atom")
    ids = [c.get("id") for c in data["applicable_when"] if isinstance(c, dict)]
    if not ids or len(ids) != len(set(ids)) or len(ids) != len(data["applicable_when"]):
        problems.append("applicable_when needs conditions with distinct ids")
    for condition in data["applicable_when"]:
        if isinstance(condition, dict):
            if not condition.get("text"):
                problems.append(f"condition {condition.get('id')} has no text")
            problems += _test_problems(condition.get("test"), f"condition {condition.get('id')}")
    for key in ("principle", "prerequisite", "counterexample"):
        if not isinstance(data[key], str) or not data[key].strip() or len(data[key]) > TEXT_LIMIT:
            problems.append(f"{key} must be a text of at most {TEXT_LIMIT} characters")
    solver = data["solver"]
    if not isinstance(solver, dict) or solver.get("kind") not in SOLVER_KINDS or \
            not solver.get(SOLVER_KINDS.get(solver.get("kind"), "")) or not solver.get("call"):
        problems.append("solver needs kind (math_lab | methods), its operation / function and call")
    example = data["example"]
    if not isinstance(example, dict) or not all(k in example for k in ("problem", "structure", "solver_args",
                                                                        "expected", "answer")):
        problems.append("example needs problem, structure, solver_args, expected, answer")
    elif rep.parse_object(example["structure"])[0] is None:
        problems.append("example.structure does not meet the structure schema")
    if not data["domains"] or not all(isinstance(d, str) for d in data["domains"]):
        problems.append("domains must list where the method applies")
    return problems


@lru_cache(maxsize=1)
def load(folder: str = str(CARDS_DIR)) -> tuple[Card, ...]:
    """Every card of the library, validated (ValueError naming the card and its problems otherwise)."""
    cards = []
    for path in sorted(Path(folder).glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        problems = validate(data)
        if not problems and data["id"] != path.stem:
            problems = [f"id {data['id']} differs from the file name"]
        if problems:
            raise ValueError(f"method card {path.name}: {'; '.join(problems)}")
        cards.append(Card(data))
    return tuple(cards)


def version(cards: tuple[Card, ...] | None = None) -> str:
    """The library's version: its cards' versioned ids and a hash of their content."""
    cards = load() if cards is None else cards
    digest = hashlib.sha256(json.dumps([c.data for c in cards], sort_keys=True).encode()).hexdigest()[:12]
    return f"{len(cards)} cards {digest}"
