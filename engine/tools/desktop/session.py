"""
One desktop session per desktop, one writer, phases kept apart (DESK-02). Behind desktop_agent.enabled (off by
default): nothing here is imported at start-up; the routes of the chat's Desktop chip import it on use.

  DesktopSession    owned by the LOCAL OWNER of one chat (the apps, the action kinds and the duration he chose; an
                    expiry; cancel; never resumed by itself). No automation, delegated agent, MCP client or remote user
                    opens one or acts through one: every step names its requester, checked against the owner's
  DesktopClaim      the exclusive claim of a desktop: an in-process lease AND a lock file (flock: released by the
                    kernel when the process dies), so a second request waits claim_wait_s or is refused, and two
                    writers never interleave their input
  run_step()        observe -> plan -> permit (gate.py, never the model) -> execute -> verify, each a separate typed
                    stage; the session must still be alive before each one (expiry and cancel end the input within
                    one step); an acting step is journalled with its idempotency key BEFORE its input is sent
                    (session_journal.py), so a restart marks it "cancelled, not run" and never replays it
  chat switches     the chat's Desktop chip: ON lets that chat open a session (still through the gate), OFF stops its
                    running session at once (its release hooks run: inputs released) and no new one starts
"""

from __future__ import annotations

import asyncio
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.tools.desktop import gate as desktop_gate
from engine.tools.desktop.session_journal import Journal, idempotency_key, recover

LOCAL_OWNER = "local_owner"
ORIGINS = (LOCAL_OWNER, "automation", "delegated", "mcp", "remote", "channel", "scheduled")
ACTIVE, ENDED, CANCELLED, EXPIRED = "active", "ended", "cancelled", "expired"


class SessionRefused(Exception):
    """A session cannot be opened or used by this requester now (the reason is in the message)."""


class DesktopBusy(SessionRefused):
    """Another session holds this desktop."""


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


@dataclass(frozen=True)
class Observation:
    version: int
    data: Any = None


@dataclass(frozen=True)
class PlannedStep:
    action: desktop_gate.DesktopAction
    arguments: dict = field(default_factory=dict)   # what the executor needs (never journalled as text)
    summary: str = ""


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


@dataclass
class StepRecord:
    index: int
    key: str = ""
    stages: list[str] = field(default_factory=list)
    decision: desktop_gate.GateDecision | None = None
    execution: Execution | None = None
    verification: Verification | None = None
    status: str = "planned"               # done | failed | not_permitted | needs_confirmation | nothing | out_of_scope


def desktop_identity(env: dict | None = None) -> str:
    """The desktop a session claims: one per X display or Wayland socket (one per user session elsewhere)."""
    env = os.environ if env is None else env
    if env.get("WAYLAND_DISPLAY"):
        return f"wayland{env['WAYLAND_DISPLAY']}"
    if env.get("DISPLAY"):
        return f"x11{env['DISPLAY']}"
    return f"desktop-{os.getuid() if hasattr(os, 'getuid') else 'user'}"


# --------------------------------------------------------------------------- #
# The exclusive claim of a desktop
# --------------------------------------------------------------------------- #

_LEASES: dict[str, str] = {}              # desktop -> session id holding it in this process
_LEASES_LOCK = threading.Lock()


class DesktopClaim:
    def __init__(self, desktop: str, folder: Path, session_id: str):
        self.desktop, self.session_id = desktop, session_id
        safe = re.sub(r"[^\w.-]", "_", desktop)
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / f"{safe}.lock"
        self._handle = None

    def try_acquire(self) -> bool:
        with _LEASES_LOCK:
            if self.desktop in _LEASES:
                return False
            if not self._lock_file():
                return False
            _LEASES[self.desktop] = self.session_id
            return True

    def _lock_file(self) -> bool:
        try:
            import fcntl
        except ImportError:                               # Windows: the in-process lease only
            return True
        handle = open(self.path, "a+", encoding="utf-8")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()} {self.session_id}\n")
        handle.flush()
        self._handle = handle
        return True

    async def acquire(self, wait_s: float) -> None:
        deadline = time.monotonic() + max(0.0, wait_s)
        while not self.try_acquire():
            if time.monotonic() >= deadline:
                raise DesktopBusy(f"the desktop {self.desktop} is in use by another session: refused")
            await asyncio.sleep(0.05)

    def release(self) -> None:
        with _LEASES_LOCK:
            if _LEASES.get(self.desktop) == self.session_id:
                del _LEASES[self.desktop]
            if self._handle is not None:
                self._handle.close()                      # closing drops the flock
                self._handle = None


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

    # ---- life
    def alive(self) -> bool:
        if self.state == ACTIVE and self.clock() >= self.expires:
            self.end(EXPIRED, "the session's time is over")
        return self.state == ACTIVE

    def check_alive(self) -> None:
        if not self.alive():
            raise SessionEnded(f"the desktop session {self.state}: {self.end_reason}")

    def end(self, state: str = ENDED, reason: str = "") -> None:
        """Ends the session: held inputs released first, then the claim; never resumed by itself."""
        if self.state != ACTIVE:
            return
        self.state, self.end_reason = state, reason
        for release in list(self.release_hooks):
            try:
                release()
            except Exception:                             # one failing release never keeps the others from running
                pass
        self.journal.write("session_end", reason=f"{state}: {reason}"[:200])
        self.claim.release()
        _forget(self)

    def cancel(self, reason: str = "cancelled by the owner") -> None:
        self.end(CANCELLED, reason)

    def describe(self) -> dict:
        return {"id": self.id, "state": self.state, "desktop": self.desktop, "apps": sorted(self.scope.apps),
                "kinds": sorted(self.scope.kinds), "seconds_left": max(0, round(self.expires - self.clock())),
                "steps": self.steps}

    # ---- one step
    def _check_requester(self, requester: Requester) -> None:
        if requester.origin != LOCAL_OWNER or requester != self.owner:
            raise SessionRefused("this desktop session belongs to the local owner of its chat: no automation, "
                                 "delegated agent, MCP client or remote user acts through it")

    def _in_scope(self, action: desktop_gate.DesktopAction) -> str:
        if action.kind not in self.scope.kinds:
            return f"the action {action.kind} is outside the session's scope"
        app = (action.target.app if action.target else "").lower()
        if app and app not in self.scope.apps:
            return f"the program {app} is outside the session's scope"
        return ""

    async def run_step(self, requester: Requester, phases: StepPhases) -> StepRecord:
        self._check_requester(requester)
        record = StepRecord(index=self.steps)
        self.steps += 1
        self.check_alive()
        record.stages.append(Stage.OBSERVE.value)
        observation = await phases.observe()
        self.check_alive()
        record.stages.append(Stage.PLAN.value)
        planned = await phases.plan(observation)
        if planned is None:
            record.status = "nothing"
            return record
        outside = self._in_scope(planned.action)
        if outside:
            record.status = "out_of_scope"
            record.decision = desktop_gate.GateDecision(desktop_gate.REFUSE, "scope", (outside,), False, False)
            return record
        self.check_alive()
        record.stages.append(Stage.PERMIT.value)
        record.decision = desktop_gate.decide(planned.action, phases.policy, self.carlegid)
        if record.decision.verdict == desktop_gate.REFUSE:
            record.status = "not_permitted"
            return record
        if record.decision.verdict == desktop_gate.CONFIRM:
            record.status = "needs_confirmation"          # DESK-CONFIRM: the owner's card; never run from here
            return record
        self.check_alive()
        record.key = idempotency_key(self.id, record.index, planned.action.kind, planned.arguments)
        self.journal.intent(record.key, record.index, planned.action.kind, planned.summary, planned.arguments)
        record.stages.append(Stage.EXECUTE.value)
        try:
            record.execution = await phases.execute(planned)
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


# --------------------------------------------------------------------------- #
# Opening a session; the chat switches
# --------------------------------------------------------------------------- #

_SESSIONS: dict[str, DesktopSession] = {}           # chat id -> its running session
_CHATS_ON: set[str] = set()                         # chats whose Desktop chip is on (in memory: off after a restart)
_STATE_LOCK = threading.Lock()


def _forget(session: DesktopSession) -> None:
    with _STATE_LOCK:
        if _SESSIONS.get(session.owner.chat_id) is session:
            del _SESSIONS[session.owner.chat_id]


def agent_folder(settings) -> Path:
    return Path(settings.paths.data_dir) / "desktop_agent"


async def open_session(settings, requester: Requester, scope: SessionScope, *, env: dict | None = None,
                       clock: Callable[[], float] = time.monotonic) -> DesktopSession:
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
    folder = agent_folder(settings)
    session_id = uuid.uuid4().hex[:16]
    desktop = desktop_identity(env)
    claim = DesktopClaim(desktop, folder / "locks", session_id)
    await claim.acquire(float(section.claim_wait_s))
    recover(folder / "journal", desktop)                  # holding the claim: only dead sessions' steps are marked
    if not chat_on(requester.chat_id):                    # switched off while it waited
        claim.release()
        raise SessionRefused("the Desktop chip of this chat was switched off")
    journal = Journal(folder / "journal", session_id)
    session = DesktopSession(requester, SessionScope(frozenset(a.lower() for a in scope.apps),
                                                     frozenset(scope.kinds), minutes), desktop, claim, journal, clock)
    journal.write("session_start", chat=requester.chat_id, desktop=desktop, minutes=minutes,
                  kinds=sorted(scope.kinds), apps=sorted(session.scope.apps))
    with _STATE_LOCK:
        _SESSIONS[requester.chat_id] = session
    return session


def chat_on(chat_id: str) -> bool:
    return chat_id in _CHATS_ON


def set_chat(chat_id: str, on: bool) -> dict:
    """The chat's Desktop chip. Off: its running session stops at once (inputs released), no new one starts."""
    with _STATE_LOCK:
        if on:
            _CHATS_ON.add(chat_id)
        else:
            _CHATS_ON.discard(chat_id)
        running = _SESSIONS.get(chat_id)
    if not on and running is not None:
        running.cancel("the Desktop chip of the chat was switched off")
    return chat_state(chat_id)


def chat_state(chat_id: str) -> dict:
    session = _SESSIONS.get(chat_id)
    return {"chat_id": chat_id, "on": chat_on(chat_id),
            "session": session.describe() if session is not None and session.alive() else None}


def stop_all(reason: str = "the desktop agent was switched off") -> int:
    """Every session ends (the switch went off, the engine stops); every chip off. Returns how many ended."""
    with _STATE_LOCK:
        running = list(_SESSIONS.values())
        _CHATS_ON.clear()
    for session in running:
        session.cancel(reason)
    return len(running)
