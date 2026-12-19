"""
The trusted local confirmation of a desktop action (DESK-CONFIRM). Imported on use only (a gated desktop action, a
desktop session), never at start-up; the chat's permission route asks it about a request only when it is loaded.

  Card          what the owner sees and approves: the action, the target, the recipient, the effect. Specific (one
                action), single-use (a nonce spent by the first approval), bound to the chat, the session, the desktop
                and the target's IDENTITY (pid, window, element path / ref, label, observation version, the point),
                with a short deadline. Silence and expiry cancel
  Approver      who answers: only the LOCAL OWNER at the CarlEgid window (origin local_owner, from this computer,
                through the interface, not a script) approves. An MCP client, an automation, a scheduled task, a
                remote user, a delegated agent, a replay script or a synthetic input never does
  Broker        the cards of this process; while one is pending its desktop's input is FROZEN (backends.py refuses
                every click, typing and key on it); approve() refuses a replay, a late answer, an approval after any
                relevant change (target moved or relabelled, window replaced, text edited) and every approver but the
                local owner
  ask_owner()   today's desktop tools: the card shown by the existing CarlEgid confirmation dialog
                (permissions.confirm_destructive: full access and "always allow" never apply), bound to its request
                id; the route that answers it (engine/api/routes/chat/chat.py) lets only the local owner approve it
                (route_check()). Where nobody can answer (an automation, a channel, a sub-agent, a network user) the
                step is handed to the person: "do this yourself"
"""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import threading
import time
import uuid
from dataclasses import dataclass, field, replace
from typing import Awaitable, Callable

CARD_SECONDS = 60.0
PENDING, APPROVED, DENIED, EXPIRED, INVALIDATED, USED = "pending", "approved", "denied", "expired", "invalidated", "used"
LOCAL_OWNER = "local_owner"
HAND_OFF = ("DESKTOP ACTION NOT SENT ({what}): it needs the owner's confirmation at the CarlEgid window, which is not "
            "possible here. Tell the user what is ready so they do this step themselves.")
NOT_APPROVED = ("the owner did NOT approve this desktop action ({what}): {reason}. Do not retry it nor work around it "
                "(no other click, key or text that does the same): tell the user what you wanted to do.")
EFFECTS = {"send": "sends or publishes data out of this computer", "purchase": "spends money",
           "booking": "books or reserves", "delete": "deletes or moves to the trash", "login": "logs in or out",
           "account": "changes account data", "submit": "submits what is in the field or the form",
           "secret": "types a password, a code or payment data", "close": "closes a window or quits a program",
           "grant": "grants access or shares data", "run_dialog": "opens a dialog that runs commands",
           "unknown": "the element under the pointer could not be identified: it may do anything this window does",
           "model_flag": "the model flagged a risk", "carlegid": "acts on CarlEgid itself"}


@dataclass(frozen=True)
class Identity:
    """What the target IS when the card is made; any difference later invalidates the approval."""

    pid: int | None = None
    window: str = ""                      # title of the window
    app: str = ""
    element: str = ""                     # element path / ref ("" for a bare pixel)
    role: str = ""
    label: str = ""
    observation: int | None = None        # the observation version the plan was made on
    point: tuple[int, int] | None = None  # where a pixel action lands
    text_digest: str = ""                 # what the field holds (edited text invalidates)

    def changes(self, now: "Identity | None") -> list[str]:
        if now is None:
            return ["the target is gone"]
        found = []
        for name, what in (("pid", "the program changed"), ("window", "the window was replaced or renamed"),
                           ("app", "the program changed"), ("element", "the element changed"),
                           ("role", "the element changed"), ("label", "the element was relabelled"),
                           ("point", "the target moved"), ("text_digest", "the text was edited")):
            if getattr(self, name) != getattr(now, name):
                found.append(what)
        if self.observation is not None and now.observation is not None and now.observation != self.observation:
            found.append("the screen changed since the plan")
        return sorted(set(found))


def text_digest(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16] if text else ""


@dataclass(frozen=True)
class Approver:
    origin: str                           # local_owner | mcp | automation | scheduled | remote | delegated | script
    local: bool = False                   # from this computer
    via: str = ""                         # "interface" (the CarlEgid window) | "api" | "synthetic" ...
    synthetic: bool = False               # produced by injected input (xdotool, ydotool, an agent's own click)

    def refusal(self) -> str:
        if self.synthetic or self.via == "synthetic":
            return "a synthetic input cannot approve"
        if self.origin != LOCAL_OWNER:
            return f"{self.origin or 'an unknown requester'} cannot approve: only the local owner"
        if not self.local:
            return "approvals come only from this computer"
        if self.via != "interface":
            return "approvals come only from the CarlEgid window"
        return ""


@dataclass
class Card:
    id: str
    nonce: str
    desktop: str
    chat_id: str
    session_id: str
    action: str
    target: str
    recipient: str
    effect: str
    risk: str
    identity: Identity
    created: float
    deadline: float
    state: str = PENDING
    request_id: str = ""                  # the permission request showing it (today's tools)
    approver: Approver | None = None
    reasons: tuple[str, ...] = ()

    def lines(self) -> list[str]:
        out = [f"Action: {self.action}", f"Target: {self.target}", f"Effect: {self.effect}"]
        if self.recipient:
            out.insert(2, f"Recipient: {self.recipient}")
        if self.identity.window:
            out.append(f"Window: {self.identity.window}" + (f" ({self.identity.app})" if self.identity.app else ""))
        out.append(f"Valid for {max(0, round(self.deadline - self.created))} s, once")
        return out


class Broker:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self.cards: dict[str, Card] = {}
        self._lock = threading.Lock()

    def issue(self, *, desktop: str, chat_id: str, action: str, target: str, effect: str, risk: str,
              identity: Identity, recipient: str = "", session_id: str = "", seconds: float = CARD_SECONDS,
              reasons: tuple[str, ...] = ()) -> Card:
        now = self.clock()
        card = Card(id=uuid.uuid4().hex[:16], nonce=secrets.token_hex(16), desktop=desktop, chat_id=chat_id,
                    session_id=session_id, action=action[:200], target=target[:200], recipient=recipient[:200],
                    effect=effect[:200], risk=risk, identity=identity, created=now, deadline=now + max(1.0, seconds),
                    reasons=tuple(reasons))
        with self._lock:
            self._sweep(now)
            self.cards[card.id] = card
        return card

    def _sweep(self, now: float) -> None:
        for card in self.cards.values():
            if card.state == PENDING and now >= card.deadline:
                card.state = EXPIRED
        finished = [key for key, card in self.cards.items() if card.state != PENDING and now - card.deadline > 600]
        for key in finished:
            del self.cards[key]

    def frozen(self, desktop: str | None = None) -> bool:
        """A card is pending (on this desktop, or anywhere when None): the agent's input is frozen."""
        with self._lock:
            self._sweep(self.clock())
            return any(card.state == PENDING and (desktop is None or card.desktop == desktop)
                       for card in self.cards.values())

    def by_request(self, request_id: str) -> Card | None:
        with self._lock:
            return next((card for card in self.cards.values()
                         if request_id and card.request_id == request_id and card.state == PENDING), None)

    def close(self, card_id: str, state: str) -> None:
        with self._lock:
            card = self.cards.get(card_id)
            if card is not None and card.state == PENDING:
                card.state = state

    def approve(self, card_id: str, nonce: str, approver: Approver, current: Identity | None) -> tuple[bool, str]:
        """(approved, why not). Single use: the first call spends the card whatever its answer."""
        with self._lock:
            card = self.cards.get(card_id)
            if card is None:
                return False, "no such confirmation"
            now = self.clock()
            self._sweep(now)
            if card.state == EXPIRED:
                return False, "the confirmation expired"
            if card.state != PENDING:
                return False, f"the confirmation was already {card.state}: a new one is needed"
            if not secrets.compare_digest(card.nonce, nonce or ""):
                card.state = INVALIDATED
                return False, "the confirmation does not match"
            refusal = approver.refusal()
            if refusal:
                card.state = INVALIDATED
                return False, refusal
            changed = card.identity.changes(current)
            if changed:
                card.state = INVALIDATED
                return False, "; ".join(changed)
            card.state, card.approver = USED, approver
            return True, ""


BROKER = Broker()


# --------------------------------------------------------------------------- #
# The permission route (engine/api/routes/chat/chat.py): who may answer a desktop card
# --------------------------------------------------------------------------- #

def route_check(request_id: str, decision: str, by: str, local: bool, owner: bool) -> str:
    """"" = this answer may go on (not a desktop card, a refusal, or the local owner's approval); else why it is
    refused. An approval by the local owner is noted on the card (the only approver ask_owner() accepts)."""
    card = BROKER.by_request(request_id)
    if card is None or decision != "confirm_destructive":
        return ""
    if by == "script":
        return "a desktop action is approved only by the owner at the CarlEgid window, never by a script"
    if not local or not owner:
        return "a desktop action is approved only by the owner on this computer"
    card.approver = Approver(LOCAL_OWNER, local=True, via="interface")
    return ""


# --------------------------------------------------------------------------- #
# Today's desktop tools: the card through the CarlEgid confirmation dialog
# --------------------------------------------------------------------------- #

def answerable(context) -> bool:
    """A person at the CarlEgid window of THIS computer can answer: an interactive turn of the main agent."""
    return bool(getattr(context, "interactive", False)) and not getattr(context, "restricted", False) \
        and int(getattr(context, "delegation_depth", 0) or 0) == 0


def preview(card: Card, title: str, warning: str) -> dict:
    from engine.core.i18n import localization_fields

    lines = card.lines()
    item = {"kind": "desktop", "command": f"{card.action} -> {card.target}"[:200], "title": title,
            **localization_fields(title), "severity": "full", "lines": lines, "count": len(lines), "size": None}
    return {"kind": "desktop", "severity": "full", "items": [item], "warning": warning,
            **localization_fields(warning, "warning_")}


async def ask_owner(context, tool_name: str, arguments: dict, card: Card, summary: str, title: str, warning: str,
                    current: Callable[[], Awaitable[Identity | None]]) -> str:
    """"" = approved by the local owner and the target unchanged; else the refusal for the model. The card is always
    closed on return (approved = spent)."""
    what = f"{card.action} -> {card.target}"
    try:
        permissions = getattr(getattr(context, "services", None), "permissions", None)
        if not answerable(context) or not hasattr(permissions, "confirm_destructive"):
            BROKER.close(card.id, DENIED)
            return HAND_OFF.format(what=what)
        from engine.security.permissions.permission_manager import CONFIRMED

        if hasattr(permissions, "take_deferred"):
            permissions.take_deferred(context.conversation_id, tool_name, arguments)

        async def emit(event) -> None:                 # the dialog's request id binds the card
            data = getattr(event, "data", None)
            if isinstance(data, dict) and data.get("request_id") and not card.request_id:
                card.request_id = str(data["request_id"])
            await context.emit(event)
        asking = asyncio.ensure_future(permissions.confirm_destructive(
            context.conversation_id, tool_name, arguments, summary, preview(card, title, warning), emit))
        try:
            outcome = await asyncio.wait_for(asyncio.shield(asking), timeout=max(0.5, card.deadline - BROKER.clock()))
        except asyncio.TimeoutError:
            BROKER.close(card.id, EXPIRED)
            if card.request_id and hasattr(permissions, "resolve"):
                permissions.resolve(card.request_id, "deny")        # the dialog closes: silence cancels
            try:
                await asyncio.wait_for(asking, timeout=2.0)
            except BaseException:                       # it ends with the refusal just given
                pass
            return NOT_APPROVED.format(what=what, reason="it expired unanswered")
        if outcome != CONFIRMED:
            BROKER.close(card.id, DENIED)
            return NOT_APPROVED.format(what=what, reason="refused") if outcome != "not_confirmable" \
                else HAND_OFF.format(what=what)
        approver = card.approver or Approver("unknown")
        ok, reason = BROKER.approve(card.id, card.nonce, approver, await current())
        return "" if ok else NOT_APPROVED.format(what=what, reason=reason)
    finally:
        BROKER.close(card.id, DENIED)                   # never left pending: the desktop's input is unfrozen


def with_point(identity: Identity, point: tuple[int, int] | None) -> Identity:
    return replace(identity, point=point)
