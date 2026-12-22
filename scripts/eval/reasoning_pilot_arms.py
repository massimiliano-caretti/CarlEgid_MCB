"""
RSN-M2's four arms at the single hint slot (engine/agents/reasoning/slot.py). Every arm runs the SAME switches
(reasoning.problem_structure, method_hints, exposure_counters): the side question, the structure and RSN-2's match
are the same, so the arms differ only in what the slot holds when the turn's reasoning step ends:

  D   the slot as RSN-2 leaves it: the most specific admissible method card, or silence
  N   silence: D's method hint withdrawn (recorded as suppressed, slot.withdraw)
  A   the next admissible card in the matcher's own order (atoms, then positive conditions, then id) after D's,
      fixed before any result; no second admissible card: A = D (recorded "collapsed": "D")
  G   a generic cue: no method, nothing of the problem, cut to the length of D's hint text (D silent: the median
      length of the library's hint texts), in the same slot with the same optional prefix

install(arm) wraps engine.agents.reasoning.turn._rank (the step that runs last at the slot, after every source has
met the precedence rule) in the pilot's child process ONLY: the engine's code and settings are not changed, the
model-facing tools are not changed, and nothing else in the process sees it. shape() records what it did on the
exposure's "ranker" field (the trace's reasoning event carries it to the run record):
{"pilot_arm", "default", "choice", "collapsed", "fallback", "target_chars"}.
"""

from __future__ import annotations

import statistics
from typing import Any

ARMS = ("D", "N", "A", "G")
SILENCE = "silence"
GENERIC_ID = "generic-cue@1"
GENERIC_TEXT = ("Before editing, restate what the request asks and what must stay as it is; read the code and the "
                "tests that cover it; make the smallest change that meets every stated requirement; then run the "
                "tests again and check the edge cases the request names; report only what the tests showed.")


def ordered(structure: Any) -> list:
    """The admissible verdicts in the matcher's own order (its first is D's card)."""
    from engine.agents.reasoning.methods import matcher

    found = matcher.match(structure)
    return sorted((v for v in found.candidates if v.admissible), key=lambda v: (-v.atoms, -v.positive, v.card.id))


def next_admissible(structure: Any, default: str) -> Any | None:
    """The verdict after D's card in the matcher's order (None: there is none, or D sent no method)."""
    if structure is None or not default:
        return None
    verdicts = ordered(structure)
    keys = [v.key for v in verdicts]
    return verdicts[keys.index(default) + 1] if default in keys and keys.index(default) + 1 < len(keys) else None


def reference_chars() -> int:
    """The median length of the library's hint texts (G's length when D sent no hint)."""
    from engine.agents.reasoning.methods import matcher
    from engine.agents.reasoning.methods.library import load

    return int(statistics.median(len(matcher.hint_text(card)) for card in load()))


def generic(length: int) -> str:
    """The generic cue, whole words, as close to `length` characters as words allow (never longer; the text repeats
    when the length asks for more)."""
    words, text = GENERIC_TEXT.split(), ""
    index = 0
    while True:
        word = words[index % len(words)]
        candidate = f"{text} {word}" if text else word
        if len(candidate) > length:
            return text
        text, index = candidate, index + 1


def _default(contract: Any, exposure: Any) -> str:
    from engine.agents.reasoning import slot

    holds = exposure.hint_sent and exposure.hint_source == slot.METHOD and getattr(contract, "hint", "")
    return str(exposure.chosen) if holds else ""


def shape(arm: str, contract: Any, exposure: Any, structure: Any) -> dict[str, Any]:
    """The arm applied to the slot (module docstring); its record, also kept in exposure.ranker."""
    from engine.agents.reasoning import slot
    from engine.agents.reasoning.methods import matcher

    if arm not in ARMS:
        raise ValueError(f"unknown arm {arm!r}")
    default = _default(contract, exposure)
    record: dict[str, Any] = {"pilot_arm": arm, "default": default or SILENCE, "choice": default or SILENCE,
                              "collapsed": "", "fallback": "", "target_chars": 0}
    if contract is None:
        record["fallback"] = "no intent contract: the slot cannot change"
    elif arm == "N":
        if default:
            slot.withdraw(contract, exposure)
        record.update(choice=SILENCE, collapsed="" if default else "D")
    elif arm == "A":
        alternative = next_admissible(structure, default)
        if alternative is not None and slot.take(contract, exposure, slot.METHOD, alternative.key,
                                                 matcher.hint_text(alternative.card)):
            record["choice"] = alternative.key
        else:
            record["collapsed"] = "D"
    elif arm == "G":
        target = len(contract.hint) - len(slot.PREFIX) if default else reference_chars()
        record["target_chars"] = target
        if slot.take(contract, exposure, slot.METHOD, GENERIC_ID, generic(target)):
            record["choice"] = GENERIC_ID
        else:
            record["fallback"] = "the slot is held by a source the pilot does not change"
    exposure.ranker = record
    return record


def install(arm: str) -> None:
    """Wraps the turn's last step at the slot in THIS process (module docstring)."""
    from engine.agents.reasoning import turn

    if arm not in ARMS:
        raise ValueError(f"unknown arm {arm!r}")
    original = turn._rank

    def _rank(loop: Any, exposure: Any, structure: Any) -> None:
        original(loop, exposure, structure)
        shape(arm, getattr(loop, "intent", None), exposure, structure)

    _rank.pilot_arm = arm                       # type: ignore[attr-defined]
    turn._rank = _rank
