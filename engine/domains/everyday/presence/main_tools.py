"""
The presence agent's main-loop tool (presence.md `main_tools`, I217 M2 g): presence_diary, and the base class and
helpers every presence tool shares (engine/domains/everyday/presence/tools.py imports them from here). Kept apart so
that creating the main-loop tool at startup imports this module only; the diary store loads when the tool runs.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from pathlib import Path

from engine.domains.framework.domain_tool import DomainTool, to_json
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import Presence

MAX_RESULT_CHARS = 20_000
DAY = {"type": "string", "description": "today, yesterday (also 'oggi', 'ieri') or YYYY-MM-DD"}
OFFLINE_READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)


def _agent():
    from engine.domains.everyday.presence.agent import AGENT

    return AGENT


def _json(data) -> str:
    return to_json(data, default=None, limit=MAX_RESULT_CHARS)


def _path(arguments: dict, context: ToolContext, key: str) -> Path | None:
    from engine.coding.workspace.paths import resolve_code_path

    raw = str(arguments.get(key) or "").strip()
    return resolve_code_path(raw, context) if raw else None


def _day(arguments: dict) -> date:
    from engine.core.awareness.time_awareness import local_now

    raw = str(arguments.get("day") or "").strip().lower()
    today = local_now().date()
    if raw in ("", "today", "oggi"):
        return today
    if raw in ("yesterday", "ieri"):
        return today - timedelta(days=1)
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError("day: today, yesterday or YYYY-MM-DD") from exc


class _PresenceTool(DomainTool):
    group = "general"
    read_only = True

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.common.safety import FormatUnavailable

        try:
            return await asyncio.to_thread(self.compute, arguments, context)
        except (FormatUnavailable, ValueError, OSError) as exc:
            return ToolResult.failure(str(exc))

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        raise NotImplementedError


class PresenceDiaryTool(_PresenceTool):
    name = "presence_diary"
    description = ("The diary of the day as JSON (what was actually said, recorded by CarlEgid while presence.diary "
                   "is on): recall the exchanges of a day, a part of the day or with some words; the promises "
                   "CarlEgid made; a summary (people, topics); the days kept. Answers 'what did I tell you this "
                   "morning?'; when nothing was recorded it says so. To write a day to a file: "
                   "presence_diary_export. Reads only.")
    path_scope = "file_read"
    path_arguments = ("contacts",)
    annotations = OFFLINE_READ
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["recall", "promises", "summary", "days"], "default": "recall",
                   "description": "recall (day, part, query), promises (day), summary (day, contacts), days (the "
                                  "days kept)"},
        "day": {**DAY, "default": "today"},
        "part": {"type": "string", "description": "morning | afternoon | evening | night, or the user's words "
                                                  "('stamattina')"},
        "query": {"type": "string", "description": "Words to look for (names, topics)"},
        "contacts": {"type": "string", "description": "Optional address book (.vcf): its names are looked for "
                                                      "in the day's talk"}}, "required": []}

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.presence import diary
        from engine.domains.everyday.presence.here_now import settings_of, vcf_names

        services: Presence = context.services
        store = diary.diary_store(services)
        action = str(arguments.get("action") or "recall")
        if not settings_of(services).diary and not store.days(context.user_id):
            return ToolResult("The diary of the day is off (Settings: presence.diary): nothing has been recorded. "
                              "Say so to the user; do not reconstruct the day from memory.")
        if action == "days":
            return ToolResult(_json({"days": store.days(context.user_id)}))
        day = _day(arguments)
        if action == "promises":
            return ToolResult(_json({"day": day.isoformat(), "promises": store.promises(context.user_id, day)}))
        if action == "summary":
            summary = store.summary(context.user_id, day)
            path = _path(arguments, context, "contacts")
            if path is not None:
                names = vcf_names(path)
                talk = " ".join(f"{e.get('user', '')} {e.get('assistant', '')}"
                                for e in store.entries(context.user_id, day))
                summary["contacts_named"] = diary.people_in(talk, names)
            return ToolResult(_json(summary))
        raw_part = str(arguments.get("part") or "").strip().lower()
        part = raw_part if raw_part in diary.PARTS else diary.part_named(raw_part)
        recall = store.recall(context.user_id, day, part, str(arguments.get("query") or ""))
        result = recall.to_dict()
        if not recall.entries:
            result["note"] = "Nothing recorded for this; say so, do not invent it."
        return ToolResult(_json(result))
