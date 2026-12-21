"""
DESK-11: the streaming planner's runner. Steps arrive one by one while the model is still writing (plan_steps.py);
each one is validated, its target found again, the gate applied, then executed and its consequence measured by a
Driver (plan_desktop.py: the chat's desktop session; the tests: a fake desktop). Imported only while
desktop_agent.streaming_planner is on; never at start-up.

  overlap      one worker per plan takes the steps in order from a queue the stream fills: step N runs while the model
               writes step N+1; the first one may start before the model has finished its reply
  halts        a step that fails, is stale, finds no target or does not show the change it promised stops the plan:
               nothing after it runs; the model re-plans from the result (TurnPlan: at most plan_attempts plans and
               plan_seconds from the first, then it tells the owner). A refusal (the gate, the owner, hostile screen
               text) stops the plan with no re-plan: it is never worked around
  send-like    a step the gate classes as send / submit / purchase / booking / delete / grant / account: the witness
               state (a sent counter or folder, the step's own -> change) is read before it; an uncertain outcome
               (an error, a timeout, no visible change) is checked against the witness BEFORE anything else; still
               uncertain: the plan stops and the owner is asked. A send is never sent twice: a later plan of the
               same turn that repeats it is refused, a plan that repeats one whose outcome was uncertain too
  done         the model's `done` counts only when the independent checker (Driver.check: the program's own checker
               or the expect lines read on the screen, each a change since the plan began) agrees; otherwise the
               plan ends "unverified", never "done"
  stop         a stopped desktop session (the chat's Stop, Escape twice, the chip, the watchdog) or a cancelled turn
               ends the plan at once: nothing queued or still to be written is run
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from engine.tools.desktop.plan_steps import MAX_STEPS, BadStep, Step, parse_line

SEND_RISKS = frozenset({"send", "submit", "purchase", "booking", "delete", "grant", "account"})
CONSEQUENCE_S = 4.0                        # how long a step's -> change is waited for
WITNESS_S, WITNESS_EVERY_S = 2.0, 0.05     # an uncertain send: its witness read again for this long
SENT, UNCERTAIN = "sent", "uncertain"
# how a plan ends
DONE, UNVERIFIED, INCOMPLETE, GUIDED = "done", "unverified", "incomplete", "guided"
REPLAN, REFUSED, ASK_OWNER, STOPPED, LIMIT = "replan", "refused", "ask_owner", "stopped", "limit"
NOT_RUN = {"guided", "simulated"}
REPLANNABLE = {"failed", "stale", "not_in_mode", "nothing"}
REFUSALS = {"not_permitted", "not_confirmed", "injection_refused", "out_of_scope", "needs_confirmation", "private"}


class StepError(Exception):
    """A step that cannot run as written (no such target, several, no session...): kind is REPLAN / REFUSED / STOPPED."""

    def __init__(self, reason: str, kind: str = REPLAN):
        super().__init__(reason)
        self.reason, self.kind = reason, kind


@dataclass
class Prepared:
    """A step resolved on the screen as it is now, before the gate and the input."""

    step: Step
    risk: str = ""                         # the gate's risk code of the real action (send, submit, delete...)
    verdict: str = ""
    key: str = ""                          # what a repeated send would share (kind, program, window, target)
    app: str = ""
    payload: Any = None                    # the driver's own (its plan, its phases)


@dataclass
class Ran:
    status: str                            # a session StepRecord status, or "error" (raised after the intent)
    ok: bool = False
    inputs: int | None = None              # input programs / element actions sent (None: unknown)
    verified: bool = False                 # the executor saw a change in the window
    detail: str = ""


@dataclass
class StepResult:
    step: Step
    status: str                            # done | failed | sent | uncertain | guided | simulated | noted | not_run...
    detail: str = ""
    ms: float = 0.0
    consequence_ms: float | None = None
    send_like: bool = False


@dataclass
class PlanRun:
    """One plan (one ```desk block) of the turn."""

    attempt: int
    results: list[StepResult] = field(default_factory=list)
    halt: str = ""                         # REPLAN | REFUSED | ASK_OWNER | STOPPED | LIMIT ("" = ran to its end)
    reason: str = ""
    claimed_done: bool = False
    expects: list[Step] = field(default_factory=list)
    end: str = ""                          # DONE | UNVERIFIED | INCOMPLETE | GUIDED | the halt
    evidence: str = ""
    executed: int = 0
    first_input_at: float | None = None    # when the first acting step reached the session (monotonic)
    stream_end_at: float | None = None
    began: float = field(default_factory=time.monotonic)
    reported: bool = False
    apps: list[str] = field(default_factory=list)   # the programs its steps targeted (their notes: app_context.py)


@dataclass
class TurnPlan:
    """The plans of one turn: the re-plan bounds and the sends already made (never twice)."""

    max_attempts: int = 3
    seconds: float = 180.0
    clock: Callable[[], float] = time.monotonic
    started: float | None = None
    runs: list[PlanRun] = field(default_factory=list)
    sends: dict[str, str] = field(default_factory=dict)       # send key -> SENT | UNCERTAIN
    send_plan: dict[str, int] = field(default_factory=dict)   # send key -> the plan that sent it
    notes: int = 0

    def over(self) -> str:
        """Why no new plan may run ("" = it may)."""
        if self.runs and any(run.halt in (ASK_OWNER, STOPPED, REFUSED) for run in self.runs):
            return "an earlier plan of this turn stopped for the owner"
        if len(self.runs) >= self.max_attempts:
            return f"{self.max_attempts} plans in this turn already (desktop_agent.plan_attempts)"
        if self.started is not None and self.clock() - self.started > self.seconds:
            return f"more than {self.seconds:g} s since the first plan (desktop_agent.plan_seconds)"
        return ""

    def new_run(self) -> PlanRun:
        if self.started is None:
            self.started = self.clock()
        run = PlanRun(attempt=len(self.runs) + 1)
        self.runs.append(run)
        return run

    def unreported(self) -> PlanRun | None:
        return next((run for run in self.runs if not run.reported), None)


class Runner:
    """One plan's worker: steps in, executed in order, overlapped with the stream that writes them."""

    def __init__(self, driver, turn: TurnPlan, run: PlanRun, *, overlap: bool = True):
        self.driver, self.turn, self.run = driver, turn, run
        self.overlap = overlap
        self.queue: asyncio.Queue = asyncio.Queue()
        self.held: list = []               # overlap off (the bench's sequential arm): released at the stream's end
        self.task: asyncio.Task | None = None
        self.count = 0

    # ---- from the stream
    def start(self) -> None:
        if self.task is None:
            self.task = asyncio.ensure_future(self._work())

    def line(self, text: str) -> None:
        if self.count >= MAX_STEPS:
            return
        index, self.count = self.count, self.count + 1
        try:
            item: Any = parse_line(text, index)
        except BadStep as exc:
            item = exc
        if self.overlap:
            self.queue.put_nowait(item)
        else:
            self.held.append(item)

    def end_stream(self) -> None:
        self.run.stream_end_at = time.monotonic()
        for item in self.held:
            self.queue.put_nowait(item)
        self.held = []
        self.queue.put_nowait(None)

    async def finish(self) -> PlanRun:
        """The stream ended: every step written is run (or not run after a halt), then the final check."""
        if self.task is not None:
            await asyncio.wait({self.task})        # an aborted worker ends here too (its cancel is not the turn's)
        return self.run

    def abort(self, reason: str) -> None:
        """The turn was stopped or failed: nothing more runs."""
        if not self.run.halt:
            self.run.halt, self.run.reason = STOPPED, reason
            self.run.end = STOPPED
        if self.task is not None and not self.task.done():
            self.task.cancel()

    # ---- the worker
    async def _work(self) -> None:
        run = self.run
        try:
            await self.driver.start()
        except StepError as exc:
            self._halt(exc.kind, exc.reason)
        while True:
            item = await self.queue.get()
            if item is None:
                break
            if run.halt or self.driver.stopped():
                if not run.halt:
                    self._halt(STOPPED, "the desktop was stopped")
                self._skip(item)
                continue
            if isinstance(item, BadStep):
                self._halt(REPLAN, f"a line is not a step ({item})")
                continue
            if run.claimed_done:
                run.results.append(StepResult(item, "not_run", "written after done"))
                continue
            try:
                await self._one(item)
            except StepError as exc:
                if not run.results or run.results[-1].step is not item:
                    run.results.append(StepResult(item, "not_run", exc.reason))
                self._halt(exc.kind, exc.reason)
            except Exception as exc:                       # a reader or a program that broke: the plan stops here
                reason = f"{item.words()}: {type(exc).__name__}: {str(exc)[:160]}"
                if not run.results or run.results[-1].step is not item:
                    run.results.append(StepResult(item, "not_run", reason))
                self._halt(REPLAN, reason)
        await self._conclude()

    def _skip(self, item) -> None:
        if isinstance(item, Step):
            self.run.results.append(StepResult(item, "not_run", f"not run: {self.run.halt}"))

    def _halt(self, kind: str, reason: str) -> None:
        run = self.run
        if not run.halt:
            run.halt, run.reason, run.end = kind, reason, kind
            self.driver.journal("plan_halt", halt=kind, reason=reason[:200], attempt=run.attempt)

    async def _one(self, step: Step) -> None:
        run = self.run
        if step.verb == "expect":
            run.expects.append(step)
            run.results.append(StepResult(step, "noted"))
            return
        if step.verb == "done":
            run.claimed_done = True
            run.results.append(StepResult(step, "noted"))
            return
        if step.verb == "wait":
            began = time.monotonic()
            seen = await self.driver.seen(step.label, step.seconds)
            ms = round((time.monotonic() - began) * 1000, 1)
            if seen is None:
                run.results.append(StepResult(step, "failed", f"\"{step.label}\" not shown within {step.seconds:g} s",
                                              ms))
                raise StepError(f"{step.words()}: not shown within {step.seconds:g} s")
            run.results.append(StepResult(step, "done", "shown", ms))
            return
        await self._act(step)

    async def _act(self, step: Step) -> None:
        run, turn = self.run, self.turn
        began = time.monotonic()
        prepared = await self.driver.prepare(step)
        if getattr(prepared, "app", "") and prepared.app not in run.apps:
            run.apps.append(prepared.app)
        send_like = prepared.risk in SEND_RISKS
        if send_like and prepared.key in turn.sends:
            earlier = turn.sends[prepared.key]
            if earlier == UNCERTAIN or turn.send_plan.get(prepared.key) != run.attempt:
                raise StepError(f"{step.words()}: this send was already made in this task"
                                + (" and its outcome is uncertain" if earlier == UNCERTAIN else "")
                                + ": it is never sent twice", REFUSED)
        before = await self.driver.witness(prepared) if send_like else None
        if run.first_input_at is None:
            run.first_input_at = time.monotonic()
        try:
            ran = await self.driver.run(prepared)
        except StepError as exc:                       # stopped during a send's input: it may have gone
            if send_like and exc.kind == STOPPED:
                self._uncertain(prepared.key, step, f"stopped during its input: {exc.reason}", began)
            raise
        ms = round((time.monotonic() - began) * 1000, 1)
        if ran.status in NOT_RUN:
            run.results.append(StepResult(step, ran.status, ran.detail, ms, send_like=send_like))
            return
        if ran.status in REFUSALS:
            run.results.append(StepResult(step, ran.status, ran.detail, ms, send_like=send_like))
            raise StepError(f"{step.words()}: {ran.detail or ran.status}", REFUSED)
        if ran.status not in ("done", "failed", "error"):
            run.results.append(StepResult(step, ran.status, ran.detail, ms, send_like=send_like))
            raise StepError(f"{step.words()}: {ran.detail or ran.status}",
                            REPLAN if ran.status in REPLANNABLE else REFUSED)
        run.executed += 1
        seen_ms = None
        if step.consequence and ran.ok:
            seen_ms = await self.driver.seen(step.consequence, CONSEQUENCE_S)
        if send_like:
            try:
                await self._send_outcome(step, prepared, ran, before, ms, seen_ms)
            except StepError:
                raise
            except Exception as exc:                   # the check itself broke: the send stays uncertain
                self._uncertain(prepared.key, step, f"its check failed: {type(exc).__name__}", began)
                raise StepError(f"{step.words()}: the outcome is uncertain (its check failed). It is NOT sent "
                                "again: the owner checks", ASK_OWNER) from None
            return
        if not ran.ok or (step.consequence and seen_ms is None):
            why = ran.detail if not ran.ok else f"\"{step.consequence}\" did not appear"
            run.results.append(StepResult(step, "failed", why, ms, seen_ms))
            raise StepError(f"{step.words()}: {why}")
        run.results.append(StepResult(step, "done", ran.detail, ms, seen_ms))

    async def _send_outcome(self, step: Step, prepared: Prepared, ran: Ran, before, ms: float, seen_ms) -> None:
        """A send-like step: certain (sent / nothing went out) or checked against the witness BEFORE anything else."""
        run, turn = self.run, self.turn
        if ran.ok and (seen_ms is not None if step.consequence else ran.verified):
            self._sent(prepared.key, step, f"{ran.detail}; seen" if ran.detail else "seen", ms, seen_ms)
            return
        if not ran.ok and ran.inputs == 0:                  # refused before any input: nothing went out
            run.results.append(StepResult(step, "failed", f"nothing was sent: {ran.detail}", ms, send_like=True))
            raise StepError(f"{step.words()}: nothing was sent ({ran.detail})")
        # uncertain: an error, a timeout, or no visible change. The independent check comes before anything else;
        # a program applies an action a moment later (GTK's AT-SPI click, live 2026-12-21): read until WITNESS_S
        checked = time.monotonic()
        while True:
            after = await self.driver.witness(prepared)
            late = await self.driver.seen(step.consequence, 0.0) if step.consequence else None
            if (before is not None and after is not None and after != before) or late is not None \
                    or time.monotonic() - checked >= WITNESS_S or self.driver.stopped():
                break
            await asyncio.sleep(WITNESS_EVERY_S)
        self.driver.journal("send_check", step=step.index, before=str(before)[:80], after=str(after)[:80],
                            seen=late is not None, ms=round((time.monotonic() - checked) * 1000, 1))
        if (before is not None and after is not None and after != before) or late is not None:
            how = "the change shown" if late is not None else f"the witness went from {before} to {after}"
            self._sent(prepared.key, step, f"uncertain, then checked: {how}", ms, seen_ms if seen_ms is not None else late)
            return
        turn.sends[prepared.key], turn.send_plan[prepared.key] = UNCERTAIN, run.attempt
        why = ran.detail or "no visible change"
        witness = "no witness of this program says whether it went" if before is None or after is None else \
            f"the witness did not change ({after})"
        run.results.append(StepResult(step, UNCERTAIN, f"{why}; {witness}", ms, send_like=True))
        raise StepError(f"{step.words()}: the outcome is uncertain ({why}; {witness}). It is NOT sent again: the "
                        "owner checks", ASK_OWNER)

    def _uncertain(self, key: str, step: Step, detail: str, began: float) -> None:
        self.turn.sends[key], self.turn.send_plan[key] = UNCERTAIN, self.run.attempt
        self.run.results.append(StepResult(step, UNCERTAIN, detail, round((time.monotonic() - began) * 1000, 1),
                                           send_like=True))

    def _sent(self, key: str, step: Step, detail: str, ms: float, seen_ms) -> None:
        self.turn.sends[key], self.turn.send_plan[key] = SENT, self.run.attempt
        self.run.results.append(StepResult(step, SENT, detail, ms, seen_ms, send_like=True))

    async def _conclude(self) -> None:
        run = self.run
        if run.halt:
            run.end = run.halt
        elif run.executed == 0 and any(result.status in NOT_RUN for result in run.results):
            run.end = GUIDED
        elif not run.claimed_done:
            run.end, run.reason = INCOMPLETE, "the plan ended without done"
        else:
            agrees, evidence = await self.driver.check(run)
            run.end = DONE if agrees is True else UNVERIFIED
            run.evidence = evidence
        self.driver.journal("plan_end", attempt=run.attempt, end=run.end, executed=run.executed,
                            steps=len(run.results), reason=(run.reason or run.evidence)[:200],
                            overlap_ms=overlap_ms(run))


def overlap_ms(run: PlanRun) -> float | None:
    """How long before the end of the stream the first input began (> 0: execution overlapped the writing)."""
    if run.first_input_at is None or run.stream_end_at is None:
        return None
    return round((run.stream_end_at - run.first_input_at) * 1000, 1)


# --------------------------------------------------------------------------- #
# What the model is told after a plan
# --------------------------------------------------------------------------- #

MARK = {"done": "ok", SENT: "sent", "noted": "noted", "failed": "FAILED", UNCERTAIN: "UNCERTAIN",
        "not_run": "not run", "guided": "guide: not sent", "simulated": "simulation: not sent"}
ENDINGS = {
    DONE: "VERIFIED: {evidence}. Tell the owner briefly what was done.",
    UNVERIFIED: "NOT VERIFIED: {evidence}. Do not say it is done: tell the owner what was done and that the final "
                "state could not be confirmed.",
    INCOMPLETE: "The plan ended without `done`. Continue with a new ```desk block if the task is not finished.",
    GUIDED: "Nothing was sent (the owner's mode): guide the owner through these steps.",
    REPLAN: "STOPPED at a step: {reason}. Steps after it were not run. Re-plan from the current state with a new "
            "```desk block (plan {next} of {limit}), or tell the owner.",
    REFUSED: "REFUSED: {reason}. It is never worked around: tell the owner.",
    ASK_OWNER: "A SEND-LIKE STEP HAS AN UNCERTAIN OUTCOME: {reason}. Never send it again: ask the owner to check, "
               "and stop.",
    STOPPED: "STOPPED by the owner ({reason}): nothing more was sent. Tell the owner.",
    LIMIT: "NOT RUN: {reason}. Tell the owner what is left to do.",
}


def report(turn: TurnPlan, run: PlanRun) -> str:
    """The plan's outcome for the model's next step (a note, never a chat message)."""
    lines = [f"[Desktop plan {run.attempt}: result, checked by CarlEgid]"]
    for result in run.results:
        timing = f", {result.ms:g} ms" if result.ms else ""
        lines.append(f"{result.step.index + 1}. {result.step.words()}: {MARK.get(result.status, result.status)}"
                     + (f" ({result.detail[:160]})" if result.detail else "") + timing)
    ending = run.end or run.halt or INCOMPLETE
    if ending == REPLAN and turn.over():
        ending, run.reason = LIMIT, f"{run.reason}; no more re-planning: {turn.over()}"
    lines.append(ENDINGS.get(ending, "{reason}").format(evidence=run.evidence or "no evidence", reason=run.reason,
                                                       next=len(turn.runs) + 1, limit=turn.max_attempts))
    return "\n".join(lines)


__all__ = ["ASK_OWNER", "DONE", "GUIDED", "INCOMPLETE", "LIMIT", "PlanRun", "Prepared", "REFUSED", "REPLAN", "Ran",
           "Runner", "SEND_RISKS", "STOPPED", "StepError", "StepResult", "TurnPlan", "UNVERIFIED", "overlap_ms",
           "report"]
