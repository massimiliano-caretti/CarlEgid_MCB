"""
The deterministic structural matcher (RSN-2, switch reasoning.method_hints): from RSN-1's checked structure to the
method library. No model, no embedding, no randomness: the same structure always gives the same answer.

  1 candidates   a card whose signature the structure resembles (its objective listed, one signature atom present)
  2 conditions   EVERY applicability condition of a candidate is checked: held, failed, or not established (a
                 quantity the structure does not give); a candidate with any condition not held is REFUSED, with the
                 failed conditions named: a misleading analogy is never offered
  3 the choice   among the admissible ones, the most specific (signature atoms present, then positive conditions
                 held), ties by id; ONE short hint built from its card goes to the single hint slot (slot.py), never
                 forced (the line says it is optional)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from engine.agents.reasoning.methods.library import Card, load
from engine.agents.reasoning.representation import ProblemStructure
from engine.agents.reasoning.slot import HINT_CHARS, PREFIX

HELD, FAILED, UNKNOWN = "held", "failed", "not established"
POSITIVE = ("relation", "property", "constraint", "domain", "quantities")


@dataclass
class Verdict:
    card: Card
    atoms: int = 0                                         # signature atoms present
    held: list[str] = field(default_factory=list)          # condition ids
    failed: list[tuple[str, str, str]] = field(default_factory=list)    # (id, text, failed | not established)
    positive: int = 0                                      # positive conditions held (specificity)

    @property
    def admissible(self) -> bool:
        return not self.failed

    @property
    def key(self) -> str:
        return self.card.key


@dataclass
class Match:
    candidates: list[Verdict] = field(default_factory=list)
    chosen: Verdict | None = None

    @property
    def admissible(self) -> list[str]:
        return [v.key for v in self.candidates if v.admissible]

    @property
    def refused(self) -> dict[str, list[str]]:
        return {v.key: [cid for cid, _t, _w in v.failed] for v in self.candidates if not v.admissible}

    def reasons(self, key: str) -> list[str]:
        """The refused card's failed conditions in words."""
        verdict = next((v for v in self.candidates if v.key == key), None)
        return [f"{text} ({why})" for _cid, text, why in verdict.failed] if verdict else []


def atom_present(structure: ProblemStructure, atom: str) -> bool:
    kind, _, value = atom.partition(":")
    return value in {"relation": structure.relation_kinds(), "property": set(structure.properties),
                     "constraint": structure.constraint_kinds(), "domain": structure.domains()}.get(kind, set())


def evaluate(test: dict, structure: ProblemStructure) -> bool | None:
    """One applicability test: True, False, or None when the structure does not establish it."""
    kind = next(iter(test))
    argument = test[kind]
    values = argument if isinstance(argument, list) else [argument]
    q = structure.quantities
    if kind == "any_of":
        results = [evaluate(sub, structure) for sub in argument]
        return True if any(r is True for r in results) else (None if any(r is None for r in results) else False)
    if kind in ("relation", "no_relation"):
        present = any(v in structure.relation_kinds() for v in values)
    elif kind in ("property", "no_property"):
        present = any(v in structure.properties for v in values)
    elif kind in ("constraint", "no_constraint"):
        present = any(v in structure.constraint_kinds() for v in values)
    elif kind in ("domain", "no_domain"):
        present = any(v in structure.domains() for v in values)
    elif kind == "objective":
        return structure.objective in values
    elif kind == "quantities":
        return all(name in q for name in values) or None
    elif kind in ("less", "at_least"):
        left, right, times = values[0], values[1], test.get("times")
        if left not in q or right not in q:
            return None
        if times and times not in q:          # the multiplier not given: held only when it is what is minimised
            return True if test.get("or_minimised") and structure.objective == "min" else None
        factor = q[times] if times else 1.0
        return q[left] < q[right] * factor if kind == "less" else q[left] >= q[right]
    elif kind == "constraints_at_least":
        return len(structure.constraints) >= int(argument)
    elif kind == "entities_at_least":
        return len(structure.entities) >= int(argument)
    else:
        return None
    return not present if kind.startswith("no_") else present


def judge(card: Card, structure: ProblemStructure) -> Verdict | None:
    """The card's verdict on the structure (None when its signature does not resemble it)."""
    signature = card["signature"]
    if structure.objective not in signature["objective"]:
        return None
    atoms = sum(atom_present(structure, atom) for atom in signature["any"])
    if not atoms:
        return None
    verdict = Verdict(card, atoms)
    for condition in card["applicable_when"]:
        result = evaluate(condition["test"], structure)
        if result is True:
            verdict.held.append(condition["id"])
            verdict.positive += next(iter(condition["test"])) in POSITIVE
        else:
            verdict.failed.append((condition["id"], condition["text"], FAILED if result is False else UNKNOWN))
    return verdict


def match(structure: ProblemStructure, cards: tuple[Card, ...] | None = None) -> Match:
    found = Match()
    for card in load() if cards is None else cards:
        verdict = judge(card, structure)
        if verdict is not None:
            found.candidates.append(verdict)
    admissible = [v for v in found.candidates if v.admissible]
    if admissible:
        found.chosen = sorted(admissible, key=lambda v: (-v.atoms, -v.positive, v.card.id))[0]
    return found


def solver_name(card: Card) -> str:
    solver = card["solver"]
    if solver["kind"] == "math_lab":
        return f"math_lab {solver['operation']}"
    return f"run_python carlegid_math.methods.{solver['function']}"


def hint_text(card: Card, limit: int = HINT_CHARS - len(PREFIX)) -> str:
    """The one-line hint of a card: its name, its principle (cut to fit) and the solver to run."""
    head, tail = f"{card['name']}: ", f" Solver: {solver_name(card)}."
    room = max(40, limit - len(head) - len(tail))
    principle = card["principle"] if len(card["principle"]) <= room else card["principle"][:room - 3].rstrip() + "..."
    return head + principle + tail


def apply(contract: Any, structure: ProblemStructure, exposure: Any) -> Match:
    """Match, record the verdicts on the exposure, and offer the chosen method to the single hint slot."""
    from engine.agents.reasoning import slot
    from engine.agents.reasoning.methods.library import version
    from engine.llm.context.context_builder import estimate_text_tokens

    found = match(structure)
    exposure.matched, exposure.library_version = True, version()
    exposure.candidates = [v.key for v in found.candidates]
    exposure.admissible, exposure.refused = found.admissible, found.refused
    if found.chosen is not None and slot.offer(contract, hint_text(found.chosen.card), slot.METHOD):
        exposure.chosen, exposure.hint_sent, exposure.hint_source = found.chosen.key, True, slot.METHOD
        exposure.hint_tokens = estimate_text_tokens(contract.hint)
    return found
