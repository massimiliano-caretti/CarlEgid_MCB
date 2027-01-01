"""
One subtask experience (RSN-8), structurally aligned (Shen et al., ICML 2026): a CATEGORY of subtask, its localized
INTENT, and the abstracted experience (PRINCIPLE, PREREQUISITE, COUNTEREXAMPLE), never a patch, never a hidden-test
detail. Its structural SIGNATURE is what retrieval aligns on: the objectives it served, the structure atoms present
when it worked (the method cards' atoms: "relation:K", "property:P", "constraint:C", "domain:D"), the atoms it needs
(REQUIRES, its prerequisite made checkable) and the atoms that refute it (EXCLUDES, its counterexample made
checkable). Pure data and pure functions: no model, no database.

The versioned key is "<id>@<version>" (RSN-M3's candidates, the exposure record, RSN-DATA's rows). Statuses:
candidate (written by the idle distillation, RSN-9, never retrieved), active (promoted by the LAB-2c validation on
held-out development tasks, promotion.py), retired (refused by it, or replaced). The system never edits a rule or a
permission from here: an entry is one optional hint line, nothing else.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from functools import cached_property
from typing import Any

from engine.agents.reasoning import representation as rep

CANDIDATE, ACTIVE, RETIRED = "candidate", "active", "retired"
STATUSES = (CANDIDATE, ACTIVE, RETIRED)
# The subtask categories: the structure's objectives as work (optimise...) and the coding subtasks of a verified run
CATEGORIES = ("optimise", "search", "count", "decide", "estimate", "explain", "localize", "reproduce", "implement",
              "debug", "verify")
OBJECTIVE_CATEGORY = {"min": "optimise", "max": "optimise", "find": "search", "count": "count", "decide": "decide",
                      "estimate": "estimate", "explain": "explain"}
INTENT_CHARS = 140
TEXT_CHARS = 200                     # as a method card's principle / prerequisite / counterexample
MAX_ATOMS = 12
ATOM_KINDS = {"relation": rep.RELATIONS, "property": rep.PROPERTIES, "constraint": rep.CONSTRAINTS,
              "domain": rep.DOMAINS}
# Never a patch or a hidden-test detail (precision first: a wrong experience is worse than none)
LEAKS = (
    (re.compile(r"```|^\s*(?:\+\+\+|---|@@)|diff --git", re.MULTILINE), "a patch or a code block"),
    (re.compile(r"\bdef \w+\s*\(|\bclass \w+\s*[(:]|\bimport \w|\bassert\b"), "code"),
    (re.compile(r"\btest_\w+|\bhidden\b|\bpytest\b|\bunittest\b", re.IGNORECASE), "a test detail"),
    (re.compile(r"[\w./\\-]+\.(?:py|js|ts|tsx|java|go|rs|c|cc|cpp|h|rb|php|cs|kt|swift|sh)\b"), "a file name"),
    (re.compile(r"\w:\d+\b|\bline \d+", re.IGNORECASE), "a line reference"),
)
WORD = re.compile(r"[a-z][a-z0-9_]{2,}")
STOP = frozenset("the and for with that this from into when then than each every one are was were not but its use "
                 "using used can may has have all any per via over under only".split())


def atoms_of(structure: rep.ProblemStructure) -> set[str]:
    """The structure's atoms (the method cards' vocabulary)."""
    return ({f"relation:{k}" for k in structure.relation_kinds()} | {f"property:{p}" for p in structure.properties}
            | {f"constraint:{k}" for k in structure.constraint_kinds()} | {f"domain:{d}" for d in structure.domains()})


def terms(text: str) -> frozenset[str]:
    """The intent's content words (lower case, 3+ characters, no stop words): the lexical part of retrieval."""
    return frozenset(w for w in WORD.findall(str(text or "").lower()) if w not in STOP)


def category_of(structure: rep.ProblemStructure) -> str:
    return OBJECTIVE_CATEGORY.get(structure.objective, "")


@dataclass
class Experience:
    category: str
    intent: str
    principle: str
    prerequisite: str
    counterexample: str
    objectives: list[str] = field(default_factory=list)     # the structure objectives it served
    atoms: list[str] = field(default_factory=list)          # the atoms present when it worked
    requires: list[str] = field(default_factory=list)       # atoms that must be present (its prerequisite)
    excludes: list[str] = field(default_factory=list)       # atoms that must be absent (its counterexample)
    method: str = ""                                        # a method card it refines (id), "" = none
    sources: list[str] = field(default_factory=list)        # the verified runs it came from (case id#seed)
    model: str = ""                                         # the model that distilled it
    status: str = CANDIDATE
    version: int = 1
    id: str = ""

    def __post_init__(self) -> None:
        if not self.id:
            digest = hashlib.sha256("\n".join((self.category, self.intent, self.principle)).encode()).hexdigest()
            self.id = "exp-" + digest[:12]

    @property
    def key(self) -> str:
        return f"{self.id}@{self.version}"

    @cached_property
    def aligned(self) -> frozenset[str]:
        """The atoms retrieval aligns on (present when it worked, and required); computed once per parsed entry."""
        return frozenset(self.atoms) | frozenset(self.requires)

    @cached_property
    def intent_terms(self) -> frozenset[str]:
        return terms(self.intent)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Experience) and self.to_dict() == other.to_dict()

    __hash__ = None

    @classmethod
    def from_dict(cls, data: dict) -> "Experience":
        known = {k: data[k] for k in cls.__dataclass_fields__ if k in data}
        return cls(**known)

    def hint(self, limit: int) -> str:
        """The one optional line for the hint slot: intent, principle, then the prerequisite and the counterexample as
        far as they fit."""
        text = f"Verified experience ({self.category}: {self.intent}): {self.principle}"
        for extra in (f" Needs: {self.prerequisite}", f" Not when: {self.counterexample}"):
            if len(text) + len(extra) <= limit:
                text += extra
        return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def _atom_problems(values: Any, name: str) -> list[str]:
    if not isinstance(values, list) or len(values) > MAX_ATOMS:
        return [f"{name} must list at most {MAX_ATOMS} atoms"]
    problems = []
    for atom in values:
        kind, _, value = str(atom).partition(":")
        if value not in ATOM_KINDS.get(kind, ()):
            problems.append(f"{name}: unknown atom {atom}")
    return problems


def leaks(text: str, forbidden: tuple[str, ...] | list[str] = ()) -> list[str]:
    """What in a text is a patch, code, a test detail, a file or line reference, or a forbidden term (a source
    task's id, its test names); [] = clean."""
    found = [why for pattern, why in LEAKS if pattern.search(text or "")]
    lowered = (text or "").lower()
    found += [f"the forbidden term {term!r}" for term in forbidden if term and len(term) >= 4 and term.lower() in lowered]
    return found


def validate(entry: Experience, forbidden: tuple[str, ...] | list[str] = ()) -> list[str]:
    """The problems of one entry ([] = a valid entry): schema, limits, and no leak in any text."""
    problems = []
    if entry.category not in CATEGORIES:
        problems.append(f"category {entry.category or '?'} not one of {'|'.join(CATEGORIES)}")
    if entry.status not in STATUSES or not isinstance(entry.version, int) or entry.version < 1:
        problems.append("status or version invalid")
    for name, limit in (("intent", INTENT_CHARS), ("principle", TEXT_CHARS), ("prerequisite", TEXT_CHARS),
                        ("counterexample", TEXT_CHARS)):
        value = getattr(entry, name)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            problems.append(f"{name} must be a text of at most {limit} characters")
        else:
            problems += [f"{name}: {why}" for why in leaks(value, forbidden)]
    if not entry.objectives or not set(entry.objectives) <= set(rep.OBJECTIVES):
        problems.append("objectives must list structure objectives")
    for name in ("atoms", "requires", "excludes"):
        problems += _atom_problems(getattr(entry, name), name)
    if not entry.atoms and not entry.requires:
        problems.append("atoms or requires must name the structure it aligns on")
    if set(entry.requires) & set(entry.excludes):
        problems.append("an atom both required and excluded")
    if not entry.sources:
        problems.append("sources must name the verified runs it came from")
    return problems
