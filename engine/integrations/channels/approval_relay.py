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
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from dataclasses import dataclass
from typing import Any, Callable

from engine.core.i18n import msg
from engine.integrations.channels.common import PAIRING_ALPHABET, ChannelState, Inbound
from engine.core.service_views import Channels

logger = logging.getLogger(__name__)

CODE_LENGTH = 4
APPROVE_WORDS = frozenset({"approve", "approved", "allow", "yes", "ok", "si", "sì", "oui", "ja", "sí", "да", "是"})
DENY_WORDS = frozenset({"deny", "denied", "refuse", "reject", "no", "non", "nein", "нет", "否"})
SUMMARY_CHARS = 300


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
        self._pending[pending.code] = pending
        timeout = min(float(settings.approval_timeout_s), PERMISSION_TIMEOUT_S - 5)
        minutes = max(1, round(timeout / 60))
        self._notify(origin, conversation_id, tool, summary)
        if approver is not None:
            if pending.destructive:
                text = msg("🔐 A task from {channel} ({sender}) wants a DESTRUCTIVE action: {summary}\nIt can be "
                           "confirmed only in CarlEgid. Reply \"deny {code}\" to refuse it.", channel=origin.label,
                           sender=sender, summary=summary, code=pending.code)
            else:
                text = msg("🔐 A task from {channel} ({sender}) asks: {tool}: {summary}\nReply \"approve {code}\" or "
                           "\"deny {code}\" within {minutes} min (no answer = denied). It is also waiting in CarlEgid.",
                           channel=origin.label, sender=sender, tool=tool, summary=summary, code=pending.code,
                           minutes=minutes)
            await approver.send(approver.address(approver.load_state()), text)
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
        text = msg("⌛ No answer in time: denied ({summary}).", summary=pending.summary)
        await self._tell(pending, text)

    async def _tell(self, pending: PendingApproval, text: str) -> None:
        try:
            if pending.approver is not None:
                await pending.approver.send(pending.approver.address(pending.approver.load_state()), text)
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

    def waiting(self) -> list[PendingApproval]:
        return list(self._pending.values())

    # ------------------------------------------------------------------ #
    # The owner's answer
    # ------------------------------------------------------------------ #

    async def answer(self, adapter: Any, inbound: Inbound, state: ChannelState) -> bool:
        """True when the message was the owner's approval reply (handled here, never a chat turn)."""
        from engine.security.permissions.permission_manager import ALLOW_ONCE, DENY

        parsed = parse_answer(inbound.text)
        if parsed is None or not state.paired or not inbound.direct or not adapter.is_owner(inbound, state):
            return False
        decision, code = parsed
        mine = [p for p in self._pending.values() if p.approver is adapter]
        if not mine:
            return False                              # nothing waits: an ordinary "yes" / "no" of the chat
        address = adapter.address(state)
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
        self._drop(chosen.code)
        if not self._services.permissions.resolve(chosen.request_id, ALLOW_ONCE if decision == "allow" else DENY):
            await adapter.send(address, msg("That request is no longer waiting."))
            return True
        await self._tell(chosen, msg("✔ Approved: {summary}", summary=chosen.summary) if decision == "allow"
                         else msg("✖ Denied: {summary}", summary=chosen.summary))
        return True
