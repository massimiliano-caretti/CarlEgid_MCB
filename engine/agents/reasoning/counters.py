"""
RSN-M1, the exposure counters (switch reasoning.exposure_counters, OFF): can the reasoning layer fire in a real prompt,
and when a hard coding turn fails, why? Per coding turn: was it hard (activation) or bypassed (and why), was the
structure extracted, how many methods were admissible, did the hint reach the prompt (placed in the slot AND kept by
the note's token budget: slot.delivered), did it change the decision; the four failure kinds told apart:

  no_structure   the structure was asked and came back absent or invalid
  no_method      a structure, and nothing admissible in the library (a gap, or a refused misleading analogy)
  bad_choice     the hint reached the prompt, the model took it up, and the turn still failed
  hint_ignored   the hint reached the prompt, the model did not take it up, and the turn failed

"Taken up" on one turn is read from the turn's actions (uptake: the method's solver or id in a tool call or the code
written); the paired diagnostic (scripts/eval/reasoning_exposure.py) reads it exactly, from the same case and seed
with and without the hint (decision_changed). Lab task cases run at normal effort, where complex_task_of() is false:
the layer is bypassed there by design; the diagnostic runs the hard profile (deep effort) in both arms.

Live turns (the switch on) add one row to <data>/reasoning/exposure_counters.json: counts only, never a word of the
request. A live turn's outcome is not known at its end, so bad_choice / hint_ignored come from the lab runs.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from engine.agents.reasoning.exposure import BAD_CHOICE, FAILURE_KINDS, HINT_IGNORED, NO_METHOD, NO_STRUCTURE

logger = logging.getLogger(__name__)

COUNTERS_FILE = Path("reasoning") / "exposure_counters.json"
NOT_CODING, NOT_HARD, SWITCH_OFF, NOT_ASKED = "not_coding", "not_hard", "switch_off", "not_asked"
COUNTS = ("coding_turns", "active", "bypass_not_hard", "bypass_switch_off", "bypass_not_asked", "structure_valid",
          "structure_invalid", "structure_absent", "with_admissible", "admissible_total", "hint_placed",
          "hint_delivered", "hint_cut", "decision_changed", "outcome_unknown", *FAILURE_KINDS)


# --------------------------------------------------------------------------- #
# One turn
# --------------------------------------------------------------------------- #

def markers(exposure: dict) -> set[str]:
    """What shows that the hint was taken up: the method card's id and its solver, the rule found, the function
    simulated; nothing for an experience or an assistant line (its uptake is read only in the paired diagnostic)."""
    chosen = str(exposure.get("chosen") or "")
    source = str(exposure.get("hint_source") or "")
    found: set[str] = set()
    if source in ("method", "simulation") and chosen:
        from engine.agents.reasoning.methods.library import load

        card_id = chosen.split("@")[0]
        card = next((c for c in load() if c.id == card_id), None)
        found.add(card_id)
        if card is not None:
            found.add(str(card["solver"].get("function") or card["solver"].get("operation") or ""))
    if source == "rule":
        found.add(str((exposure.get("rule") or {}).get("chosen") or ""))
    return {m.lower() for m in found if len(m) >= 3}


def uptake(exposure: dict, actions: list[str]) -> bool | None:
    """None: no hint reached the prompt, or nothing to look for; else whether the actions show the hinted idea."""
    if not exposure.get("hint_sent") or exposure.get("hint_delivered") is False:
        return None
    wanted = markers(exposure)
    if not wanted:
        return None
    text = " ".join(actions).lower()
    return any(re.search(r"(?<![\w])" + re.escape(m) + r"(?![\w])", text) or (" " in m and m in text) for m in wanted)


def settle(exposure: dict, verified: bool | None, actions: list[str], changed: bool | None = None) -> dict:
    """The exposure with decision_changed and the outcome's failure kind filled (a copy). changed: the paired
    diagnostic's exact answer, when it has one."""
    found = dict(exposure)
    taken = uptake(found, actions) if changed is None else changed
    found["decision_changed"] = taken
    found["outcome_failure"] = ""
    reached = found.get("hint_sent") and found.get("hint_delivered") is not False
    if verified is False and reached and taken is not None:
        found["outcome_failure"] = BAD_CHOICE if taken else HINT_IGNORED
    start = _start_kind(found)
    found["failure_kind"] = start or found["outcome_failure"]
    return found


def _start_kind(exposure: dict) -> str:
    if exposure.get("structure_requested") and exposure.get("structure_status") != "valid":
        return NO_STRUCTURE
    if exposure.get("matched") and not exposure.get("admissible"):
        return NO_METHOD
    return ""


def row(coding: bool, hard: bool, asked: bool, exposure: dict | None, verified: bool | None,
        actions: list[str], changed: bool | None = None) -> dict:
    """One coding turn's facts: activation or the bypass reason, and the settled exposure."""
    if not coding:
        return {"bypass": NOT_CODING}
    if not hard:
        return {"bypass": NOT_HARD}
    if not asked:
        return {"bypass": SWITCH_OFF}
    if not exposure:
        return {"bypass": NOT_ASKED}                     # hard and on, but no side question ran (a short request)
    return {"bypass": "", "verified": verified, "exposure": settle(exposure, verified, actions, changed)}


# --------------------------------------------------------------------------- #
# Counting
# --------------------------------------------------------------------------- #

def add(counts: dict[str, int], item: dict) -> dict[str, int]:
    """The counts with one row added (in place; returned)."""
    for key in COUNTS:
        counts.setdefault(key, 0)
    bypass = item.get("bypass")
    if bypass == NOT_CODING:
        return counts
    counts["coding_turns"] += 1
    if bypass:
        counts[f"bypass_{bypass}"] += 1
        return counts
    counts["active"] += 1
    exposure = item.get("exposure") or {}
    counts[f"structure_{exposure.get('structure_status') or 'absent'}"] += 1
    admissible = len(exposure.get("admissible") or [])
    counts["with_admissible"] += admissible > 0
    counts["admissible_total"] += admissible
    if exposure.get("hint_sent"):
        counts["hint_placed"] += 1
        counts["hint_cut" if exposure.get("hint_delivered") is False else "hint_delivered"] += 1
    counts["decision_changed"] += exposure.get("decision_changed") is True
    kind = exposure.get("failure_kind") or ""
    if kind in FAILURE_KINDS:
        counts[kind] += 1
    elif item.get("verified") is None:
        counts["outcome_unknown"] += 1
    return counts


def tally(rows: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in rows:
        add(counts, item)
    return counts or {key: 0 for key in COUNTS}


# --------------------------------------------------------------------------- #
# Live turns
# --------------------------------------------------------------------------- #

def actions_of(events: list[dict]) -> list[str]:
    """A run's tool calls as text (name and arguments), from its task events (the lab's run records read the same)."""
    return [f"{e.get('name', '')} {json.dumps(e.get('arguments'), default=str)}" for e in events
            if e.get("kind") == "tool"]


def after_turn(runner: Any, turn: Any) -> dict | None:
    """The live hook (loop_run, after the loop): one row added to the counters file. Off: nothing at all."""
    services = turn.services
    reasoning = getattr(getattr(services, "settings", None), "reasoning", None)
    if getattr(reasoning, "exposure_counters", False) is not True:
        return None
    try:
        loop = turn.loop
        exposure = getattr(loop, "reasoning_exposure", None)
        run_id = getattr(getattr(turn, "recorder", None), "run_id", None)
        events = runner.task_store.events(run_id) if run_id and exposure is not None else []
        item = row(bool(turn.coding_task), bool(getattr(loop, "reasoning_hard", False)),
                   getattr(reasoning, "problem_structure", False) is True,
                   exposure.to_dict() if exposure is not None else None, None, actions_of(events))
        if item["bypass"] == NOT_CODING:
            return item
        path = Path(services.settings.paths.data_dir) / COUNTERS_FILE
        counts = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(add(counts, item), indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return item
    except Exception as exc:                              # a record, never a reason to fail the turn
        logger.debug("Reasoning counters not recorded: %s", exc)
        return None
