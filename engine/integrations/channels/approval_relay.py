"""
Permission requests of remote agent tasks relayed to the OWNER (engine/integrations/channels/agent_tasks.py).

A task turn is unattended: nobody is at the window. Each of its permission requests is
  - posted to the owner's own channel (tasks.approval_channel, else the channel of the task when its paired owner
    can answer there, else the first paired channel, Telegram first) with a short code: the owner answers
    "approve CODE" or "deny CODE" (the code may be left out when only one request waits);
  - written to CarlEgid's notifications (the inbox) and shown in the chat's own dialog on the PC, where the owner can
    answer too;
  - DENIED when nobody answered within tasks.approval_timeout_s. Nothing is ever approved by itself.
Only the paired owner's own account, in its direct chat, can answer (ChannelAdapter.is_owner). A package install is
refused at once (the unattended resolvers never approve one) and a destructive action can only be confirmed on the
PC (its explicit confirmation); the channel can refuse both.

Buttons (a channel whose approval_buttons_on() is true: Telegram with integrations.telegram.approval_buttons): the
request also gets Approve / Deny / Open on the PC buttons, with a friction that follows its risk (approval_risk.py):
low = one tap, medium = a second "Confirm" after the command or change is shown, high = no Approve at all (the PC
only, typed approvals included). The buttons carry a one-time random token of the request (PendingApproval.token),
which ends with it; the typed "approve CODE" keeps working.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import secrets
from dataclasses import dataclass, field
from typing import Any, Callable

from engine.core.i18n import msg
from engine.integrations.channels.common import PAIRING_ALPHABET, ChannelState, Inbound
from engine.core.service_views import Channels

logger = logging.getLogger(__name__)

CODE_LENGTH = 4
APPROVE_WORDS = frozenset({"approve", "approved", "allow", "yes", "ok", "si", "sì", "oui", "ja", "sí", "да", "是"})
DENY_WORDS = frozenset({"deny", "denied", "refuse", "reject", "no", "non", "nein", "нет", "否"})
SUMMARY_CHARS = 300
TOKEN_BYTES = 16                                  # the buttons' one-time token: 128 random bits


def new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


@dataclass
class PendingApproval:
    code: str
    request_id: str
    conversation_id: str
    origin: Any                                   # the adapter the task came from
    origin_address: Any
    approver: Any                                 # the adapter that asks the owner (None: the inbox only)
    destructive: bool
    summary: str
    timer: asyncio.Task | None = None
    risk: str = "medium"                          # low | medium | high (approval_risk.py): the buttons' friction
    detail: str = ""                              # the command or the change, shown before a medium "Confirm"
    pc_only: bool = False                         # approved only on the PC (destructive, or high with the buttons)
    token: str = field(default_factory=new_token)  # one-time token of the buttons (renewed at each step)
    confirming: bool = False                      # medium: the first tap was given, "Confirm" is shown
    handle: Any = None                            # the approver's message with the buttons (its own data)
    deciding: bool = False                        # decide() runs: it closes the buttons itself


def parse_answer(text: str) -> tuple[str, str] | None:
    """("allow" | "deny", code or "") of an approval reply, None when the text is not one."""
    words = (text or "").strip().lower().replace(":", " ").split()
    if not words or len(words) > 2:
        return None
    if words[0] in APPROVE_WORDS:
        decision = "allow"
    elif words[0] in DENY_WORDS:
        decision = "deny"
    else:
        return None
    return decision, (words[1].upper() if len(words) == 2 else "")


class ApprovalRelay:
    def __init__(self, services: Channels, adapters: Callable[[], list]):
        self._services = services
        self._adapters = adapters
        self._pending: dict[str, PendingApproval] = {}

    # ------------------------------------------------------------------ #
    # Who asks the owner
    # ------------------------------------------------------------------ #

    def approver_for(self, origin: Any, wanted: str) -> Any:
        """The running, paired channel where the owner answers (None: only the inbox and the PC)."""
        adapters = self._adapters()
        if wanted:
            candidates = [adapter for adapter in adapters if adapter.name == wanted]
        else:
            others = sorted((a for a in adapters if a is not origin), key=lambda a: (a.name != "telegram", a.name))
            candidates = ([origin] if getattr(origin, "relays_approvals", True) else []) + others
        for adapter in candidates:
            try:
                state = adapter.load_state()
            except Exception as exc:
                logger.debug("%s channel: state not read for an approval: %s", adapter.label, exc)
                continue
            if state.paired and adapter.running and adapter.address(state) is not None \
                    and getattr(adapter, "relays_approvals", True):
                return adapter
        return None

    def _code(self) -> str:
        while True:
            code = "".join(secrets.choice(PAIRING_ALPHABET) for _ in range(CODE_LENGTH))
            if code not in self._pending:
                return code

    # ------------------------------------------------------------------ #
    # A request of a task
    # ------------------------------------------------------------------ #

    async def ask(self, origin: Any, origin_address: Any, conversation_id: str, event: dict, sender: str,
                  settings: Any) -> None:
        from engine.security.permissions.permission_manager import DENY, INSTALL_FIELD, PERMISSION_TIMEOUT_S

        request_id = str(event.get("request_id") or "")
        tool = str(event.get("tool") or "")
        summary = (str(event.get("summary") or "") or tool)[:SUMMARY_CHARS]
        if event.get(INSTALL_FIELD):
            self._services.permissions.resolve(request_id, DENY)
            await origin.send(origin_address, msg("Refused: package installs are never approved from a remote task ({summary}).",
                                                  summary=summary))
            return
        approver = self.approver_for(origin, settings.approval_channel)
        pending = PendingApproval(self._code(), request_id, conversation_id, origin, origin_address, approver,
                                  bool(event.get("destructive")), summary)
        pending.pc_only = pending.destructive
        buttons = approver is not None and bool(getattr(approver, "approval_buttons_on", lambda: False)())
        if buttons:
            from engine.integrations.channels import approval_risk

            folder = getattr(origin, "task_folder", lambda _: None)(conversation_id)
            pending.risk, pending.detail = approval_risk.risk_of(event, folder), approval_risk.detail_of(event)
            pending.pc_only = pending.destructive or pending.risk == approval_risk.HIGH
        self._pending[pending.code] = pending
        timeout = min(float(settings.approval_timeout_s), PERMISSION_TIMEOUT_S - 5)
        minutes = max(1, round(timeout / 60))
        self._notify(origin, conversation_id, tool, summary)
        if approver is not None:
            if pending.destructive:
                text = msg("🔐 A task from {channel} ({sender}) wants a DESTRUCTIVE action: {summary}\nIt can be "
                           "confirmed only in CarlEgid. Reply \"deny {code}\" to refuse it.", channel=origin.label,
                           sender=sender, summary=summary, code=pending.code)
            elif pending.pc_only:
                text = msg("🔐 A task from {channel} ({sender}) wants a high-risk action: {tool}: {summary}\nIt can be "
                           "approved only in CarlEgid. Reply \"deny {code}\" to refuse it.", channel=origin.label,
                           sender=sender, tool=tool, summary=summary, code=pending.code)
            else:
                text = msg("🔐 A task from {channel} ({sender}) asks: {tool}: {summary}\nReply \"approve {code}\" or "
                           "\"deny {code}\" within {minutes} min (no answer = denied). It is also waiting in CarlEgid.",
                           channel=origin.label, sender=sender, tool=tool, summary=summary, code=pending.code,
                           minutes=minutes)
            address = approver.address(approver.load_state())
            if approver is origin and origin_address == address:
                address = origin_address                 # the same chat: in the task's topic where there are topics
            if not (buttons and await approver.send_approval(address, pending, text)):
                await approver.send(address, text)       # no buttons (or the service refused them): the text as before
        if approver is not origin:
            await origin.send(origin_address, msg("⏸ Waiting for the owner's approval: {summary}", summary=summary))
        pending.timer = asyncio.get_running_loop().create_task(self._expire(pending.code, timeout))

    def _notify(self, origin: Any, conversation_id: str, tool: str, summary: str) -> None:
        """The request in CarlEgid's notifications (the inbox); a missing scheduler is only logged."""
        scheduler = getattr(self._services, "scheduler", None)
        if scheduler is None:
            return
        try:
            scheduler.tasks.notify(origin.load_state().owner_user_id,
                                   msg("Approval needed for a task from {channel}: {tool}", channel=origin.label, tool=tool),
                                   summary, conversation_id)
        except Exception as exc:
            logger.warning("Approval notification not written: %s", exc)

    async def _expire(self, code: str, timeout: float) -> None:
        from engine.security.permissions.permission_manager import DENY

        await asyncio.sleep(timeout)
        pending = self._pending.pop(code, None)
        if pending is None:
            return
        self._services.permissions.resolve(pending.request_id, DENY)
        await self._closed(pending, "expired")
        text = msg("⌛ No answer in time: denied ({summary}).", summary=pending.summary)
        await self._tell(pending, text)

    async def _closed(self, pending: PendingApproval, outcome: str) -> None:
        """The buttons of an ended request are disabled with its outcome (approved | denied | expired | elsewhere)."""
        if pending.handle is None or pending.approver is None:
            return
        try:
            await pending.approver.approval_closed(pending, outcome)
        except Exception as exc:
            logger.warning("Approval buttons not closed: %s", exc)

    async def _tell(self, pending: PendingApproval, text: str) -> None:
        try:
            if pending.approver is not None:
                address = pending.approver.address(pending.approver.load_state())
                if pending.approver is pending.origin and pending.origin_address == address:
                    address = pending.origin_address     # the same chat: in the task's topic where there are topics
                await pending.approver.send(address, text)
            if pending.approver is not pending.origin:
                await pending.origin.send(pending.origin_address, text)
        except Exception as exc:
            logger.warning("Approval outcome not posted: %s", exc)

    def resolved(self, request_id: str) -> None:
        """The request was answered elsewhere (the PC dialog): nothing waits for the channel any more."""
        for code, pending in list(self._pending.items()):
            if pending.request_id == request_id:
                self._drop(code)

    def end_conversation(self, conversation_id: str) -> None:
        for code, pending in list(self._pending.items()):
            if pending.conversation_id == conversation_id:
                self._drop(code)

    def _drop(self, code: str) -> None:
        pending = self._pending.pop(code, None)
        if pending is not None and pending.timer is not None and not pending.timer.done():
            pending.timer.cancel()
        if pending is not None and pending.handle is not None and not pending.deciding:
            try:                                      # answered on the PC, or the turn ended: the buttons go grey
                asyncio.get_running_loop().create_task(self._closed(pending, "elsewhere"))
            except RuntimeError:
                pass

    def waiting(self) -> list[PendingApproval]:
        return list(self._pending.values())

    def by_token(self, adapter: Any, token: str) -> PendingApproval | None:
        """The request waiting on this adapter whose buttons carry this token (None: unknown, used or expired)."""
        for pending in self._pending.values():
            if pending.approver is adapter and hmac.compare_digest(pending.token.encode(), str(token).encode()):
                return pending
        return None

    async def decide(self, pending: PendingApproval, allow: bool) -> bool:
        """The owner's decision (typed or a button); False when the request was no longer waiting."""
        from engine.security.permissions.permission_manager import ALLOW_ONCE, DENY

        pending.deciding = True
        self._drop(pending.code)
        if not self._services.permissions.resolve(pending.request_id, ALLOW_ONCE if allow else DENY):
            await self._closed(pending, "elsewhere")
            return False
        await self._closed(pending, "approved" if allow else "denied")
        await self._tell(pending, msg("✔ Approved: {summary}", summary=pending.summary) if allow
                         else msg("✖ Denied: {summary}", summary=pending.summary))
        return True

    # ------------------------------------------------------------------ #
    # The owner's answer
    # ------------------------------------------------------------------ #

    async def answer(self, adapter: Any, inbound: Inbound, state: ChannelState) -> bool:
        """True when the message was the owner's approval reply (handled here, never a chat turn)."""
        parsed = parse_answer(inbound.text)
        if parsed is None or not state.paired or not inbound.direct or not adapter.is_owner(inbound, state):
            return False
        decision, code = parsed
        mine = [p for p in self._pending.values() if p.approver is adapter]
        if not mine:
            return False                              # nothing waits: an ordinary "yes" / "no" of the chat
        address = adapter.address(state)
        address = inbound.address if inbound.address == address else address    # answered where it was written
        if code:
            chosen = next((p for p in mine if p.code == code), None)
            if chosen is None:
                await adapter.send(address, msg("No request waits with the code {code}.", code=code))
                return True
        elif len(mine) == 1:
            chosen = mine[0]
        else:
            await adapter.send(address, msg("Several requests wait: answer with their code ({codes}).",
                                            codes=", ".join(p.code for p in mine)))
            return True
        if decision == "allow" and chosen.destructive:
            await adapter.send(address, msg("A destructive action can be confirmed only in CarlEgid."))
            return True
        if decision == "allow" and chosen.pc_only:
            await adapter.send(address, msg("This action can be approved only in CarlEgid."))
            return True
        if not await self.decide(chosen, decision == "allow"):
            await adapter.send(address, msg("That request is no longer waiting."))
        return True
