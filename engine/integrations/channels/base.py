"""
Common layer of the remote chat channels (Telegram, Discord, Matrix, Signal, email).

Pairing
  The owner configures the channel in Settings > Integrations (bot token, homeserver, signal-cli account...).
  CarlEgid shows a one-time pairing code (valid 10 minutes); the owner sends it from their own account.
  From then on only THAT account (and, where the service has them, only the direct chat with it) is
  accepted: messages from anybody else get no answer at all.

Network
  Every adapter only makes OUTGOING connections (long polling, a websocket opened by CarlEgid, IMAP polling,
  a local signal-cli process). No port is opened and nothing listens, so "no requests from the Internet" holds.

What a channel message can do
  It runs as a chat of the owner with computer access DISABLED and the network limits of a remote user
  (public web only, only the files of its own chats): a fixed list of tools (web search and reading, memory,
  calendar reading, reminders, image analysis). Nothing can be enabled with find_tools. Actions that need a
  permission are refused at once, with a note "open CarlEgid to approve" - with one exception: schedule_reminder is
  approved without asking when the channel is paired with the owner (the CarlEgid guest or an admin account) and the
  request carries no warning (e.g. it does not follow content read from the web). Voice notes go through the
  speech-to-text of CarlEgid, photos through the vision pipeline of the chats.

One conversation with the PC
  Each channel continues ONE chat of CarlEgid (shown on the PC with the channel of each message); /new starts
  another one, /chats and /continue N switch to an existing one, and the PC can bind any chat to the channel.
  With mirroring on (/mirror on, or the switch on the PC) the answers given on the PC in that chat are also sent
  to the channel.

Confidential chats
  A chat holding health, legal or financial data (engine/security/privacy/sensitive.py) never goes through a channel: no
  dialog is possible there, so its PC turns are not mirrored, a channel message in it is not run, and an answer of a
  channel turn that read such files is not sent; the channel gets a generic notice (no category, no data) instead.

Answers
  Text split under the limit of the channel (formatted where the channel supports it); the cards of the answer
  rendered per channel capability (engine/integrations/channels/cards.py): files sent when the channel supports
  attachments, otherwise text.

Secrets (bot tokens, access tokens) are never written in settings.yaml: they come from an environment variable
or from a protected file (data/secrets, mode 600). The email password stays in CHATBOT_EMAIL_PASSWORD.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from collections import deque
from dataclasses import asdict, fields
from typing import TYPE_CHECKING, Any, Callable

from engine.core.i18n import msg
from engine.integrations.channels.cards import channel_card
from engine.integrations.channels.common import (  # noqa: F401 - re-exported (adapters, tests, callers)
    CHANNEL_NOTE, CHANNEL_TOOL_NAMES, ERROR_BACKOFF_S, MAX_DOWNLOAD_BYTES, MAX_INBOUND_CHARS,
    MAX_LISTED_CHATS, MAX_PAIRING_FAILURES, OWNER_AUTO_TOOLS, PAIRING_ALPHABET, PAIRING_LENGTH, PAIRING_TTL_S,
    TYPING_EVERY_S, ChannelApiError, ChannelState, Inbound, InboundFile, PeerState, ScheduleReminderTool,
    SecretStore, channel_tools, hash_code, normalize_code, split_plain,
)
from engine.integrations.channels.agent_tasks import ChannelTasks
from engine.integrations.channels.approval_relay import ApprovalRelay
from engine.integrations.channels.inbound import ChannelInbound
from engine.integrations.channels.outbound import (  # noqa: F401 - re-exported
    REPLICA_EDIT_EVERY_S, REPLICA_MAX_STEPS, REPLICA_QUESTION_CHARS, ChannelOutbound, event_text, replica_step,
)
from engine.core.service_views import Channels

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner

logger = logging.getLogger(__name__)


class ChannelAdapter(ChannelInbound, ChannelOutbound, ChannelTasks):
    """
    Base class of the channels. An adapter provides: the state class, the credentials check (configure),
    fetch() (one round of polling / websocket events), process_update() (raw event -> Inbound -> accept),
    send_text(), and optionally typing() and send_file(). Agent tasks (agent_tasks.py) and the relay of their
    permission requests to the owner (approval_relay.py) are the common layer's.
    """

    name = "channel"
    label = "Channel"
    state_class: type[ChannelState] = PeerState
    message_limit = 4000
    supports_files = False
    supports_typing = False
    supports_edit = False                         # a sent message can be changed (the live status of the replica)
    max_file_bytes = MAX_DOWNLOAD_BYTES
    relays_approvals = True                       # the owner can answer approvals here (direct chat with the owner)

    def __init__(self, services: Channels, runner: "ChatRunner | None" = None,
                 clock: Callable[[], float] = time.time):
        self._services = services
        self._runner = runner
        self._clock = clock
        self.config = dict(services.settings.integrations.get(self.name) or {})
        self._poller: asyncio.Task | None = None
        self._worker: asyncio.Task | None = None
        self._queue: asyncio.Queue | None = None
        self._recent: deque[float] = deque()
        self._limit_warned_at = 0.0
        self.relay: ApprovalRelay | None = None       # set by the ChannelManager (shared by every channel)
        self.replicating: set[str] = set()            # chats whose running turn is streamed here now (live replica)

    # ------------------------------------------------------------------ #
    # Configuration and state
    # ------------------------------------------------------------------ #

    @property
    def state_key(self) -> str:
        return f"channel_{self.name}"

    @property
    def allowed(self) -> bool:
        """integrations.<channel>.enabled: false removes the feature altogether."""
        return bool(self.config.get("enabled", True))

    def load_state(self) -> ChannelState:
        rows = self._services.database.query("SELECT value FROM meta WHERE key = ?", (self.state_key,))
        data = json.loads(rows[0]["value"]) if rows and rows[0]["value"] else {}
        known = {f.name for f in fields(self.state_class)}
        return self.state_class(**{k: v for k, v in data.items() if k in known})

    def save_state(self, state: ChannelState) -> None:
        with self._services.database.transaction() as conn:
            conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                         (self.state_key, json.dumps(asdict(state))))

    def availability(self) -> tuple[bool, str]:
        """(usable on this computer, reason code when not): e.g. signal-cli not installed."""
        return True, ""

    def configured(self) -> bool:
        """The credentials / settings needed to talk to the service are present."""
        return False

    def setup_info(self, state: ChannelState) -> dict[str, Any]:
        """Extra fields for the settings panel (what is configured, never a secret)."""
        return {}

    def peer_name(self, state: ChannelState) -> str:
        return getattr(state, "peer_name", "")

    def status(self) -> dict[str, Any]:
        state = self.load_state()
        available, reason = self.availability()
        conversation = (self._services.conversations.get_conversation(state.conversation_id)
                        if state.conversation_id else None)
        return {"name": self.name, "label": self.label, "allowed": self.allowed, "available": available,
                "unavailable_reason": reason, "configured": self.configured(), "enabled": state.enabled,
                "running": self.running, "paired": state.paired, "peer_name": self.peer_name(state),
                "paired_at": state.paired_at, "pairing_pending": self.pairing_pending(state),
                "pairing_expires_at": state.pairing_expires_at if self.pairing_pending(state) else None,
                "last_error": state.last_error, "mirror": bool(state.mirror), "follow_pc": bool(state.follow_pc),
                "conversation_id": conversation["id"] if conversation else None,
                "conversation_title": conversation["title"] if conversation else "",
                "supports_files": self.supports_files, "tasks": self.tasks_status(),
                **self.setup_info(state)}

    @property
    def running(self) -> bool:
        return bool(self._poller and not self._poller.done())

    async def configure(self, secret: str | None, options: dict[str, Any]) -> dict:
        """Checks and stores the credentials / options given in the interface. Adapters override it."""
        raise ValueError(msg("This channel cannot be configured here"))

    async def forget(self) -> None:
        """Unpairs and deletes the stored credentials."""
        await self.unpair()

    async def begin_pairing(self, owner_user_id: str | None) -> str:
        """One-time code to send from the owner's account. Starts the polling (only the code is accepted until paired)."""
        if not self.allowed:
            raise ValueError(msg("The {channel} channel is turned off in config/settings.yaml (integrations.{name}.enabled)",
                                 channel=self.label, name=self.name))
        available, _ = self.availability()
        if not available or not self.configured():
            raise ValueError(msg("Configure the {channel} channel first", channel=self.label))
        code = "".join(secrets.choice(PAIRING_ALPHABET) for _ in range(PAIRING_LENGTH))
        state = self.load_state()
        state.owner_user_id = owner_user_id
        state.pairing_hash, state.pairing_expires_at, state.pairing_failures = hash_code(code), self._clock() + PAIRING_TTL_S, 0
        self.clear_peer(state)
        state.paired_at, state.enabled, state.conversation_id = "", True, None
        self.save_state(state)
        await self.start()
        return f"{code[:4]}-{code[4:]}"

    def pairing_pending(self, state: ChannelState) -> bool:
        """The pairing code is still valid, by the same clock that set its expiry (begin_pairing)."""
        return state.pairing_pending_at(self._clock())

    async def set_active(self, on: bool) -> dict:
        """
        Remote control on / off (the R button): pauses or resumes a paired channel without forgetting the pairing.
        Off stops the polling (nothing is read or answered, also after a restart); on discards what was sent
        meanwhile (a command written while it was off never runs later) and tells the paired account.
        """
        state = self.load_state()
        if not on:
            if self.running and state.paired:
                await self._announce(state, msg("CarlEgid remote control is off."))
            state.enabled, state.pairing_hash = False, ""
            self.save_state(state)
            await self.stop()
            return self.status()
        if not self.allowed:
            raise ValueError(msg("The {channel} channel is turned off in config/settings.yaml (integrations.{name}.enabled)",
                                 channel=self.label, name=self.name))
        if not self.availability()[0] or not self.configured():
            raise ValueError(msg("Configure the {channel} channel first", channel=self.label))
        if not state.paired:
            raise ValueError(msg("Pair the {channel} channel first", channel=self.label))
        if not self.running:
            await self.discard_backlog(state)
        state.enabled, state.last_error = True, ""
        self.save_state(state)
        await self.start()
        await self._announce(state, msg("CarlEgid remote control is on."))
        return self.status()

    async def discard_backlog(self, state: ChannelState) -> None:
        """Skips the messages that arrived while the channel was off (adapters with a server-side queue override it)."""

    async def _announce(self, state: ChannelState, text: str) -> None:
        try:
            await self.send(self.address(state), text)
        except Exception as exc:                      # a notice that does not arrive never blocks the switch
            logger.warning("%s channel: notice not sent: %s", self.label, exc)

    async def unpair(self) -> None:
        await self.stop()
        state = self.load_state()
        self.clear_peer(state)
        state.enabled, state.pairing_hash, state.paired_at, state.conversation_id = False, "", "", None
        self.save_state(state)

    # Who the paired account is (the Telegram state keeps its own field names)
    def clear_peer(self, state: ChannelState) -> None:
        state.peer_id, state.address, state.peer_name = None, None, ""

    def bind_peer(self, state: ChannelState, inbound: Inbound) -> None:
        state.peer_id, state.address, state.peer_name = inbound.sender_id, inbound.address, inbound.sender_name

    def is_owner(self, inbound: Inbound, state: ChannelState) -> bool:
        return inbound.sender_id == state.peer_id and inbound.address == state.address

    def address(self, state: ChannelState) -> Any:
        return state.address

    def approval_relay(self) -> ApprovalRelay:
        """The engine's relay (one for every channel); a channel used alone gets its own."""
        if self.relay is None:
            self.relay = ApprovalRelay(self._services, lambda: [self])
        return self.relay

    # ------------------------------------------------------------------ #
    # Binding to a chat of CarlEgid (shared with the PC)
    # ------------------------------------------------------------------ #

    def bind_conversation(self, conversation_id: str | None, mirror: bool | None = None) -> dict:
        """The channel continues this chat (None: a new chat at the next message); optionally sets mirroring."""
        state = self.load_state()
        if conversation_id is not None:
            conversation = self._services.conversations.get_conversation(conversation_id)
            if not conversation or not self._services.conversations.belongs_to(conversation, state.owner_user_id):
                raise ValueError(msg("This chat does not belong to the account paired with {channel}", channel=self.label))
        state.conversation_id = conversation_id
        if mirror is not None:
            state.mirror = bool(mirror)
        self.save_state(state)
        return self.status()

    def set_mirror(self, mirror: bool) -> dict:
        state = self.load_state()
        state.mirror = bool(mirror)
        self.save_state(state)
        return self.status()

    # ------------------------------------------------------------------ #
    # Life cycle
    # ------------------------------------------------------------------ #

    async def start_if_configured(self) -> None:
        state = self.load_state()
        if self.allowed and state.enabled and self.configured() and self.availability()[0] \
                and (state.paired or self.pairing_pending(state)):
            await self.start()

    async def open(self) -> None:
        """Creates the client of the service (called by start)."""

    async def close(self) -> None:
        """Closes the client of the service (called by stop)."""

    async def start(self) -> None:
        if self.running:
            return
        await self.open()
        self._queue = asyncio.Queue()
        self._poller = asyncio.create_task(self._poll_loop())
        self._worker = asyncio.create_task(self._work_loop())

    async def stop(self) -> None:
        await self.stop_tasks()
        tasks = [t for t in (self._poller, self._worker) if t and not t.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=10)
        self._poller = self._worker = None
        await self.close()

    def backoff_steps(self) -> tuple:
        return ERROR_BACKOFF_S

    async def fetch(self, state: ChannelState) -> list:
        """One round of polling: the raw updates (blocks until something arrives or the poll times out)."""
        raise NotImplementedError

    async def process_update(self, update: Any) -> None:
        """A raw update of the service: advances the cursor and calls accept() for a message."""
        raise NotImplementedError

    async def _poll_loop(self) -> None:
        failures = 0
        while True:
            try:
                state = self.load_state()
                if not state.enabled or not (state.paired or self.pairing_pending(state)):
                    logger.info("%s channel: not paired and no pairing in progress, polling stopped", self.label)
                    return
                updates = await self.fetch(state)
                failures = 0
                if state.last_error:                 # working again: the R button and the settings stop showing it
                    self._clear_error()
            except asyncio.CancelledError:
                raise
            except ChannelApiError as exc:
                self._record_error(exc.description)
                if exc.fatal or exc.status_code == 401:
                    logger.warning("%s channel: the credentials were rejected, polling stopped", self.label)
                    return
                steps = self.backoff_steps()
                await asyncio.sleep(steps[min(failures, len(steps) - 1)])
                failures += 1
                continue
            except Exception as exc:         # network, decoding, state file...: the poller must survive anything
                logger.exception("%s channel: polling failed", self.label)
                try:
                    self._record_error(f"{type(exc).__name__}: {exc}")
                except Exception:
                    pass
                steps = self.backoff_steps()
                await asyncio.sleep(steps[min(failures, len(steps) - 1)])
                failures += 1
                continue
            for update in updates:
                try:
                    await self.process_update(update)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("%s channel: update not processed", self.label)

    def _clear_error(self) -> None:
        state = self.load_state()
        state.last_error = ""
        self.save_state(state)

    def _record_error(self, text: str) -> None:
        logger.warning("%s channel: %s", self.label, text)
        state = self.load_state()
        state.last_error = text[:300]
        self.save_state(state)

    async def _work_loop(self) -> None:
        while True:
            message = await self._queue.get()
            try:
                await self.handle_queued(message)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("%s channel: message not handled", self.label)

    async def handle_queued(self, message: Any) -> None:
        await self.handle_inbound(message)


def channel_card_for(adapter: ChannelAdapter) -> dict:
    return channel_card(adapter.name, adapter.label)
