"""
Agent tasks started from a remote channel (a mixin of ChannelAdapter, engine/integrations/channels/base.py).

What starts a task
  integrations.<channel>.tasks.enabled (off by default for the chat channels; the owner turns it on). A message of an
  ALLOW-LISTED sender (the paired owner, plus tasks.allowed_senders) that names CarlEgid ("@carlegid <task>",
  tasks.mention) or that is written in a dedicated address (tasks.dedicated, "*" = every address the channel reads).
  Anybody else gets no answer at all, as everywhere in the channels; nothing listens to the Internet (the adapters
  only poll or open their own outgoing connections).

How it runs
  A turn of the real ChatRunner in the channel's task chat (state.task_conversation_id, created in tasks.project_id
  with tasks.folder as its code folder), as the owner's account, in tasks.permission_mode: plan (read-only, the
  default), ask or accept_edits; never full. tasks.permission_rules ({allow, deny, ask}) travel as the request's
  permission rules (engine/security/permissions/request_rules.py), so they only narrow or allow within the policy.
  Only a channel paired with the owner (the guest or an admin account) can start one: a network user never gets
  computer access. The turn is unattended (nobody at the window): every permission request goes to the owner
  (approval_relay.py), never approved by itself.

What comes back
  An acknowledgement, the progress (one status message edited where the channel can, else a short message at most
  every tasks.progress_every_s), the final report shortened under tasks.report_max_chars, the answer's files as
  attachments where the channel supports them, and the branch / pull-request link when the task changed code
  (task_report.py; opening the pull request stays the owner's click). Tasks of one channel run one at a time.
  Telegram with attentive_notices (task_notices(), telegram_notices.py): a silent start, no progress, ONE message at
  the end (time, report, changes, topic link, a Continue button), held for a digest during its quiet hours.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.core import stream_events
from engine.core.i18n import msg
from engine.integrations.channels.common import MAX_INBOUND_CHARS, ChannelState, Inbound
from engine.integrations.channels.outbound import replica_step
from engine.integrations.channels.task_report import TaskProgress, change_summary, shorten_report
from engine.security.permissions.permission_modes import ACCEPT_EDITS, ASK, PLAN, normalise
from engine.security.privacy.sensitive import withheld_notice

logger = logging.getLogger(__name__)

TASK_MODES = (PLAN, ASK, ACCEPT_EDITS)            # what the owner may grant to remote tasks (never full)
DEFAULT_MENTION = "@carlegid"
TASK_NOTE = ("[Task sent from {channel} by {sender}: nobody is at the computer. Work in the project as asked; "
             "actions that need a permission wait for the owner's approval. End with a short report.]\n\n")
MAX_QUEUED_TASKS = 5


# --------------------------------------------------------------------------- #
# Settings of the tasks of one channel (integrations.<channel>.tasks)
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class TaskSettings:
    enabled: bool = False
    mention: str = DEFAULT_MENTION
    dedicated: tuple[str, ...] = ()               # addresses where every message is a task ("*" = all of them)
    allowed_senders: tuple[str, ...] = ()         # besides the paired owner
    project_id: str = ""
    folder: str = ""
    permission_mode: str = PLAN
    permission_rules: dict | None = None
    approval_channel: str = ""                    # where approvals are asked ("" = this channel, else the first paired)
    approval_timeout_s: float = 600.0
    progress_every_s: float = 60.0
    report_max_chars: int = 3000
    model: str = ""
    problems: tuple[str, ...] = field(default=(), compare=False)


def _strings(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        value = [part for part in re.split(r"[,\s]+", value) if part]
    return tuple(str(item).strip() for item in value or () if str(item).strip()) if isinstance(value, (list, tuple, str)) else ()


def task_settings(raw: Any, defaults: dict | None = None) -> TaskSettings:
    """integrations.<channel>.tasks read leniently: a mode the owner cannot grant remotely reads as plan."""
    values = {**(defaults or {}), **(raw if isinstance(raw, dict) else {})}
    problems = []
    mode = normalise(values.get("permission_mode")) or PLAN
    if mode not in TASK_MODES:
        problems.append(f"permission_mode {mode} is never granted to remote tasks: plan used")
        mode = PLAN
    rules = values.get("permission_rules")
    rules = {effect: [str(rule) for rule in rules.get(effect) or [] if str(rule).strip()]
             for effect in ("allow", "deny", "ask")} if isinstance(rules, dict) else None

    def number(key: str, default: float, low: float) -> float:
        try:
            return max(low, float(values.get(key, default)))
        except (TypeError, ValueError):
            return default

    return TaskSettings(
        enabled=bool(values.get("enabled", False)), mention=str(values.get("mention") or DEFAULT_MENTION).strip(),
        dedicated=_strings(values.get("dedicated")), allowed_senders=_strings(values.get("allowed_senders")),
        project_id=str(values.get("project_id") or ""), folder=str(values.get("folder") or ""),
        permission_mode=mode, permission_rules=rules if rules and any(rules.values()) else None,
        approval_channel=str(values.get("approval_channel") or ""),
        approval_timeout_s=number("approval_timeout_s", 600.0, 0.01),
        progress_every_s=number("progress_every_s", 60.0, 0.0),
        report_max_chars=int(number("report_max_chars", 3000, 200)), model=str(values.get("model") or ""),
        problems=tuple(problems))


def mentioned_task(text: str, mention: str) -> str | None:
    """The task of a message that names CarlEgid (the mention removed), None when it does not name it."""
    if not mention:
        return None
    pattern = re.compile(rf"(?<![\w@.]){re.escape(mention)}(?!\w)[,:;]?", re.IGNORECASE)
    if not pattern.search(text or ""):
        return None
    return re.sub(r"\s{2,}", " ", pattern.sub(" ", text)).strip(" \t\n,:;-")


@dataclass
class TaskJob:
    inbound: Inbound
    text: str
    queued_at: float = field(default_factory=time.monotonic)


# --------------------------------------------------------------------------- #
# The mixin: matching, the queue, the run
# --------------------------------------------------------------------------- #

class ChannelTasks:
    task_defaults: dict = {}                       # per adapter: defaults under integrations.<channel>.tasks
    _task_queue: asyncio.Queue | None = None
    _task_worker: asyncio.Task | None = None

    def tasks(self) -> TaskSettings:
        return task_settings(self.config.get("tasks"), self.task_defaults)

    def tasks_status(self) -> dict[str, Any]:
        """The task settings the settings panel shows (never a secret)."""
        settings = self.tasks()
        return {"enabled": settings.enabled, "mode": settings.permission_mode, "mention": settings.mention,
                "project_id": settings.project_id, "folder": settings.folder,
                "allowed_senders": len(settings.allowed_senders), "approval_channel": settings.approval_channel}

    def owner_sender(self, state: ChannelState) -> str | None:
        """The paired account's id on the service (allow-listed for tasks)."""
        value = getattr(state, "peer_id", None)
        return None if value is None else str(value)

    def sender_allowed(self, inbound: Inbound, state: ChannelState, settings: TaskSettings) -> bool:
        if not state.paired:
            return False
        allowed = set(settings.allowed_senders)
        owner = self.owner_sender(state)
        if owner is not None:
            allowed.add(owner)
        return str(inbound.sender_id) in allowed

    def match_task(self, inbound: Inbound, state: ChannelState) -> str | None:
        """The task text of an allow-listed sender's message, None when the message is not a task."""
        settings = self.tasks()
        if not settings.enabled or inbound.from_bot:
            return None
        text = (inbound.text or "").strip()[:MAX_INBOUND_CHARS]
        task = mentioned_task(text, settings.mention)
        if task is None and ("*" in settings.dedicated or str(inbound.address) in settings.dedicated) \
                and not text.startswith("/"):
            task = text
        if not task or not self.sender_allowed(inbound, state, settings):
            return None
        return task

    async def submit_task(self, inbound: Inbound, text: str) -> None:
        if self._rate_limited():                     # the channel's max_messages_per_minute, as for its chat
            return
        if self._task_queue is None:
            self._task_queue = asyncio.Queue()
        if self._task_worker is None or self._task_worker.done():
            self._task_worker = asyncio.get_running_loop().create_task(self._task_loop())
        waiting = self._task_queue.qsize()
        if waiting >= MAX_QUEUED_TASKS:
            await self.send(inbound.address, msg("Too many tasks waiting: try again when the current ones are done."))
            return
        if waiting or getattr(self, "_task_running", False):
            await self.send(inbound.address, msg("Task queued: {count} ahead of it.", count=waiting + 1))
        self._task_queue.put_nowait(TaskJob(inbound, text))

    async def _task_loop(self) -> None:
        while True:
            job = await self._task_queue.get()
            self._task_running = True
            try:
                await self.run_task(job)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("%s channel: task not run", self.label)
                try:
                    await self.send(job.inbound.address, msg("The task stopped with an internal error: see CarlEgid."))
                except Exception:
                    pass
            finally:
                self._task_running = False

    async def stop_tasks(self) -> None:
        worker, self._task_worker = self._task_worker, None
        if worker is not None and not worker.done():
            worker.cancel()
            await asyncio.wait([worker], timeout=10)
        self._task_queue = None

    def task_conversation(self, state: ChannelState, settings: TaskSettings) -> str:
        """The chat the tasks of this channel run in (created in the configured project / folder)."""
        conversations = self._services.conversations
        existing = conversations.get_conversation(state.task_conversation_id) if state.task_conversation_id else None
        if existing and conversations.belongs_to(existing, state.owner_user_id):
            return existing["id"]
        project_id = settings.project_id or None
        if project_id and not self._services.projects.get(project_id):
            logger.warning("%s channel: task project %s not found, chat created without it", self.label, project_id)
            project_id = None
        created = conversations.create_conversation(title=str(msg("Tasks from {channel}", channel=self.label)),
                                                    user_id=state.owner_user_id, project_id=project_id)
        if settings.folder and Path(settings.folder).expanduser().is_dir():
            conversations.update_conversation(created["id"], code_folder=str(Path(settings.folder).expanduser()))
        state.task_conversation_id = created["id"]
        self.save_state(state)
        return created["id"]

    async def task_address(self, state: ChannelState, conversation_id: str, asked: Any) -> Any:
        """Where a task's messages go: where it was asked (Telegram with topics: its task chat's topic)."""
        return asked

    def task_notices(self) -> Any:
        """Telegram with attentive_notices: a quiet start, no progress, one notice at the end, quiet hours (None: as
        today, every channel)."""
        return None

    def task_folder(self, conversation_id: str) -> Path | None:
        conversation = self._services.conversations.get_conversation(conversation_id) or {}
        folder = conversation.get("code_folder")
        if not folder and conversation.get("project_id"):
            project = self._services.projects.get(conversation["project_id"])
            folder = project.get("folder") if project else None
        path = Path(folder) if folder else None
        return path if path is not None and path.is_dir() else None

    def _with_ai_notice(self, address: str, inbound: Inbound, state: ChannelState, report: str) -> str:
        """LC-2 (EU AI Act art. 50(1)): a report others can read (a shared thread or group, or a task asked by an
        allow-listed sender who is not the owner) starts with the AI notice, once per thread, under the same switch
        as the other channels (server.network_ai_disclosure). Remembered in memory: after a restart it may be said
        once more, never missed."""
        from engine.security.auth import ai_disclosure

        shared = not inbound.direct or str(inbound.sender_id) != str(self.owner_sender(state))
        told = self.__dict__.setdefault("_ai_notice_told", set())
        if not shared or address in told or not ai_disclosure.enabled(getattr(self._services, "settings", None)):
            return report
        told.add(address)
        return f"{ai_disclosure.notice_text(inbound.language)}\n\n{report}"

    async def run_task(self, job: TaskJob) -> None:
        """One task: the turn, its progress, the permission relay, the report and the files."""
        from engine.agents.chat.runner import ChatAccessError, ChatTurnRequest
        from engine.security.auth import access_policy

        address, inbound = job.inbound.address, job.inbound
        if self._runner is None:
            await self.send(address, msg("CarlEgid is not ready yet: try again in a moment."))
            return
        state, settings = self.load_state(), self.tasks()
        owner = self._services.users.get(state.owner_user_id) if state.owner_user_id else None
        if (state.owner_user_id and owner is None) or not access_policy.user_is_owner(owner):
            await self.send(address, msg("Agent tasks run only on a channel paired with the owner of CarlEgid."))
            return
        conversation_id = self.task_conversation(state, settings)
        if self._confidential(conversation_id):
            await self.send(address, withheld_notice())
            return
        sender = inbound.sender_name or str(inbound.sender_id)
        request = ChatTurnRequest(
            conversation_id=conversation_id, message=TASK_NOTE.format(channel=self.label, sender=sender) + job.text,
            model=settings.model or str(self.config.get("model") or "auto"), user_id=state.owner_user_id,
            user_display_name=owner["display_name"] if owner else None, computer_access=True, full_access=False,
            restricted=False, permission_mode=settings.permission_mode, permission_rules=settings.permission_rules,
            autonomous=True, remote=True, channel=self.name, language=inbound.language)
        try:
            self._runner.validate(request)
        except ChatAccessError as exc:
            await self.send(address, exc.message)
            return
        notices = self.task_notices()
        started = time.monotonic()
        conversation = self._services.conversations.get_conversation(conversation_id) or {}
        with notices.quiet() if notices is not None else contextlib.nullcontext():     # a start makes no sound
            address = await self.task_address(state, conversation_id, address)   # Telegram with topics: its own topic
            await self.send(address, msg("🛠 Task started in \"{title}\" (mode: {mode}). I will post the progress here.",
                                         title=conversation.get("title") or self.label, mode=settings.permission_mode))
        relay = self.approval_relay()
        from engine.agents.prompts.identity import assistant_name

        progress = (TaskProgress(self, address, settings.progress_every_s, inbound.language, assistant_name())
                    if notices is None else notices.progress())
        before = len(self._services.conversations.list_messages(conversation_id))
        answer, error = "", ""
        try:
            async for sse in self._runner.stream_turn(request):
                event = stream_events.from_sse(sse)
                kind = event.get("type")
                if kind == "tool_call":
                    await progress.step(replica_step(str(event.get("name") or ""), event.get("arguments")))
                elif kind == "status":
                    progress.current(str(event.get("text") or ""))
                elif kind == "permission_request":
                    await relay.ask(self, address, conversation_id, event, sender, settings)
                elif kind == "permission_resolved":
                    relay.resolved(str(event.get("request_id") or ""))
                elif kind == "message_start":
                    answer = ""
                elif kind == "token":
                    answer += event.get("text", "")
                elif kind == "error":
                    error = str(event.get("text") or "")
        finally:
            relay.end_conversation(conversation_id)
        await progress.finish(ok=not error or bool(answer.strip()))
        if self._confidential(conversation_id):
            await self.send(address, withheld_notice())
            return
        title = conversation.get("title") or self.label
        report = shorten_report(answer.strip() or error or msg("(no answer)"), settings.report_max_chars, title)
        if notices is not None:                          # one message: result, time, changes, topic, next step
            changes = await asyncio.to_thread(change_summary, self.task_folder(conversation_id))
            report = notices.compose(address, report, changes, not error or bool(answer.strip()), time.monotonic() - started)
            await notices.finished(address, self._with_ai_notice(address, inbound, state, report),
                                   self._answer_attachments(conversation_id, before))
            return
        report = self._with_ai_notice(address, inbound, state, report)
        await self.deliver(address, report, self._answer_attachments(conversation_id, before), report=True)
        changes = await asyncio.to_thread(change_summary, self.task_folder(conversation_id))
        if changes:
            await self.send(address, changes)
