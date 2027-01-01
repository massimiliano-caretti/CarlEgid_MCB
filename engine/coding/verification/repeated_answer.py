"""
The model finishes again with the blocking findings still open and no file changed since the last note.

The end-of-turn gate compared generations only: the same code was "already verified", so a second "Done." passed it
with a test still red. The remaining fix round of the turn (shared with the review coordinator, never more rounds) is
now used at once, with a note that asks for the fix or for a plain "this still fails because ...". Once per state of
the code: a model that explains itself is not asked again.
"""

from __future__ import annotations

from typing import Any

NOTE = ("[You are finishing, but nothing changed since the last check and these problems are still open]\n{problems}\n"
        "Fix them now. If one of them cannot or must not be fixed, write in the final answer what still fails and why: "
        "do not say that the work is done or that the tests pass.")


def gate(loop: Any, session: Any) -> bool:
    """True = a note was added and the model goes on."""
    report = session.last_report
    blocking = list(report.blocking) if report is not None and report.phase == "final" else []
    if not blocking or getattr(session, "_repeated_generation", None) == session.generation:
        return False
    from engine.agents.review.levels import fix_rounds_for
    from engine.agents.strategy.fix_round_budget import fix_round_late
    if session.fix_rounds >= fix_rounds_for(session.level) or fix_round_late(loop):
        return False
    session._repeated_generation = session.generation
    session.fix_rounds += 1
    from engine.agents.runs import turn_cost
    turn_cost.mark(loop, "verification_fix")
    loop.add_note(NOTE.format(problems="\n".join(finding.for_model() for finding in blocking)))
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        trace.event("repeated_answer", f"finished again with {len(blocking)} blocking finding(s) open", problem=False)
    return True


__all__ = ["gate"]
