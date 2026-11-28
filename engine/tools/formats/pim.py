"""
Mail archives, calendars and contacts files (engine/formats/pim) as tools.

  mail_archive        read-only: overview (threads, senders, attachments), search (words, sender, dates), thread
                      (every message of a thread), message (one message in full) of an .mbox, or of an Outlook
                      .pst / .ost through readpst when it is installed (otherwise a clear message)
  calendar_contacts   read an .ics (events with the recurrence in words) or a .vcf (contacts), or write a NEW .ics /
                      .vcf into the chat's outputs folder (create_events, create_contacts; add_events writes a copy
                      of an existing calendar with the new events: the original is never changed)

inspect_personal(): the description inspect_file gives of these files.
Neither tool is a core tool: engine/agents/tool_choice/tool_selector/ offers them only when the request names the formats
(mbox, pst, ics, iCalendar, vcf, vCard...), so the prompt of unrelated turns stays byte-identical.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from engine.coding.workspace.paths import resolve_code_path
from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.files.files import is_sensitive_path
from engine.tools.formats import pim_schemas as schemas
from engine.tools.media.subtitles import unique_output
from engine.formats.common.budget import check_size
from engine.core.service_views import SettingsView


def pim_settings(settings):
    from engine.core.settings import PimSettings

    return getattr(settings, "pim", None) or PimSettings()


def _size_checked(path: Path, settings) -> None:
    limit = int(settings.max_file_mb) * 1024 * 1024
    check_size(path, limit, ValueError, f"{{name}} is larger than {settings.max_file_mb} MB (pim.max_file_mb)")


def describe_personal_file(path: Path, settings) -> str:
    from engine.formats.pim import is_calendar_file, is_vcard_file

    path = Path(path)
    _size_checked(path, settings)
    if is_calendar_file(path):
        from engine.formats.pim.ics import describe_calendar, read_calendar

        items, info = read_calendar(path)
        return describe_calendar(items, info, int(settings.max_listed) * 4)
    if is_vcard_file(path):
        from engine.formats.pim.vcard import describe_vcards, read_vcards

        return describe_vcards(read_vcards(path), int(settings.max_listed) * 4)
    from engine.formats.pim.mbox import describe_archive, read_archive

    return describe_archive(read_archive(path, int(settings.max_messages)), path.name, int(settings.max_listed))


def _failure_text(exc: Exception) -> str:
    """A missing program / package says what to install as it is; other errors are prefixed."""
    from engine.formats.common.safety import FormatUnavailable

    return str(exc) if isinstance(exc, FormatUnavailable) else f"file not read: {exc}"


async def inspect_personal(path: Path, context: ToolContext) -> ToolResult:
    from engine.formats.common.programs import ConversionFailed
    from engine.formats.common.safety import FormatUnavailable, UnsafeDocument

    services: SettingsView = context.services
    settings = pim_settings(services.settings)
    try:
        text = await asyncio.to_thread(describe_personal_file, path, settings)
    except (FormatUnavailable, UnsafeDocument, ConversionFailed, ValueError, OSError) as exc:
        return ToolResult.failure(_failure_text(exc))
    return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars))


class MailArchiveTool(Tool):
    name = "mail_archive"
    read_only = True
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    group = "files"
    description = schemas.MAIL_DESCRIPTION
    input_schema = schemas.MAIL_INPUT_SCHEMA
    operations, operation_key = schemas.MAIL_OPERATIONS, "action"
    annotations = schemas.MAIL_ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return is_sensitive_path(arguments.get("path"), context)      # relative paths: as run() resolves them

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.common.programs import ConversionFailed
        from engine.formats.common.safety import FormatUnavailable, UnsafeDocument
        from engine.formats.pim.mbox import is_mail_archive

        path = resolve_code_path(str(arguments.get("path", "")), context)
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        if not is_mail_archive(path):
            return ToolResult.failure("mail_archive reads .mbox / .mbx files and Outlook .pst / .ost files")
        await context.status(msg("Reading the mail archive {name}", name=path.name))
        services: SettingsView = context.services
        try:
            text = await asyncio.to_thread(self._answer, path, arguments, pim_settings(services.settings))
        except (FormatUnavailable, UnsafeDocument, ConversionFailed, ValueError, OSError) as exc:
            return ToolResult.failure(_failure_text(exc))
        return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars))

    @staticmethod
    def _answer(path: Path, arguments: dict, settings) -> str:
        from engine.formats.pim.mbox import (describe_archive, describe_mail, describe_thread, mail_line, read_archive, search,
                                     threads)

        _size_checked(path, settings)
        archive = read_archive(path, int(settings.max_messages))
        action = str(arguments.get("action") or "overview").lower()
        limit = int(settings.max_listed)
        if action == "search":
            found = search(archive.messages, str(arguments.get("query") or ""), str(arguments.get("from") or ""),
                           str(arguments.get("since") or ""), str(arguments.get("until") or ""))
            lines = [f"{len(found)} messages match in {path.name}" + (" (newest first):" if found else ".")]
            lines += [mail_line(m) for m in found[:limit]]
            if len(found) > limit:
                lines.append(f"... and {len(found) - limit} more (narrow the search)")
            return "\n".join(lines)
        if action in ("thread", "message"):
            number = int(arguments.get("message") or 0)
            mail = next((m for m in archive.messages if m.index == number), None)
            if mail is None:
                raise ValueError(f"no message #{number} (the archive has {len(archive.messages)} messages)")
            if action == "message":
                return describe_mail(mail, 12000)
            thread = next(t for t in threads(archive.messages) if any(m is mail for m in t.messages))
            return describe_thread(thread)
        return describe_archive(archive, path.name, limit)


class CalendarContactsTool(Tool):
    name = "calendar_contacts"
    group = "documents"
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    description = schemas.CALENDAR_DESCRIPTION
    input_schema = schemas.CALENDAR_INPUT_SCHEMA
    operations, operation_key = schemas.CALENDAR_OPERATIONS, "action"
    annotations = schemas.CALENDAR_ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return is_sensitive_path(arguments.get("path"), context)      # relative paths: as run() resolves them

    def permission_summary(self, arguments: dict) -> str:
        count = len(arguments.get("events") or arguments.get("contacts") or [])
        return f"calendar_contacts {arguments.get('action', '?')}: {arguments.get('path') or arguments.get('name') or ''} ({count})"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.common.safety import FormatUnavailable
        from engine.formats.pim.ics import CalendarError
        from engine.formats.pim.vcard import VCardError

        action = str(arguments.get("action") or "").lower()
        try:
            for key in ("events", "contacts"):
                if isinstance(arguments.get(key), str):           # some models send the list as a JSON string
                    arguments = {**arguments, key: json.loads(arguments[key])}
            if action == "read":
                path = self._path(arguments, context)
                return await inspect_personal(path, context)
            if action in ("create_events", "add_events"):
                return await asyncio.to_thread(self._events, action, arguments, context)
            if action == "create_contacts":
                return await asyncio.to_thread(self._contacts, arguments, context)
        except (CalendarError, VCardError, FormatUnavailable, ValueError, OSError) as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.failure("action must be read, create_events, add_events or create_contacts")

    @staticmethod
    def _path(arguments: dict, context: ToolContext) -> Path:
        path = resolve_code_path(str(arguments.get("path", "")), context)
        if not path.is_file():
            raise ValueError(f"file not found: {path}")
        return path

    def _events(self, action: str, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.pim import is_calendar_file
        from engine.formats.pim.ics import describe_calendar, parse_calendar, write_calendar

        events = arguments.get("events") or []
        if not isinstance(events, list) or not events:
            raise ValueError("events must be a non-empty list of {summary, start, ...}")
        existing, stem = None, str(arguments.get("name") or "calendar")
        if action == "add_events":
            source = self._path(arguments, context)
            if not is_calendar_file(source):
                raise ValueError("add_events needs an existing .ics file in path")
            existing, stem = source.read_bytes(), str(arguments.get("name") or f"{source.stem}_updated")
        data = write_calendar(events, str(arguments.get("name") or ""), existing)
        items, info = parse_calendar(data)                     # validated by reading it back
        target = unique_output(context.workspace / "outputs", stem, ".ics")
        target.write_bytes(data)
        text = (f"Calendar written: {target} ({len(events)} new events; import it in Google Calendar, Outlook, Apple "
                f"Calendar or Thunderbird)\n{describe_calendar(items, info, 30)}")
        services: SettingsView = context.services
        return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), files=[target])

    def _contacts(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.pim.vcard import describe_vcards, parse_vcards, write_vcards

        contacts = arguments.get("contacts") or []
        if not isinstance(contacts, list) or not contacts or not all(isinstance(c, dict) for c in contacts):
            raise ValueError("contacts must be a non-empty list of {name, phones, emails, ...}")
        version = str(arguments.get("version") or "3.0")
        text = write_vcards(contacts, version)
        parsed = parse_vcards(text)                            # validated by reading it back
        target = unique_output(context.workspace / "outputs", str(arguments.get("name") or "contacts"), ".vcf")
        target.write_text(text, encoding="utf-8", newline="")
        report = f"Contacts written: {target} (vCard {version})\n{describe_vcards(parsed, 30)}"
        services: SettingsView = context.services
        return ToolResult(truncate(report, services.settings.agent.max_tool_output_chars), files=[target])
