"""
Finished sub-agent runs kept on disk, so delegate_task(continue='<run>') continues ANY finished run of the same chat
in a later turn (agent.delegation_resume; within the turn the live run is used, delegation/turn.py keep_run).

  <workspace>/<chat>/.subagents/runs/<run>.json   agent, kind, label, model, the run's fixed system prompt and turn
                                                  note, its first message (the brief), its messages, its tool names
                                                  and the definitions it sent, think / coding / options, step
                                                  budget, when it was saved; a fork (fork.py) also its parent's
                                                  request, the prefix of every request it makes; inbox: the
                                                  messages sent to it while it worked, with sent_at / delivered_at
                                                  (delegation/inbox.py; an older reader ignores the field)
  save(services, chat, run)    after every run and every continuation (the live loop's state; atomic replace); a
                               record over agent.delegation_resume_max_kb is not kept, a chat keeps the newest
                               agent.delegation_resume_max_runs, a record older than
                               agent.delegation_resume_max_age_hours is dropped when met
  load / resumable / run_ids   one record, the resumable runs of a chat (newest first), the ids taken (new runs never
                               reuse one)
  restore(record, context)     a new AgentLoop on the saved state: the same system prompt, turn note, first message,
                               messages and tool definitions in the same order, so the continuation's first request
                               extends the run's last one (prefix cache); a tool gone since is left out, a model gone
                               refuses the restore

Nothing here reaches a prompt by itself; with agent.delegation_resume off nothing is written.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.agents.delegation.background import runs_folder
from engine.agents.delegation.turn import KeptRun
from engine.core.service_views import SettingsView, TurnServices

logger = logging.getLogger(__name__)

VERSION = 1
SUFFIX = ".json"


# --------------------------------------------------------------------------- #
# The record and its bounds
# --------------------------------------------------------------------------- #

@dataclass
class RunRecord:
    run_id: str
    agent: str
    kind: str = "specialist"
    label: str = ""
    model: str = ""
    system: str = ""
    turn_note: str = ""
    task: str = ""
    messages: list[dict] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    think: bool = False
    coding: bool = False
    options: dict = field(default_factory=dict)
    max_steps: int = 0
    saved: float = 0.0
    schemas: list[dict] = field(default_factory=list)   # the tool definitions as the run sent them
    prefix: list[dict] = field(default_factory=list)    # a fork: its parent's request (fork.py ForkTranscript)
    inbox: list[dict] = field(default_factory=list)     # messages sent to it while it worked (delegation/inbox.py)

    def age_hours(self) -> float:
        return max(0.0, time.time() - self.saved) / 3600


def _limits(services: SettingsView) -> tuple[float, int, int]:
    """(max age in hours, max runs per chat, max size in bytes) of agent.delegation_resume_*."""
    agent = services.settings.agent
    return (float(getattr(agent, "delegation_resume_max_age_hours", 24) or 0),
            max(1, int(getattr(agent, "delegation_resume_max_runs", 8) or 1)),
            max(1, int(getattr(agent, "delegation_resume_max_kb", 512) or 1)) * 1024)


def _path(services: SettingsView, conversation_id: str, run_id: str) -> Path | None:
    folder = runs_folder(services, conversation_id)
    if folder is None or not run_id or "/" in run_id or "\\" in run_id or run_id.startswith("."):
        return None
    return folder / f"{run_id}{SUFFIX}"


# --------------------------------------------------------------------------- #
# Saving and reading
# --------------------------------------------------------------------------- #

def record_of(run: KeptRun) -> RunRecord | None:
    """The state of a live run (None when its transcript is not one this module can restore)."""
    loop = run.loop
    transcript = getattr(loop, "_transcript", None)
    if not hasattr(transcript, "_task") or not hasattr(transcript, "_messages"):
        return None
    config = loop._config
    cache = getattr(loop, "_schema_cache", None)
    schemas = list(cache[1]) if cache and tuple(cache[0]) == tuple(loop._tools) else []
    return RunRecord(run.run_id, run.agent, kind=run.kind, label=str(config.agent_label or run.agent),
                     model=config.model.name, system=loop._stable_prompt or "", turn_note=loop._turn_note or "",
                     task=transcript._task, messages=list(transcript._messages), tools=list(loop._tools),
                     think=bool(config.think), coding=bool(config.coding), options=dict(config.options or {}),
                     max_steps=int(run.max_steps or config.max_steps or 0), saved=time.time(), schemas=schemas,
                     prefix=list(getattr(transcript, "_prefix", None) or []),
                     inbox=[dict(item) for item in getattr(loop, "inbox_log", None) or []])


def save(services: SettingsView, conversation_id: str, run: KeptRun) -> Path | None:
    """Keeps the run for a later turn (never raises); the path, or None when it was not kept."""
    try:
        record = record_of(run)
        path = _path(services, conversation_id, run.run_id)
        if record is None or path is None:
            return None
        text = json.dumps({"version": VERSION, **record.__dict__}, ensure_ascii=False, default=str)
        _, _, max_bytes = _limits(services)
        if len(text.encode("utf-8")) > max_bytes:
            logger.info("Run %s not kept for later turns: %d KB over agent.delegation_resume_max_kb", run.run_id,
                        len(text) // 1024)
            path.unlink(missing_ok=True)                 # an older, smaller state of it would be stale
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(path)
        _prune(services, conversation_id)
        return path
    except Exception as exc:                              # a help: never a reason to fail the delegation
        logger.warning("Run %s not kept for later turns: %s", run.run_id, exc)
        return None


def _read(path: Path) -> RunRecord | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        data.pop("version", None)
        return RunRecord(**{key: value for key, value in data.items() if key in RunRecord.__dataclass_fields__})
    except (OSError, ValueError, TypeError) as exc:
        logger.debug("Run record %s not readable: %s", path, exc)
        return None


def _records(services: SettingsView, conversation_id: str) -> list[tuple[Path, RunRecord]]:
    """The chat's records, newest first; expired ones are deleted on the way."""
    folder = runs_folder(services, conversation_id)
    if folder is None or not folder.is_dir():
        return []
    max_age, _, _ = _limits(services)
    found = []
    for path in folder.glob(f"*{SUFFIX}"):
        record = _read(path)
        if record is None or (max_age and record.age_hours() > max_age):
            path.unlink(missing_ok=True)
            continue
        found.append((path, record))
    return sorted(found, key=lambda item: item[1].saved, reverse=True)


def _prune(services: SettingsView, conversation_id: str) -> None:
    _, max_runs, _ = _limits(services)
    for path, _ in _records(services, conversation_id)[max_runs:]:
        path.unlink(missing_ok=True)


def load(services: SettingsView, conversation_id: str, run_id: str) -> RunRecord | None:
    path = _path(services, conversation_id, str(run_id or "").strip())
    if path is None or not path.is_file():
        return None
    record = _read(path)
    max_age, _, _ = _limits(services)
    if record is None or (max_age and record.age_hours() > max_age):
        path.unlink(missing_ok=True)
        return None
    return record


def resumable(services: SettingsView, conversation_id: str) -> list[RunRecord]:
    return [record for _, record in _records(services, conversation_id)]


def run_ids(services: SettingsView, conversation_id: str) -> set[str]:
    """Ids already used in the chat (kept runs and background reports): a new run takes another one."""
    folder = runs_folder(services, conversation_id)
    if folder is None or not folder.is_dir():
        return set()
    return {path.stem for path in folder.iterdir() if path.suffix in (SUFFIX, ".md")}


def listing(records: list[RunRecord]) -> str:
    """'researcher-1 (researcher, 2 h ago), coder-2 (coder, 5 min ago)' or 'none'."""
    def age(record: RunRecord) -> str:
        hours = record.age_hours()
        return f"{round(hours)} h ago" if hours >= 1 else f"{max(1, round(hours * 60))} min ago"
    return ", ".join(f"{record.run_id} ({record.agent}, {age(record)})" for record in records) or "none"


# --------------------------------------------------------------------------- #
# Restoring a run in a later turn
# --------------------------------------------------------------------------- #

async def restore(record: RunRecord, context: Any) -> KeptRun | None:
    """A live run rebuilt from its record (None: its model is gone or cannot call tools)."""
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.prompts.prompts import PromptParts
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.tools.framework.base import ToolContext

    services: TurnServices = context.services
    model = await services.models.get(record.model)
    if model is None or not model.has_tools:
        return None
    own: dict[str, Any] = {}
    domain = None
    if record.kind == "domain":                           # the tools that exist only in this agent's runs
        from engine.domains.framework.registry import domain_run
        domain = domain_run(record.agent, context)
        own = {tool.name: tool for tool in (domain.extra_tools if domain is not None else [])}
    shared = {tool.name: tool for tool in services.tools.select(
        [name for name in record.tools if name not in own], computer_access=context.computer_access)}
    tools = [own.get(name) or shared.get(name) for name in record.tools]
    sub_context = ToolContext(
        conversation_id=context.conversation_id, model_name=model.name, services=services, emit=context.emit,
        computer_access=context.computer_access, agent_label=record.label or record.agent,
        user_updates=context.user_updates, user_id=context.user_id, restricted=context.restricted,
        project_root=context.project_root, plan_mode=context.plan_mode,
        extra_roots=tuple(getattr(context, "extra_roots", None) or ()))
    sub_context.effort = getattr(context, "effort", "normal")
    if domain is not None:
        sub_context.interactive = bool(getattr(context, "interactive", False))
        sub_context.language = getattr(context, "language", "")
        sub_context.delegation_helpers = domain.helpers
    sub_context.delegation = getattr(context, "delegation", None)
    sub_context.delegation_depth = int(getattr(context, "delegation_depth", 0) or 0) + 1
    from engine.agents.delegation.authority import inherit
    inherit(context, sub_context)                        # never broader than its parent; unattended asks nobody
    window = services.context_builder.context_window(model)
    if record.prefix:                                     # a fork: its parent's request stays its prefix
        from engine.agents.delegation.fork import ForkTranscript
        transcript = ForkTranscript(record.prefix, record.task, record.messages, window)
    else:
        transcript = EphemeralTranscript(record.task, window)
        transcript._messages = list(record.messages)

    async def build_prompt() -> PromptParts:
        return PromptParts(record.system, record.turn_note)

    async def safe_point() -> bool:                        # a message sent while it works (delegation/inbox.py)
        from engine.agents.delegation.inbox import deliver
        return deliver(loop, transcript)

    loop = AgentLoop(services, AgentConfig(model=model, tools=[tool for tool in tools if tool is not None],
                                           think=record.think, max_steps=record.max_steps or 1,
                                           options=dict(record.options), stream_to_user=False,
                                           agent_label=record.label or record.agent, coding=record.coding,
                                           initial_analysis=False),
                     transcript, sub_context, build_prompt, on_safe_point=safe_point)
    loop._stable_prompt, loop._turn_note = record.system, record.turn_note    # fixed as in the run's first request
    loop.inbox_log = [dict(item) for item in record.inbox]
    loop._recall_tool_decided = True                     # its tool list is the saved one: nothing offered on top
    if record.schemas and list(loop._tools) == record.tools:     # the very definitions it sent (a per-turn variant
        loop._schema_cache = (tuple(record.tools), record.schemas,     # of a tool included)
                              len(json.dumps(record.schemas, ensure_ascii=False)) // 3)
    sub_context.delegation_loop = loop
    return KeptRun(record.run_id, record.agent, loop, produced=0, max_steps=record.max_steps, kind=record.kind)
