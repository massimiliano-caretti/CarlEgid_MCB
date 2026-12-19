"""
Retrieval of a subtask experience on a hard turn (RSN-8, switch reasoning.subtask_memory): deterministic, from RSN-1's
checked structure and the subtask's intent (the contract's goal and the structure's objective). No model call, no
embedding call, no randomness: the same structure, intent and store always give the same answer.

  1 candidates  an ACTIVE entry whose objectives include the structure's and that shares at least one atom with it
  2 conditions  its REQUIRES atoms all present and its EXCLUDES atoms all absent (its prerequisite and counterexample,
                made checkable), else refused with the atoms named: a misleading analogy is never offered
  3 the score   0.6 x structural overlap (Jaccard of the atoms) + 0.3 x the share of its intent's words in the turn's
                intent + 0.1 when its category is the structure's; at least MIN_SCORE; ties: more verified sources,
                then the key

THE PRECEDENCE RULE of the single hint slot (one hint at most, slot.py): a reviewed method card (RSN-2) that is
admissible takes the slot; a subtask experience takes it only when the slot is still empty (no admissible method, or
reasoning.method_hints off). The best experience that found the slot taken is recorded as suppressed, never sent.
Cards first because a card is reviewed data with a tested solver, an experience a learned line; RSN-M3's ranker may
later choose between them on measured outcomes (it reads both from the exposure record).

Embeddings: not used. The structural score is the alignment the item asks for; the request's cached vector (the
turn's embedding cache) would only re-rank ties, and reading it would touch the cache's counters on the turn path.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from engine.agents.reasoning.experience.entry import Experience, atoms_of, category_of, terms
from engine.agents.reasoning.representation import ProblemStructure

logger = logging.getLogger(__name__)

PRECEDENCE = "method>experience"
W_STRUCTURE, W_INTENT, W_CATEGORY = 0.6, 0.3, 0.1
MIN_SCORE = 0.5


@dataclass
class Retrieval:
    scores: dict[str, float] = field(default_factory=dict)         # admissible key -> score (above MIN_SCORE or not)
    refused: dict[str, list[str]] = field(default_factory=dict)    # key -> what failed
    chosen: Experience | None = None
    score: float = 0.0


def turn_intent(contract: Any, structure: ProblemStructure) -> frozenset[str]:
    """The subtask's intent words: the contract's goal and what the structure optimises."""
    return terms(f"{getattr(contract, 'goal', '') or ''} {structure.objective_of}")


def judge(entry: Experience, atoms: set[str], structure: ProblemStructure,
          intent: frozenset[str]) -> tuple[float | None, list[str]]:
    """(score, []) of an admissible entry, (None, reasons) of a refused one, (None, []) when it does not resemble."""
    if structure.objective not in entry.objectives:
        return None, []
    aligned = entry.aligned
    if not aligned & atoms:
        return None, []
    reasons = [f"needs {a} (not established)" for a in entry.requires if a not in atoms]
    reasons += [f"refuted by {a}" for a in entry.excludes if a in atoms]
    if reasons:
        return None, reasons
    structural = len(aligned & atoms) / len(aligned | atoms)
    own = entry.intent_terms
    lexical = len(own & intent) / len(own) if own else 0.0
    category = 1.0 if entry.category == category_of(structure) else 0.0
    return round(W_STRUCTURE * structural + W_INTENT * lexical + W_CATEGORY * category, 4), []


def retrieve(entries: list[Experience], structure: ProblemStructure, contract: Any = None) -> Retrieval:
    found = Retrieval()
    atoms, intent = atoms_of(structure), turn_intent(contract, structure)
    best: tuple | None = None
    for entry in entries:
        score, reasons = judge(entry, atoms, structure, intent)
        if reasons:
            found.refused[entry.key] = reasons
        if score is None:
            continue
        found.scores[entry.key] = score
        rank = (-score, -len(entry.sources), entry.key)
        if score >= MIN_SCORE and (best is None or rank < best[0]):
            best = (rank, entry)
    if best is not None:
        found.chosen, found.score = best[1], -best[0][0]
    return found


def apply(contract: Any, structure: ProblemStructure, exposure: Any, entries: list[Experience],
          memory_version: str = "") -> Retrieval:
    """Retrieve, record on the exposure, and offer the chosen entry to the single hint slot when it is still free."""
    from engine.agents.reasoning import slot
    from engine.llm.context.context_builder import estimate_text_tokens

    found = retrieve(entries, structure, contract)
    exposure.experience_matched, exposure.slot_rule, exposure.memory_version = True, PRECEDENCE, memory_version
    exposure.experience_scores, exposure.experience_refused = found.scores, found.refused
    if found.chosen is None:
        return found
    exposure.experience_chosen, exposure.experience_score = found.chosen.key, found.score
    if slot.offer(contract, found.chosen.hint(slot.HINT_CHARS - len(slot.PREFIX)), slot.EXPERIENCE):
        exposure.chosen, exposure.hint_sent, exposure.hint_source = found.chosen.key, True, slot.EXPERIENCE
        exposure.hint_tokens = estimate_text_tokens(contract.hint)
    else:
        exposure.experience_suppressed = True               # the slot was taken (by a method card: the precedence)
    return found


def apply_turn(loop: Any, contract: Any, structure: ProblemStructure, exposure: Any) -> Retrieval | None:
    """The turn's call (turn.py): the ACTIVE entries of the engine's database. Never raises (a help, not a reason
    to fail the turn); the time it took is recorded."""
    started = time.perf_counter()
    try:
        from engine.agents.reasoning.experience.store import ExperienceStore

        database = getattr(getattr(loop, "_services", None), "database", None)
        if database is None:
            return None
        store = ExperienceStore(database)
        entries = store.by_status()
        return apply(contract, structure, exposure, entries, store.version(entries))
    except Exception as exc:
        logger.debug("Subtask experience not retrieved: %s", exc)
        return None
    finally:
        exposure.experience_ms = round((time.perf_counter() - started) * 1000, 3)
