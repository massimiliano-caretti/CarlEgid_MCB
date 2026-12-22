"""
One desktop session per desktop, one writer, phases kept apart (DESK-02). Behind desktop_agent.enabled (off by
default): nothing here is imported at start-up; the routes of the chat's Desktop chip import it on use.

  DesktopSession    owned by the LOCAL OWNER of one chat (the apps, the action kinds and the duration he chose; an
                    expiry; cancel; never resumed by itself). No automation, delegated agent, MCP client or remote user
                    opens one or acts through one: every step names its requester, checked against the owner's
  DesktopClaim      the exclusive claim of a desktop (session_claim.py): an in-process lease AND a lock file, so a
                    second request waits claim_wait_s or is refused, and two writers never interleave their input
  run_step()        observe -> plan -> permit (gate.py, never the model) -> execute -> verify, each a separate typed
                    stage; the session must still be alive before each one (expiry and cancel end the input within
                    one step); an acting step is journalled with its idempotency key BEFORE its input is sent
                    (session_journal.py), so a restart marks it "cancelled, not run" and never replays it
                    The screen's text reaches the plan only as fenced, quoted data (untrusted.py, DESK-UNTRUST): a
                    step whose target only hostile screen text named is refused and the injection notice journalled.
                    A step the gate confirms gets the trusted card (confirm.py, DESK-CONFIRM) when the phases give a
                    way to ask the owner: the input is frozen while it waits, the target is identified again before
                    the approval counts, any change refuses it. The execution runs as a task of the desktop's stop
                    switch (stop.py, DESK-03): a stop cancels it, then releases what the executor holds
  modes             DESK-04 (modes.py): the scope's mode (guide by default) is part of every gate decision; guide
                    only points, simulation decides and executes nothing, background acts only through the app's
                    accessibility (arguments["via"] == "element"), direct needs its opt-in and takeover detection;
                    a refused step never falls back to another mode
  stale targets     DESK-07: a step bound to its target's identity is identified again right before its input; any
                    change (another control there, a relabel, a replaced window) ends it "stale": re-plan, never act
  chat switches     the chat's Desktop chip (kept across restarts: chat_store.py): ON lets that chat open a session
                    (still through the gate) and re-arms a stopped desktop (the owner's explicit resume: never
                    automatic), OFF stops its running session at once (the priority stop: inputs released), no new one
  turn_ended()      the end of the chat's turn releases the claim (another chat may take the desktop): the session
                    ends "released"; the chat's next desktop call resumes it (same id, journal, step numbering, mode,
                    per-app grants, expiry) unless the chip, the mode or a stop changed meanwhile, or its time is over
  per-app grants    app_grants.py (desktop_agent.ask_per_app): the first acting step on a program asks the owner
  stop_chat()       the interface's Stop button for a chat: the priority stop of its session, before the turn stops
  DESK-13           limits.py before every step (the chat's time / cost limits), app_context.step_hook after it; a
                    temporary chat's journal and claim live in its own TEMPORARY_CHAT folder (removed with it)
"""

from __future__ import annotations

import asyncio
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.tools.desktop import app_grants, chat_store, limits, roles
from engine.tools.desktop import confirm as desktop_confirm
from engine.tools.desktop import gate as desktop_gate
from engine.tools.desktop import modes as desktop_modes
from engine.tools.desktop import stop as desktop_stop
from engine.tools.desktop import untrusted
from engine.tools.desktop.session_journal import Journal, idempotency_key, recover
from engine.tools.desktop.session_claim import DesktopBusy, DesktopClaim, SessionRefused, desktop_identity
from engine.tools.desktop.session_claim import _LEASES  # noqa: F401  (the claims of this process: tests reset it)

LOCAL_OWNER = "local_owner"
ORIGINS = (LOCAL_OWNER, "automation", "delegated", "mcp", "remote", "channel", "scheduled")
ACTIVE, ENDED, CANCELLED, EXPIRED = "active", "ended", "cancelled", "expired"


class SessionEnded(Exception):
    """The session ended (cancelled, expired, stopped from the chat) before this stage."""


class Stage(str, Enum):
    OBSERVE = "observe"
    PLAN = "plan"
    PERMIT = "permit"
    EXECUTE = "execute"
    VERIFY = "verify"


# --------------------------------------------------------------------------- #
# Who asks, for what
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Requester:
    origin: str                           # LOCAL_OWNER only may open or use a session
    chat_id: str
    token: str = ""                       # the session's own token, given to its opener only


@dataclass(frozen=True)
class SessionScope:
    apps: frozenset[str]                  # the programs it may act in (lower-case names)
    kinds: frozenset[str]                 # the action kinds it may send (gate.KINDS)
    minutes: float                        # its duration, chosen by the owner (capped by desktop_agent.session_minutes)
    goal: str = ""                        # the owner's own words: the only instructions (screen text never is)
    mode: str = desktop_modes.GUIDE       # DESK-04: guide | simulation | background | direct (never changed by itself)


@dataclass(frozen=True)
class Observation:
    version: int
    data: Any = None
    texts: tuple = ()                     # untrusted.ScreenText read from the screen: data for the plan, never orders


@dataclass(frozen=True)
class PlannedStep:
    action: desktop_gate.DesktopAction
    arguments: dict = field(default_factory=dict)   # what the executor needs (never journalled as text)
    summary: str = ""
    identity: desktop_confirm.Identity | None = None  # what the target is, for a confirmation to bind


@dataclass(frozen=True)
class Execution:
    ok: bool
    detail: str = ""


@dataclass(frozen=True)
class Verification:
    ok: bool
    evidence: str = ""


@dataclass
class StepPhases:
    """The five stages of one step, each a separate callable (the planner may be a model, the permit never is)."""

    observe: Callable[[], Awaitable[Observation]]
    plan: Callable[[Observation], Awaitable[PlannedStep | None]]
    execute: Callable[[PlannedStep], Awaitable[Execution]]
    verify: Callable[[PlannedStep, Execution], Awaitable[Verification]]
    policy: str = "ask"                   # the tool's own policy: the gate never goes below it
    # DESK-CONFIRM: show the card to the owner and return (approver, nonce) or None (refused / no answer)
    confirm: Callable[[desktop_confirm.Card], Awaitable[tuple | None]] | None = None
    identify: Callable[[PlannedStep], Awaitable[desktop_confirm.Identity | None]] | None = None   # the target NOW
    release: Callable[[], tuple] | None = None      # how the executor releases what it may hold (DESK-03)
    role_models: bool = True                        # DESK-12: False for an instant command (DESK-09: never a model)


@dataclass
class StepRecord:
    index: int
    key: str = ""
    stages: list[str] = field(default_factory=list)
    decision: desktop_gate.GateDecision | None = None
    execution: Execution | None = None
    verification: Verification | None = None
    status: str = "planned"               # done | failed | not_permitted | needs_confirmation | not_confirmed |
                                          # injection_refused | nothing | out_of_scope | stopped | not_in_mode |
                                          # simulated | guided | stale
    refusal: str = ""
    card_id: str = ""
    notices: tuple = ()
    app: str = ""                         # the program of its target ("" unknown), its kind and keys (DESK-13)
    kind: str = ""
    keys: str = ""
    planned: PlannedStep | None = None    # DESK-05: what the overlay draws (where to click, the next action)


# --------------------------------------------------------------------------- #
# The session
# --------------------------------------------------------------------------- #

class DesktopSession:
    def __init__(self, requester: Requester, scope: SessionScope, desktop: str, claim: DesktopClaim,
                 journal: Journal, clock: Callable[[], float] = time.monotonic):
        self.id = claim.session_id
        self.token = uuid.uuid4().hex
        self.owner = Requester(requester.origin, requester.chat_id, self.token)
        self.scope, self.desktop, self.claim, self.journal, self.clock = scope, desktop, claim, journal, clock
        self.started = clock()
        self.expires = self.started + scope.minutes * 60
        self.state = ACTIVE
        self.end_reason = ""
        self.steps = 0
        self.release_hooks: list[Callable[[], None]] = []   # executors register how to release held inputs
        self.carlegid = desktop_gate.CarlEgidIdentity.here()
        self.switch = desktop_stop.switch_for(desktop)
        self.switch.on_trip.append(self._stopped)
        self.injection_notices: list[dict] = []
        self.confirm_seconds = desktop_confirm.CARD_SECONDS
        self.watchdog: desktop_stop.Watchdog | None = None
        self.escape_watcher = None
        self.app_grants: app_grants.AppGrants | None = None   # per-app grants of the chat's session (None: not asked)
        self.before_step: Callable[[], str] | None = None     # DESK-13: why no step may run now ("" = it may)
        self.after_step: Callable[["DesktopSession", StepRecord], None] | None = None   # never raises
        self.advisors = roles.RULES_ONLY                    # DESK-12: the roles' extra models (none: the rules)

    # ---- life
    def alive(self) -> bool:
        if self.state == ACTIVE and self.clock() >= self.expires:
            self.end(EXPIRED, "the session's time is over")
        return self.state == ACTIVE

    def check_alive(self) -> None:
        if not self.alive():
            raise SessionEnded(f"the desktop session {self.state}: {self.end_reason}")

    def end(self, state: str = ENDED, reason: str = "", sync: bool = True) -> None:
        """Ends the session: held inputs released first, then the claim; never resumed by itself."""
        if self.state != ACTIVE:
            return
        self.state, self.end_reason = state, reason
        if self._stopped in self.switch.on_trip:
            self.switch.on_trip.remove(self._stopped)
        for helper in (self.watchdog, self.escape_watcher):
            if helper is not None:
                try:
                    helper.stop()
                except Exception:                         # a helper that cannot stop never keeps the session open
                    pass
        for release in list(self.release_hooks):
            try:
                release()
            except Exception:                             # one failing release never keeps the others from running
                pass
        self.journal.write("session_end", sync, reason=f"{state}: {reason}"[:200])
        self.claim.release()
        _forget(self)

    def cancel(self, reason: str = "cancelled by the owner") -> None:
        self.end(CANCELLED, reason)

    def release_claim(self, reason: str) -> None:
        """The turn that used it ended: held inputs and the claim released; resumable by its chat's next call."""
        if self.alive():
            _RESUME[self.owner.chat_id] = self
            self.end(ENDED, reason, sync=False)           # lost in a crash: recover() ends it, nothing else changes

    def stop(self, source: str, reason: str = "") -> desktop_stop.StopRecord:
        """The priority stop (DESK-03): never waits for the model; the desktop stays stopped until the owner resumes."""
        self._stop_reason = reason or f"stopped ({source})"
        return self.switch.trip(source)

    def _stopped(self, record: desktop_stop.StopRecord) -> None:
        reason = getattr(self, "_stop_reason", "") or f"stopped ({record.source})"
        if self.state == ACTIVE:
            self.journal.write("stop", reason=f"{record.source}: ack {record.ack_ms()} ms, released "
                                              f"{record.real_stop_ms()} ms, keys {record.keys_released}")
        self.end(CANCELLED, reason)

    def describe(self) -> dict:
        return {"id": self.id, "state": self.state, "desktop": self.desktop, "apps": sorted(self.scope.apps),
                "kinds": sorted(self.scope.kinds), "seconds_left": max(0, round(self.expires - self.clock())),
                "steps": self.steps, "mode": self.scope.mode,
                "mode_label": desktop_modes.LABELS.get(self.scope.mode, self.scope.mode)}

    # ---- one step
    def _check_requester(self, requester: Requester) -> None:
        if requester.origin != LOCAL_OWNER or requester != self.owner:
            raise SessionRefused("this desktop session belongs to the local owner of its chat: no automation, "
                                 "delegated agent, MCP client or remote user acts through it")

    def _in_scope(self, action: desktop_gate.DesktopAction) -> str:
        if action.kind not in self.scope.kinds and desktop_modes.sends_input(action.kind):
            return f"the action {action.kind} is outside the session's scope"
        app = (action.target.app if action.target else "").lower()
        if app and desktop_modes.ANY_APP not in self.scope.apps and app not in self.scope.apps:
            return f"the program {app} is outside the session's scope"
        return ""

    async def run_step(self, requester: Requester, phases: StepPhases) -> StepRecord:
        self._check_requester(requester)
        why = self.before_step() if self.before_step is not None else ""
        if why:                                           # DESK-13: the chat's limit (limits.py): ends, never resumed
            self.journal.write("limit", reason=why[:200])
            self.end(CANCELLED, why)
            raise SessionEnded(f"the desktop session stopped: {why}")
        record = await self._run_step(phases)
        if self.after_step is not None:
            self.after_step(self, record)
        return record

    async def _run_step(self, phases: StepPhases) -> StepRecord:
        record = StepRecord(index=self.steps)
        self.steps += 1
        self.check_alive()
        await _voice_hold(self)                           # DESK-10: the owner talking holds it, a new goal drops it
        record.stages.append(Stage.OBSERVE.value)
        observation = await phases.observe()
        self.check_alive()
        record.stages.append(Stage.PLAN.value)
        texts = tuple(observation.texts or ()) if observation is not None else ()
        planner = untrusted.planner_input(self.scope.goal, list(texts))
        for notice in planner.notices:
            self.injection_notices.append(notice.as_dict())
            self.journal.write("injection_notice", source=notice.source[:120], phrases=len(notice.phrases))
        planned = await self._stoppable(phases.plan(observation))   # a model wait ends at the stop
        if planned is None:
            record.status = "nothing"
            return record
        record.notices, record.planned = planner.notices, planned
        target = planned.action.target
        record.app, record.kind, record.keys = (target.app if target else ""), planned.action.kind, planned.action.keys
        outside = self._in_scope(planned.action)
        if outside:
            record.status = "out_of_scope"
            record.decision = desktop_gate.GateDecision(desktop_gate.REFUSE, "scope", (outside,), False, False)
            return record
        self.check_alive()
        record.stages.append(Stage.PERMIT.value)
        mode = self.scope.mode
        via = str(planned.arguments.get("via") or desktop_modes.VIA_INPUT)
        record.decision = desktop_gate.decide(planned.action, phases.policy, self.carlegid, mode=mode, via=via,
                                              scope_apps=self.scope.apps)
        if (risk := self.advisors.risk) is not None and phases.role_models:   # DESK-12: decide's model, stricter
            record.decision = await self._stoppable(risk(planned.action, record.decision, self.scope.goal))
        hostile = untrusted.mandate_refusal(planned.action, self.scope.goal, planner, record.decision.verdict)
        if hostile:
            record.status, record.refusal = "injection_refused", hostile
            self.journal.write("injection_refused", kind=planned.action.kind,
                               target=(planned.action.target.name if planned.action.target else "")[:80])
            return record
        if record.decision.verdict == desktop_gate.REFUSE:
            record.status = "not_in_mode" if record.decision.risk == "mode" else "not_permitted"
            record.refusal = record.decision.reasons[0] if record.decision.risk == "mode" else ""
            return record
        if mode == desktop_modes.SIMULATION or (mode == desktop_modes.GUIDE
                                                 and not desktop_modes.sends_input(planned.action.kind)):
            # shown, never done: the plan, its target and the gate's verdict; zero input (DESK-04)
            record.status = "simulated" if mode == desktop_modes.SIMULATION else "guided"
            self.journal.write(record.status, kind=planned.action.kind, verdict=record.decision.verdict)
            return record
        program = app_grants.needed(self.app_grants, planned.action, mode)   # a program not yet allowed (or None)
        if program and program in self.app_grants.denied:
            record.status, record.refusal = "not_confirmed", app_grants.DENIED.format(app=program)
            return record
        if record.decision.verdict == desktop_gate.CONFIRM or program is not None:
            if phases.confirm is None or phases.identify is None:
                record.status = "needs_confirmation"      # no way to ask the owner here: never run from here
                return record
            refusal = await self._confirmed(planned, record, phases, program)
            if program is not None:                       # the owner's answer about the program, for this session
                self.app_grants.answered(program, not refusal, record.decision.verdict)
                self.journal.write("app_answer", app=program[:80], allowed=not refusal)
            if refusal:
                record.status, record.refusal = "not_confirmed", refusal
                return record
        self.check_alive()
        await _voice_hold(self, planned)                  # again right before the input: its target checked after
        stale = await self._stale(planned, phases)
        if stale:
            record.status, record.refusal = "stale", stale
            self.journal.write("stale", kind=planned.action.kind, reason=stale[:120])
            return record
        record.key = idempotency_key(self.id, record.index, planned.action.kind, planned.arguments)
        self.journal.intent(record.key, record.index, planned.action.kind, planned.summary, planned.arguments)
        record.stages.append(Stage.EXECUTE.value)
        if phases.release is not None:
            self.switch.release_with(phases.release)
        try:
            self.switch.check()
            task = asyncio.ensure_future(phases.execute(planned))
            self.switch.track(task)
            record.execution = await task
        except (asyncio.CancelledError, desktop_stop.Stopped) as exc:
            if self.switch.tripped is None:
                self.journal.outcome(record.key, "failed", f"{type(exc).__name__}: {exc}")
                raise
            self.journal.outcome(record.key, "failed", f"stopped ({self.switch.tripped.source})")
            record.status = "stopped"
            raise SessionEnded(self._stop_words()) from None
        except BaseException as exc:                      # cancelled or crashed: written down, never re-run
            self.journal.outcome(record.key, "failed", f"{type(exc).__name__}: {exc}")
            raise
        self.journal.outcome(record.key, "done" if record.execution.ok else "failed", record.execution.detail)
        if not self.alive():                              # stopped during the input: no verification, it ended
            record.status = "done" if record.execution.ok else "failed"
            return record
        record.stages.append(Stage.VERIFY.value)
        record.verification = await phases.verify(planned, record.execution)
        record.status = "done" if record.execution.ok and record.verification.ok else "failed"
        return record

    async def _stale(self, planned: PlannedStep, phases: StepPhases) -> str:
        """DESK-07: "" when the planned target is still what the plan saw, else why (the step is re-planned)."""
        if planned.identity is None or phases.identify is None or not desktop_modes.sends_input(planned.action.kind):
            return ""
        now = await phases.identify(planned)
        if now is None:
            return "the target is gone since the plan: re-plan"
        changes = replace(planned.identity, observation=None).changes(replace(now, observation=None))
        return f"the target changed since the plan ({'; '.join(changes)}): re-plan, nothing was sent" if changes else ""

    async def _stoppable(self, awaitable):
        """A stage the priority stop cancels (a model wait, a pending confirmation): the stop ends the session."""
        self.switch.check()
        task = self.switch.track(asyncio.ensure_future(awaitable))
        try:
            return await task
        except asyncio.CancelledError:
            if self.switch.tripped is None:
                raise
            raise SessionEnded(self._stop_words()) from None

    def _stop_words(self) -> str:
        reason = self.end_reason or getattr(self, "_stop_reason", "") or f"stopped ({self.switch.tripped.source})"
        return f"the desktop session stopped: {reason}"

    async def _confirmed(self, planned: PlannedStep, record: StepRecord, phases: StepPhases,
                         program: str | None = None) -> str:
        """The trusted local confirmation of one step (and of its program, app_grants.py): "" = approved by the local
        owner, the target unchanged."""
        action, decision = planned.action, record.decision
        identity = planned.identity or desktop_confirm.Identity(
            pid=action.target.pid if action.target else None, window=action.target.window if action.target else "",
            app=action.target.app if action.target else "", role=action.target.role if action.target else "",
            label=action.target.name if action.target else "")
        words = {"action": planned.summary or action.kind, "effect": desktop_confirm.EFFECTS.get(decision.risk,
                                                                                                    decision.risk),
                 "risk": decision.risk, "reasons": decision.reasons}
        card = desktop_confirm.BROKER.issue(
            desktop=self.desktop, chat_id=self.owner.chat_id, session_id=self.id, identity=identity,
            target=(f"{action.target.role} \"{action.target.name}\"" if action.target else "the focused window"),
            seconds=self.confirm_seconds, **app_grants.card_words(words, program, decision.verdict))
        record.card_id = card.id
        self.journal.write("confirm_asked", card=card.id, risk=decision.risk)
        try:
            remaining = max(0.1, card.deadline - desktop_confirm.BROKER.clock())
            try:
                answer = await self._stoppable(asyncio.wait_for(phases.confirm(card), timeout=remaining))
            except asyncio.TimeoutError:
                desktop_confirm.BROKER.close(card.id, desktop_confirm.EXPIRED)
                answer = None
            if not answer:
                self.journal.write("confirm_refused", card=card.id, reason="no answer")
                return "the owner did not approve it (refused, silent or expired)"
            approver, nonce = answer
            self.check_alive()
            ok, why = desktop_confirm.BROKER.approve(card.id, nonce, approver, await phases.identify(planned))
            self.journal.write("confirm_approved" if ok else "confirm_refused", card=card.id, reason=why[:120])
            return "" if ok else why
        finally:
            desktop_confirm.BROKER.close(card.id, desktop_confirm.DENIED)


async def _voice_hold(session: DesktopSession, planned: PlannedStep | None = None) -> None:
    ink = sys.modules.get("engine.tools.desktop.overlay")        # DESK-05: the next action shown, then its pace
    if ink is not None and planned is not None:
        await session._stoppable(ink.before_input(session, planned))
    hold = sys.modules.get("engine.tools.desktop.voice_hold")    # loaded by the desktop voice only (DESK-10)
    if hold is not None:
        await hold.wait(session)


# --------------------------------------------------------------------------- #
# Opening a session; the chat switches
# --------------------------------------------------------------------------- #

_SESSIONS: dict[str, DesktopSession] = {}           # chat id -> its running session
_RESUME: dict[str, DesktopSession] = {}             # chat id -> its session released at the end of a turn
_STATE_LOCK = threading.Lock()


def _forget(session: DesktopSession) -> None:
    with _STATE_LOCK:
        if _SESSIONS.get(session.owner.chat_id) is session:
            del _SESSIONS[session.owner.chat_id]


def agent_folder(settings) -> Path:
    """data/desktop_agent; for a temporary chat's turn its own TEMPORARY_CHAT folder (removed with the chat)."""
    from engine.core import temporary_scope

    layout = temporary_scope.current()
    return Path(layout.root) / "desktop_agent" if layout is not None else Path(settings.paths.data_dir) / "desktop_agent"


async def open_session(settings, requester: Requester, scope: SessionScope, *, env: dict | None = None,
                       clock: Callable[[], float] = time.monotonic, xinput2=None) -> DesktopSession:
    section = getattr(settings, "desktop_agent", None)
    if not getattr(section, "enabled", False):
        raise SessionRefused("the desktop agent is off (desktop_agent.enabled)")
    if requester.origin != LOCAL_OWNER:
        raise SessionRefused("only the local owner opens a desktop session: no automation, delegated agent, MCP "
                             "client or remote user")
    if not chat_on(requester.chat_id):
        raise SessionRefused("the Desktop chip of this chat is off")
    if requester.chat_id in _SESSIONS:
        raise DesktopBusy("this chat already has a desktop session")
    minutes = min(float(scope.minutes), float(section.session_minutes))
    if minutes <= 0 or not scope.kinds:
        raise SessionRefused("a desktop session needs a duration and the kinds of action it may send")
    if scope.mode not in desktop_modes.MODES:
        raise SessionRefused(f"unknown desktop mode {scope.mode!r}")
    if scope.mode == desktop_modes.DIRECT and (refusal := desktop_modes.direct_refusal(section, env, xinput2)):
        raise SessionRefused(refusal)
    if (reached := limits.refusal(requester.chat_id, section)):
        raise SessionRefused(reached)
    if scope.mode == desktop_modes.BACKGROUND and (refusal := desktop_modes.background_refusal(env)):
        raise SessionRefused(refusal)                     # DESK-15: the platform does not confirm the accessibility
    folder = agent_folder(settings)
    desktop = desktop_identity(env)
    previous = _RESUME.get(requester.chat_id)              # released at the end of a turn: resumed when unchanged
    if previous is not None and (previous.scope.mode != scope.mode or previous.desktop != desktop
                                 or previous.scope.kinds != frozenset(scope.kinds) or clock() >= previous.expires
                                 or previous.scope.apps != frozenset(a.lower() for a in scope.apps)):
        _RESUME.pop(requester.chat_id, None)
        previous = None
    session_id = previous.id if previous is not None else uuid.uuid4().hex[:16]
    if desktop_stop.switch_for(desktop).tripped is not None:
        raise SessionRefused("this desktop was stopped: switch the chat's Desktop chip on again to resume")
    claim = DesktopClaim(desktop, folder / "locks", session_id)
    await claim.acquire(float(section.claim_wait_s))
    recover(folder / "journal", desktop)                  # holding the claim: only dead sessions' steps are marked
    if not chat_on(requester.chat_id) or (previous is not None and _RESUME.get(requester.chat_id) is not previous):
        claim.release()                                   # switched off (or the mode changed) while it waited
        raise SessionRefused("the Desktop chip of this chat was switched off or its mode changed")
    _RESUME.pop(requester.chat_id, None)
    journal = previous.journal if previous is not None else Journal(folder / "journal", session_id)   # not read again
    session = DesktopSession(requester, SessionScope(frozenset(a.lower() for a in scope.apps),
                                                     frozenset(scope.kinds), minutes, scope.goal, scope.mode), desktop,
                             claim, journal, clock)
    session.confirm_seconds = float(getattr(section, "confirm_seconds", 60) or 60)
    if previous is not None:                              # the same session again: its steps, expiry and grants
        session.started, session.expires, session.steps = previous.started, previous.expires, previous.steps
        session.app_grants = previous.app_grants
        journal.write("session_resume", False, chat=requester.chat_id, mode=scope.mode, steps=session.steps)
    else:
        journal.write("session_start", chat=requester.chat_id, desktop=desktop, minutes=minutes,
                      kinds=sorted(scope.kinds), apps=sorted(session.scope.apps), mode=scope.mode)
    with _STATE_LOCK:
        _SESSIONS[requester.chat_id] = session
    chat = requester.chat_id
    limits.started(chat)
    session.before_step = lambda: limits.charge(chat, section)
    from engine.tools.desktop import app_context

    session.after_step = app_context.step_hook(settings)
    session.advisors = roles.advisors(settings)
    if getattr(section, "overlay", False):                # DESK-05 (off: never imported)
        from engine.tools.desktop import overlay
        overlay.attach(session, settings)
    desktop_stop.start_paths(session, section, env)
    return session


def chat_on(chat_id: str) -> bool:
    return chat_store.on(chat_id)


def set_chat(chat_id: str, on: bool) -> dict:
    """The chat's Desktop chip. Off: its running session gets the priority stop (inputs released), no new one starts.
    On: the owner's explicit resume of a stopped desktop (a stop never ends by itself). Either way the chat's next
    session is a new one (its per-app grants asked again)."""
    with _STATE_LOCK:
        chat_store.set_on(chat_id, on)
        _RESUME.pop(chat_id, None)
        limits.reset(chat_id)                             # DESK-13: off and on again is the owner's new budget
        running = _SESSIONS.get(chat_id)
    if on:
        desktop_stop.rearm_all()                          # the local owner's explicit resume
    elif running is not None:
        running.stop("chip", "the Desktop chip of the chat was switched off")
    return chat_state(chat_id)


def turn_ended(chat_id: str) -> bool:
    """The chat's turn ended (turn_phases/cleanup.py): its running session releases the desktop's claim."""
    running = _SESSIONS.get(chat_id)
    if running is None or running.state != ACTIVE:
        return False
    running.release_claim("the turn ended: the desktop is free; the chat's next desktop call resumes this session")
    return True


def forget_resume(chat_id: str) -> None:
    """The next session of this chat is a new one (the mode changed)."""
    _RESUME.pop(chat_id, None)


def stop_chat(chat_id: str, source: str = "button") -> dict | None:
    """The interface's Stop for this chat: its session's priority stop (None when it has none running)."""
    running = _SESSIONS.get(chat_id)
    if running is None or running.state != ACTIVE:
        return None
    return running.stop(source).as_dict()


def heartbeat(chat_id: str) -> bool:
    """The client is alive (the watchdog of a running session counts from here)."""
    running = _SESSIONS.get(chat_id)
    watchdog = getattr(running, "watchdog", None)
    if watchdog is None:
        return False
    watchdog.beat()
    return True


def chat_state(chat_id: str) -> dict:
    session = _SESSIONS.get(chat_id)
    return {"chat_id": chat_id, "on": chat_on(chat_id),
            "session": session.describe() if session is not None and session.alive() else None}


def stop_all(reason: str = "the desktop agent was switched off") -> int:
    """Every session ends (the switch went off, the engine stops; tests); every chip off in memory (the saved chips
    come back at the next chat_store.bind). Returns how many ended."""
    with _STATE_LOCK:
        running = list(_SESSIONS.values())
        _RESUME.clear()
        chat_store.forget_all()
        limits.forget_all()
    for session in running:
        session.cancel(reason)
    return len(running)
