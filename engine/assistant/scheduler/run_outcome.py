"""
The outcome of an unattended turn, from the turn's own events (CRIT-6): a scheduled agent task, a
recipe, a callback, a loop's iteration, the forge bot's turn. "completed" is never the default: with the model
unavailable the scheduler used to record "completed" and prepare an empty positive notice.

  ERROR     the turn emitted an error (the model not available, a crash, a recipe's failed checks or step), its stream
            ended without the final "done" event (cut), or it gave no answer at all
  PARTIAL   it answered, but its own evidence says it is not all there: the delivery report of THIS turn says the tests
            fail, the work did not finish (its resume section) or a requested property is partial; a recipe whose
            checks could not run
  VERIFIED  it answered and its evidence passed: this turn's delivery report with passing tests (and nothing
            partial), or a recipe whose checks all passed
  DONE      it answered; nothing was there to verify (a summary of the mails, a reminder text...)

Only the events of the turn itself are read (its "attachment" delivery report, "recipe_result", "error", "done"):
never an earlier turn's report in the same chat. The scheduler carries it to the task's last status, the results
inbox (status completed / failed, the outcome in the item's payload) and the notice (✅ only for VERIFIED and DONE).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

ERROR, PARTIAL, VERIFIED, DONE = "error", "partial", "verified", "done"
OUTCOMES = (ERROR, PARTIAL, VERIFIED, DONE)
MAX_ERRORS = 6
RECIPE_OUTCOMES = {"passed": VERIFIED, "no_checks": DONE, "not_run": PARTIAL, "failed": ERROR}


@dataclass
class RunOutcome:
    report: str = ""                                      # the final answer of the turn
    errors: list[str] = field(default_factory=list)       # the error events' texts
    finished: bool = False                                # the stream's "done" event arrived
    delivery: dict[str, Any] = field(default_factory=dict)    # this turn's delivery report (tests, goal, resume)
    recipe: str = ""                                      # a recipe's outcome (recipe_result)

    def observe(self, event: dict) -> None:
        """One event of the turn's stream."""
        kind = event.get("type")
        if kind == "message_start":
            self.report = ""
        elif kind == "token":
            self.report += str(event.get("text") or "")
        elif kind == "error":
            text = str(event.get("text") or event.get("error") or "error").strip()
            if text not in self.errors:
                self.errors = [*self.errors, text][-MAX_ERRORS:]
        elif kind == "done":
            self.finished = True
        elif kind == "recipe_result":
            self.recipe = str(event.get("outcome") or "")
        elif kind == "attachment":
            card = event.get("file")
            if isinstance(card, dict) and card.get("kind") == "delivery_report":
                self.delivery = card

    @property
    def status(self) -> str:
        return self.decide()[0]

    @property
    def why(self) -> str:
        return self.decide()[1]

    def decide(self) -> tuple[str, str]:
        """(outcome, why): see the module docstring."""
        if self.recipe and RECIPE_OUTCOMES.get(self.recipe) in (ERROR, PARTIAL):
            return RECIPE_OUTCOMES[self.recipe], f"recipe {self.recipe}" + (f": {self.errors[-1]}" if self.errors
                                                                            else "")
        if self.errors:
            return ERROR, "; ".join(self.errors)
        if not (self.finished or self.recipe):          # a recipe's result is its stream's last event
            return ERROR, "the run ended before its end (no final event)"
        if not self.report.strip():
            return ERROR, "the run gave no answer"
        if self.recipe:
            return RECIPE_OUTCOMES.get(self.recipe, DONE), f"recipe {self.recipe}"
        if not self.delivery:
            return DONE, ""
        tests = str((self.delivery.get("tests") or {}).get("status") or "")
        goal = str((self.delivery.get("goal") or {}).get("outcome") or "")
        if self.delivery.get("resume"):
            return PARTIAL, "the work did not finish"
        if tests == "failed":
            return PARTIAL, "tests fail"
        if goal == "partial":
            return PARTIAL, "the requested result is partial"
        if tests == "passed" and goal != "unverified":
            return VERIFIED, "tests passed"
        return DONE, f"tests {tests}" if tests else ""

    def summary(self) -> dict[str, Any]:
        """What the results inbox keeps (the item's payload "outcome")."""
        status, why = self.decide()
        return {"status": status, "why": why[:300], "finished": self.finished,
                "tests": str((self.delivery.get("tests") or {}).get("status") or ""), "recipe": self.recipe}


def doubt(outcome: RunOutcome | None, state: dict, claimed: bool) -> str:
    """
    Why a loop's or goal's "LOOP: DONE" is not accepted yet: the same turn ended PARTIAL (its tests fail, its work did
    not finish). The next iteration is told once; said again with the same evidence, the claim stands (an objective
    like "explain why the tests fail" must be able to end). state["doubt"] keeps the reason between iterations.
    """
    why = outcome.why if claimed and outcome is not None and outcome.status == PARTIAL else ""
    told, state["doubt"] = state.get("doubt") or "", why
    return why if why != told else ""


DOUBT_NOTE = ("[Your last turn said `LOOP: DONE`, but its own evidence says: {why}. Finish what is missing; if the stop "
              "condition holds all the same, say why and end with `LOOP: DONE` again.]\n\n")


def doubt_note(state: dict) -> str:
    """The line the next iteration's note carries after a doubted claim, else ""."""
    return DOUBT_NOTE.format(why=state["doubt"]) if state.get("doubt") else ""


class RunFailed(RuntimeError):
    """An unattended turn whose outcome is ERROR: never recorded or notified as completed."""

    def __init__(self, outcome: RunOutcome, conversation_id: str = ""):
        self.outcome, self.conversation_id = outcome, conversation_id     # the chat of the run, when it had one
        super().__init__(outcome.why or "the run failed")


__all__ = ["DONE", "ERROR", "OUTCOMES", "PARTIAL", "RunFailed", "RunOutcome", "VERIFIED", "doubt", "doubt_note"]
