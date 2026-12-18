"""
A chat that needs the person tells them outside the page (like Claude Code's notifications): three moments,

  permission        the turn asks a permission (a permission_request event of the turn)
  question          the turn asks the person a question (an ask_user result: the turn waits for the answer)
  background_done   a turn woken by a finished background task ended (engine/agents/chat/background_wake.py)
  away_held         a turn held questions or actions for the user's return (SG-9, engine/agents/away/turn.py): one
                    notice for them all at the end of the turn (a held question is no "question" moment)

Two channels:
  - the bell and the push notifications (scheduler.tasks.notify: every notification also goes to the subscribed
    devices, engine/integrations/push_notifications.py), only when nobody is watching the turn (no listener of its
    stream, or a turn the engine itself started: a background or chat-message wake), never for a temporary chat;
  - the person's own command, agent.notify_command (empty by default), for every moment of the owner's chats: run
    through the runner of the project hooks (engine/coding/workspace/project_hooks.py run_process +
    sandboxed_shell_argv) with CARLEGID_EVENT, CARLEGID_CHAT and CARLEGID_TITLE in its environment. The command line
    is the setting's text only: the chat's title (written by the model) is never put into it, so it cannot inject
    anything; secret-looking variables are left out of its environment, the desktop session's bus is kept (a
    desktop notification needs it).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from engine.agents.chat.chat_links import chat_title
from engine.core.background_tasks import background
from engine.core.i18n import msg
from engine.core.service_views import ChatAgenda

if TYPE_CHECKING:
    from engine.core.stream_events import StreamEvent

logger = logging.getLogger(__name__)

PERMISSION, QUESTION, BACKGROUND_DONE, AWAY_HELD = "permission", "question", "background_done", "away_held"
NOTIFY_TIMEOUT_S = 15
BODY_CHARS = 300
TITLE_CHARS = 200
DESKTOP_SESSION = {"DBUS_SESSION_BUS_ADDRESS"}     # kept for the command, though it looks like a secret


# --------------------------------------------------------------------------- #
# The person's notify command
# --------------------------------------------------------------------------- #

def command_environment(base: dict[str, str] | None = None) -> dict[str, str]:
    """The engine's environment without the secret-looking variables (the desktop session's bus kept)."""
    from engine.sandbox.core import SECRET_ENV

    env = dict(os.environ if base is None else base)
    return {name: value for name, value in env.items() if name in DESKTOP_SESSION or not SECRET_ENV.search(name)}


def command_variables(event: str, conversation_id: str, title: str) -> dict[str, str]:
    return {"CARLEGID_EVENT": event, "CARLEGID_CHAT": conversation_id, "CARLEGID_TITLE": (title or "")[:TITLE_CHARS]}


async def run_notify_command(command: str, event: str, conversation_id: str, title: str, cwd: Path) -> tuple[int, str]:
    """The command line exactly as the settings give it; what it acts on only in its environment."""
    from engine.core.platform.os_support import sandboxed_shell_argv
    from engine.tools.code.execution import run_process

    cwd.mkdir(parents=True, exist_ok=True)
    return await run_process(sandboxed_shell_argv([], command), cwd, NOTIFY_TIMEOUT_S, base_env=command_environment(),
                             extra_env=command_variables(event, conversation_id, title))


# --------------------------------------------------------------------------- #
# The notifier
# --------------------------------------------------------------------------- #

class AttentionNotifier:
    def __init__(self, services: ChatAgenda):
        self._services = services

    def wrap(self, conversation_id: str, request: Any, broadcast: Any,
             emit: Callable[["StreamEvent"], Awaitable[None]]) -> Callable[["StreamEvent"], Awaitable[None]]:
        """The emit of a turn, watching for the moments the turn waits for the person."""
        async def watched(event: "StreamEvent") -> None:
            await emit(event)
            if event.type in ("permission_request", "tool_result"):
                try:
                    self._observe(conversation_id, request, broadcast, event)
                except Exception as exc:                # a notice never breaks the turn
                    logger.warning("Attention notice not sent: %s", exc)
        return watched

    def _observe(self, conversation_id: str, request: Any, broadcast: Any, event: "StreamEvent") -> None:
        data = event.data or {}
        if event.type == "permission_request":
            moment, body = PERMISSION, str(data.get("summary") or data.get("tool") or "")
        elif data.get("name") == "ask_user" and data.get("ok", True):
            from engine.agents.away.turn import is_away
            if is_away(self._services, conversation_id):     # held for the return: told once, at the turn's end
                return
            moment, body = QUESTION, str(data.get("output") or "")
        else:
            return
        woken = bool(getattr(request, "background_task", None) or getattr(request, "chat_message", None))
        unattended = woken or getattr(broadcast, "subscriber_count", 0) == 0
        self.needs_user(moment, conversation_id, getattr(request, "user_id", None), body, unattended=unattended,
                        restricted=bool(getattr(request, "restricted", False)),
                        temporary=bool(getattr(request, "temporary", False)))

    def background_turn_done(self, conversation_id: str) -> None:
        """A turn woken by a background task ended: nobody was watching it."""
        conversation = self._services.conversations.get_conversation(conversation_id)
        if conversation is None:
            return
        messages = self._services.conversations.list_messages(conversation_id)
        last = next((m for m in reversed(messages) if m["role"] == "assistant" and m.get("content")), None)
        if last is None:
            return
        self.needs_user(BACKGROUND_DONE, conversation_id, conversation.get("user_id"), str(last["content"]),
                        unattended=True, restricted=not self._owner_chat(conversation))

    def _owner_chat(self, conversation: dict) -> bool:
        users = getattr(self._services, "users", None)
        user_id = conversation.get("user_id")
        if not user_id or users is None:
            return True                                  # the guest is the owner
        from engine.security.auth.access_policy import user_is_owner
        try:
            return user_is_owner(users.get(user_id))
        except Exception:
            return False

    def needs_user(self, moment: str, conversation_id: str, user_id: str | None, body: str, *, unattended: bool,
                   restricted: bool = False, temporary: bool = False) -> None:
        conversation = self._services.conversations.get_conversation(conversation_id)
        if conversation is None or temporary or conversation.get("temporary"):
            return
        title = chat_title(conversation)
        scheduler = getattr(self._services, "scheduler", None)
        if unattended and scheduler is not None:
            heading = {PERMISSION: msg("🔐 Permission needed: {title}", title=title),
                       QUESTION: msg("❓ A question for you: {title}", title=title),
                       BACKGROUND_DONE: msg("⚙️ Background work done: {title}", title=title),
                       AWAY_HELD: msg("⏸️ Waiting for your return: {title}", title=title)}[moment]
            try:
                scheduler.tasks.notify(user_id, heading, body[:BODY_CHARS], conversation_id)
            except Exception as exc:
                logger.warning("Attention notification not saved: %s", exc)
        command = str(getattr(self._services.settings.agent, "notify_command", "") or "").strip()
        if command and not restricted:
            background.spawn(self._run(command, moment, conversation_id, title), name="notify-command")

    async def _run(self, command: str, moment: str, conversation_id: str, title: str) -> None:
        cwd = Path(self._services.settings.paths.data_dir) / "notify"
        try:
            code, output = await run_notify_command(command, moment, conversation_id, title, cwd)
        except Exception as exc:
            logger.warning("agent.notify_command could not run: %s", exc)
            return
        if code != 0:
            logger.warning("agent.notify_command exited with code %s: %s", code, output[-300:])
