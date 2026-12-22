"""
The typed values of one desktop step (DESK-02), apart from the session that runs them (session.py re-exports them):
who asks and for what (Requester, SessionScope), the five stages' results (Observation, PlannedStep, Execution,
Verification), the stages themselves (StepPhases) and what a step left (StepRecord).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable

from engine.tools.desktop import confirm as desktop_confirm
from engine.tools.desktop import gate as desktop_gate
from engine.tools.desktop import modes as desktop_modes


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
