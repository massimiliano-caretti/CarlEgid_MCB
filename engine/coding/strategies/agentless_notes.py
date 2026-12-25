"""
What the safe mode (agentless.py) tells the model about its result: a validated fix, a change no failing test proves,
a PARTIAL fix (a test named in the request still fails), or no patch. "Validated" is said only of a proven one.

  applied_note(result) -> the note of an applied patch
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.strategies.agentless import Candidate, SafeModeResult

NOTE_DIFF_CHARS = 3000

APPLIED_NOTE = (
    "[Safe mode: a validated fix was applied] Fault localization + {samples} sampled patches checked in isolated "
    "copies; the selected patch {why}. It is ALREADY written in the project:\n```diff\n{diff}\n```\n"
    "Read the changed code, run the related tests to confirm, fix only what is still wrong, then report.")
UNPROVEN_NOTE = (
    "[Safe mode: an UNPROVEN change was applied] Fault localization + {samples} sampled patches checked in isolated "
    "copies; the selected patch {why}, but NO test that failed before passes on it: it may be wrong or in the wrong "
    "place. It is ALREADY written in the project:\n```diff\n{diff}\n```\n"
    "Check it against the request with a test of the reported behaviour; if the cause is elsewhere, undo it and fix "
    "that instead.")
PARTIAL_NOTE = (
    "[Safe mode: a PARTIAL fix was applied] Fault localization + {samples} sampled patches checked in isolated "
    "copies; the selected patch {why}, but the test named in the request ({named}) STILL FAILS on: {assertion}. "
    "It is ALREADY written in the project:\n```diff\n{diff}\n```\n"
    "Read the changed code, then fix what is still wrong until {named} passes (run it with run_tests), then report. "
    "Do not call the bug fixed before that.")
NO_PATCH_NOTE = (
    "[Safe mode: no validated patch] {samples} sampled patches were checked in isolated copies and none passed "
    "({why}). Nothing was changed: fix the bug yourself, starting from the localization above.")


def _why(candidate: Candidate, repro: str, named: list[str] | None = None) -> str:
    parts = []
    if repro and candidate.repro_passed:
        parts.append(f"makes the reproduction test {repro} pass")
    if named and candidate.named_failures == 0 and candidate.named_proven:
        parts.append(f"makes the named test {', '.join(named)} pass")
    if candidate.tests_ran:
        parts.append(f"keeps the related tests at {candidate.failures} failing ({candidate.passed} passing)")
    parts.append(f"was produced by {candidate.votes} of the samples")
    return ", ".join(parts)


def applied_note(result: SafeModeResult) -> str:
    """The note of an applied patch: validated, or PARTIAL when a test named in the request still fails."""
    chosen = result.chosen
    diff = chosen.diff if len(chosen.diff) <= NOTE_DIFF_CHARS else chosen.diff[:NOTE_DIFF_CHARS] + "\n... (diff truncated)"
    why = _why(chosen, result.repro, result.named)
    if chosen.partial:
        return PARTIAL_NOTE.format(samples=len(result.candidates), why=why, named=", ".join(result.named),
                                   assertion=chosen.named_failure or "see the test output", diff=diff)
    return (APPLIED_NOTE if result.proven else UNPROVEN_NOTE).format(samples=len(result.candidates), why=why, diff=diff)


__all__ = ["NO_PATCH_NOTE", "applied_note"]
