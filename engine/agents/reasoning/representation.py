"""
Problem representation and abstraction (RSN-1, switch reasoning.problem_structure, OFF until the RSN-BENCH A/B).

On a turn the difficulty gate marks hard (turn_classification.complex_task_of: the chat runner sets
loop.reasoning_hard), the EXISTING intent side question (engine/agents/modes/requirements.py, the requirements +
Intent Contract call) also asks for ONE "STRUCTURE:" line of JSON: entities, relations, objective, variables,
constraints, properties, quantities, the essential facts and the conventions (details that do not decide the
answer). No extra model call; a simple turn, or the switch off, leaves the side question byte for byte as before.

The line is schema-checked here (parse): invalid JSON, a missing or unknown objective, or a non-object gives no
structure (and the reason); an unknown relation kind, domain, constraint kind or property drops that item and is
recorded. The checked structure joins the Intent Contract (contract.structure, two lines of its note) and is the
input of the method matcher (engine/agents/reasoning/methods/, RSN-2) and of the later rankers' feature contract
(features(): FEATURE_VERSION).
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any

FEATURE_VERSION = 1
STRUCTURE_ANSWER_TOKENS = 220                # room added to the side question's answer cap for the one line

OBJECTIVES = ("min", "max", "find", "count", "decide", "estimate", "explain")
RELATIONS = ("conflict", "together", "precedes", "connects", "depends_on", "causes", "transitions", "feeds_back",
             "measures", "flows_to")
DOMAINS = ("integer", "real", "boolean", "category", "order", "set")
CONSTRAINTS = ("all_different", "capacity", "order", "bound", "budget", "deadline", "equality", "logic", "other")
# Facts the model may assert about the problem (only when true): the matcher's applicability conditions read them
PROPERTIES = ("monotone", "threshold", "bounded", "nonnegative_costs", "negative_costs", "negative_cycle", "bottleneck",
              "visit_all", "overlapping_subproblems", "optimal_substructure", "independent_subproblems", "combinable",
              "random_arrivals", "memoryless", "steady_state", "uncertain", "prior_known", "likelihood_known",
              "observations_given", "model_known", "identifiable", "feedback", "positive_feedback", "finite_states",
              "many_objectives", "deduction", "exact_needed", "sampling_ok", "small_instance", "batchable",
              "repeated_inputs", "immutable_inputs", "order_dependent", "context_dependent")
LIMITS = {"entities": 24, "relations": 40, "variables": 16, "constraints": 16, "properties": 16, "quantities": 16,
          "essential": 8, "conventions": 8}
TEXT_CHARS = 120
NAME_CHARS = 48

# Model-facing (English): the side question's optional line (added only on a hard turn with the switch on)
REQUEST_LINE = (
    "STRUCTURE: <only for a problem to solve, plan or optimise> ONE line of JSON with keys entities [names], "
    "relations [{kind: K, between: [a, b]}], objective {sense: S, of}, variables [{name, domain: D}], constraints "
    "[{kind: C, text}], properties [P that hold], quantities {name: number}, essential [facts that decide the answer], "
    "conventions [details that do not]. K: " + "|".join(RELATIONS) + "; S: " + "|".join(OBJECTIVES) + "; D: "
    + "|".join(DOMAINS) + "; C: " + "|".join(CONSTRAINTS) + "; P: " + ", ".join(PROPERTIES) + ".\n")
LINE = re.compile(r"^\s*(?:[-*•]\s*)?\**\s*STRUCTURE\s*\**\s*:\s*\**\s*(.*?)\s*$", re.IGNORECASE)
TITLE = "Problem structure (abstract it; solve the structure)"


def _text(value: Any, limit: int = TEXT_CHARS) -> str:
    return " ".join(str(value if value is not None else "").split())[:limit]


@dataclass
class ProblemStructure:
    objective: str                                  # OBJECTIVES
    objective_of: str = ""
    entities: list[str] = field(default_factory=list)
    relations: list[dict] = field(default_factory=list)       # [{"kind": RELATIONS, "between": [names]}]
    variables: list[dict] = field(default_factory=list)       # [{"name", "domain": DOMAINS}]
    constraints: list[dict] = field(default_factory=list)     # [{"kind": CONSTRAINTS, "text"}]
    properties: list[str] = field(default_factory=list)       # PROPERTIES
    quantities: dict[str, float] = field(default_factory=dict)
    essential: list[str] = field(default_factory=list)
    conventions: list[str] = field(default_factory=list)

    # ------------------------------------------------------------------ reading
    def relation_kinds(self) -> set[str]:
        return {r["kind"] for r in self.relations}

    def constraint_kinds(self) -> set[str]:
        return {c["kind"] for c in self.constraints}

    def domains(self) -> set[str]:
        return {v["domain"] for v in self.variables}

    def features(self) -> dict[str, Any]:
        """The versioned feature contract of the structure (RSN-M3's structure features): flags and counts only,
        sorted keys, no free text (a ranker never learns from the user's words)."""
        found: dict[str, Any] = {"feature_version": FEATURE_VERSION, f"objective={self.objective}": 1,
                                 "entities": len(self.entities), "relations": len(self.relations),
                                 "variables": len(self.variables), "constraints": len(self.constraints),
                                 "quantities": len(self.quantities), "essential": len(self.essential),
                                 "conventions": len(self.conventions)}
        for kind in self.relation_kinds():
            found[f"relation={kind}"] = sum(r["kind"] == kind for r in self.relations)
        for kind in self.constraint_kinds():
            found[f"constraint={kind}"] = sum(c["kind"] == kind for c in self.constraints)
        for domain in self.domains():
            found[f"domain={domain}"] = 1
        for name in self.properties:
            found[f"property={name}"] = 1
        return dict(sorted(found.items()))

    # ------------------------------------------------------------------ the note
    def lines(self) -> list[str]:
        """The structure in the Intent note: up to three compact lines (each cut by the note's line limit)."""
        head = [f"objective {self.objective}" + (f" of {self.objective_of}" if self.objective_of else "")]
        for kind in sorted(self.relation_kinds()):
            pairs = ["-".join(r["between"]) for r in self.relations if r["kind"] == kind and r["between"]]
            head.append(f"{kind} " + (", ".join(pairs) if pairs else "(unnamed)"))
        body = []
        if self.variables:
            body.append("variables " + ", ".join(f"{v['name']}: {v['domain']}" for v in self.variables))
        if self.constraints:
            body.append("constraints " + "; ".join(c["text"] or c["kind"] for c in self.constraints))
        if self.properties:
            body.append("properties " + ", ".join(self.properties))
        if self.quantities:
            body.append("quantities " + ", ".join(f"{k}={v:g}" for k, v in self.quantities.items()))
        facts = []
        if self.essential:
            facts.append("essential: " + "; ".join(self.essential))
        if self.conventions:
            facts.append("conventions (do not decide the answer): " + "; ".join(self.conventions))
        return [f"{TITLE}: " + "; ".join(head)] + ["; ".join(body)] * bool(body) + [" | ".join(facts)] * bool(facts)

    # ------------------------------------------------------------------ state
    def to_state(self) -> dict:
        return asdict(self)

    @classmethod
    def from_state(cls, state: Any) -> "ProblemStructure | None":
        structure, _errors = parse_object(state if isinstance(state, dict) else None, stored=True)
        return structure


def _names(values: Any, limit: int, unique: bool = True) -> list[str]:
    found: list[str] = []
    for value in values if isinstance(values, list) else []:
        text = _text(value, NAME_CHARS)
        if text and (not unique or text not in found):
            found.append(text)
    return found[:limit]


def _items(values: Any, key: str, allowed: tuple[str, ...], limit: int, errors: list[str], make) -> list:
    found = []
    for value in values if isinstance(values, list) else []:
        kind = str(value.get(key) or "").strip().lower() if isinstance(value, dict) else ""
        if kind not in allowed:
            errors.append(f"dropped {key} {kind or '?'}")
            continue
        found.append(make(value, kind))
    if isinstance(values, list) and len(found) > limit:
        errors.append(f"cut to {limit}")
    return found[:limit]


def parse_object(data: dict | None, stored: bool = False) -> tuple[ProblemStructure | None, list[str]]:
    """A checked ProblemStructure from a JSON object (None and why when it does not meet the schema)."""
    if not isinstance(data, dict):
        return None, ["not a JSON object"]
    errors: list[str] = []
    objective = data.get("objective")
    if stored:
        sense, of = data.get("objective"), data.get("objective_of")
    elif isinstance(objective, dict):
        sense, of = objective.get("sense"), objective.get("of")
    else:
        sense, of = objective, ""
    sense = str(sense or "").strip().lower()
    if sense not in OBJECTIVES:
        return None, [f"objective {sense or 'missing'} not one of {'|'.join(OBJECTIVES)}"]
    known = {"entities", "relations", "objective", "objective_of", "variables", "constraints", "properties",
             "quantities", "essential", "conventions"}
    errors += [f"unknown field {key}" for key in data if key not in known]
    relations = _items(data.get("relations"), "kind", RELATIONS, LIMITS["relations"], errors,
                       lambda v, k: {"kind": k, "between": _names(v.get("between") or v.get("args"), 4, False)})
    variables = _items(data.get("variables"), "domain", DOMAINS, LIMITS["variables"], errors,
                       lambda v, k: {"name": _text(v.get("name"), NAME_CHARS) or "?", "domain": k})
    constraints = _items(data.get("constraints"), "kind", CONSTRAINTS, LIMITS["constraints"], errors,
                         lambda v, k: {"kind": k, "text": _text(v.get("text"))})
    properties = []
    for value in data.get("properties") if isinstance(data.get("properties"), list) else []:
        name = str(value or "").strip().lower()
        if name in PROPERTIES and name not in properties:
            properties.append(name)
        elif name not in PROPERTIES:
            errors.append(f"dropped property {name or '?'}")
    quantities: dict[str, float] = {}
    for key, value in (data.get("quantities") or {}).items() if isinstance(data.get("quantities"), dict) else []:
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and abs(value) < 1e15:
            quantities[_text(key, NAME_CHARS)] = float(value)
        else:
            errors.append(f"dropped quantity {_text(key, NAME_CHARS)}")
    structure = ProblemStructure(
        objective=sense, objective_of=_text(of), entities=_names(data.get("entities"), LIMITS["entities"]),
        relations=relations, variables=variables, constraints=constraints,
        properties=properties[:LIMITS["properties"]], quantities=dict(list(quantities.items())[:LIMITS["quantities"]]),
        essential=[_text(x) for x in data.get("essential") or [] if _text(x)][:LIMITS["essential"]]
        if isinstance(data.get("essential"), list) else [],
        conventions=[_text(x) for x in data.get("conventions") or [] if _text(x)][:LIMITS["conventions"]]
        if isinstance(data.get("conventions"), list) else [])
    return structure, errors


def parse(raw: str | None) -> tuple[ProblemStructure | None, list[str]]:
    """The STRUCTURE line's value -> (checked structure or None, the schema problems found)."""
    text = (raw or "").strip().strip("`")
    if not text:
        return None, ["no STRUCTURE line"]
    start = text.find("{")
    if start < 0:
        return None, ["no JSON object"]
    try:
        data, _end = json.JSONDecoder().raw_decode(text[start:])
    except ValueError as exc:
        return None, [f"invalid JSON ({exc.msg})"]
    return parse_object(data)


def split_line(answer: str) -> tuple[str, str | None]:
    """The side question's answer without its STRUCTURE line, and that line's value (None when absent)."""
    kept, found = [], None
    for line in (answer or "").splitlines():
        match = LINE.match(line)
        if match and found is None:
            found = match.group(1)
            continue
        kept.append(line)
    return "\n".join(kept), found


def wanted(loop: Any) -> bool:
    """The side question asks for the structure: reasoning.problem_structure on AND the turn marked hard."""
    if not getattr(loop, "reasoning_hard", False):
        return False
    reasoning = getattr(getattr(getattr(loop, "_services", None), "settings", None), "reasoning", None)
    return getattr(reasoning, "problem_structure", False) is True
