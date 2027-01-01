"""
OFF-Q: the ONE decision rule of every trial wrapper (scripts/trials): the lab's rule (LAB-2c,
engine/agents/lab/decision_rule.py), quality non-inferiority first, cost second. A wrapper measures; only this module
turns its measures into "adopt" or "keep_off" (tests/tooling/test_trials_rule.py fails when a wrapper writes either
verdict by itself). "not_measured" stays the wrapper's own when nothing was decided.

The forms of evidence a wrapper gives:

  counts   the paired trial's pass counts and seconds of each arm (decision_rule.Counts): the rule's steps 1-3 as a
           fixed design (one look at the planned n, the whole alpha): the ON arm's pass rate at least the OFF arm's,
           non-inferior (the one-sided 95% Newcombe upper bound of p_off - p_on below 0.05), then more verified
           results per hour. Too few runs = not_measured
  no_loss, gain
           the wrapper's own pre-registered checks, split into the rule's two questions: no_loss (every quality check
           of the trial held: decided first) and gain (the trial's cost or benefit figure reached its pre-registered
           number). None = that half was not measured -> not_measured (a loss alone is enough to keep it off)
  both     a bench whose pre-registered verdict answers the two questions together (KEEP needs its quality check and
           its gain, e.g. INF-7: agreement >= 99 % AND >= 1.5 x tokens/s): True/False, None = no verdict
  opt_in   a switch that stays the owner's choice whatever its check says: keep_off, with the check's answers cited

Before any form, the baseline gate: a comparison needs a baseline arm that really ran what the trial compares. When
the wrapper says its baseline could not do it (`baseline`: why, e.g. the OFF arm could not switch to an engine, or
the trigger the trial counts never fired in it), the verdict is not_measured ("not measured: harness/engine
unavailable"), whatever the other arm shows: a broken baseline never becomes adopt or keep_off. baseline_gap() words
the common case, an action the baseline never once completed.

Every reason starts with the rule's line and its numbers ("LAB-2c rule ..."), then the wrapper's figure.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ADOPT, KEEP_OFF, NOT_MEASURED = "adopt", "keep_off", "not_measured"
VERDICTS = (ADOPT, KEEP_OFF, NOT_MEASURED)
RULE = "LAB-2c rule"
UNAVAILABLE = "not measured: harness/engine unavailable"
_SEPARATOR = "; "


def _yes(value: bool | None) -> str:
    return "not measured" if value is None else "yes" if value else "no"


def _with(line: str, figure: str) -> str:
    return f"{line}{_SEPARATOR + figure if figure else ''}"


def figure_of(reason: str) -> str:
    """A reason without its rule line (to cite a decided reason inside another one)."""
    return reason.split(_SEPARATOR, 1)[1] if reason.startswith(RULE) and _SEPARATOR in reason else reason


def baseline_gap(what: str, passed: int, total: int) -> str:
    """Why the baseline arm cannot carry a comparison ('' = it can): `what` was tried `total` times in it and never
    completed (total 0: never even tried)."""
    if total <= 0:
        return f"{what}: never tried in the baseline arm"
    return f"{what}: 0/{total} in the baseline arm" if passed <= 0 else ""


def counts(turns: int, verified: int, seconds: float) -> Any:
    """One arm's paired counts for the counts form (decision_rule.Counts)."""
    from engine.agents.lab.decision_rule import Counts

    return Counts(int(turns), int(verified), float(seconds))


def decide(*, no_loss: bool | None = None, gain: bool | None = None, both: bool | None = None,
           opt_in: bool = False, figure: str = "", on: Any = None, off: Any = None,
           needed: int = 1, baseline: str = "") -> tuple[str, str]:
    """(verdict, reason) by the rule (module docstring), quality first; `baseline`: why the baseline arm could not
    run what the trial compares ('' = it could): then not_measured before anything else."""
    if baseline:
        return NOT_MEASURED, _with(f"{RULE} (the baseline gate): {UNAVAILABLE} ({baseline}) -> {NOT_MEASURED}", figure)
    if on is not None and off is not None:
        from engine.agents.lab import decision_rule

        verdict = decision_rule.decide(on, off, needed=needed, evidence=True, sequential=False)
        kind = ADOPT if verdict.allowed else NOT_MEASURED if verdict.step == decision_rule.SAMPLES else KEEP_OFF
        if opt_in and kind == ADOPT:
            kind = KEEP_OFF
        return kind, _with(verdict.line() + (" (opt-in: stays the owner's choice)" if opt_in else ""), figure)
    if both is not None or (no_loss is None and gain is None and not opt_in):
        kind = NOT_MEASURED if both is None else ADOPT if both else KEEP_OFF
        line = f"{RULE} (quality and cost in the bench's pre-registered check): {_yes(both)}"
    else:
        if no_loss is False or (no_loss and gain is False):
            kind = KEEP_OFF
        elif no_loss and gain:
            kind = ADOPT
        else:
            kind = NOT_MEASURED
        line = f"{RULE} (quality first, then cost): no loss {_yes(no_loss)}, gain {_yes(gain)}"
    if opt_in:
        kind = KEEP_OFF
        line += " (opt-in: it stays the owner's choice)"
    return kind, _with(f"{line} -> {kind}", figure)


def row(switch: str, trial: str, *, evidence: str = "", value: str = "true", **measures: Any) -> dict:
    """The verdict row of verdicts.py for one switch, decided by the rule."""
    import verdicts as vd

    kind, reason = decide(**measures)
    return vd.row(switch, trial, kind, reason, evidence, value)
