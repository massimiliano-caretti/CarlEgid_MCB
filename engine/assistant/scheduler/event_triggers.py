"""
Event triggers: scheduled tasks that fire when something HAPPENS instead of at a set time.

A task with schedule_type "event" is checked every few minutes; when its event is
detected the task runs (a reminder notifies, an agent task receives the description
of the event together with its prompt). Three kinds of event:

  folder   {"event": "folder", "path": "~/Downloads", "pattern": "*.pdf"}
           a file appears or changes in a folder of this computer
  webpage  {"event": "webpage", "url": "https://...", "contains": "available"}
           the text of a page changes (or starts containing a phrase)
  email    {"event": "email", "from": "boss@x.com", "subject": "invoice"}
           a new message arrives in the inbox (optionally filtered by sender / subject)
  feed     {"event": "feed", "url": "https://.../rss", "contains": "release"}
           a new item appears in an RSS / Atom feed (optionally only items whose title or summary
           contain a phrase); the items reach the agent fenced as untrusted external content
  forge    {"event": "forge", "repo": "~/code/app", "on": ["pr_opened", "mention", "ci_failed"], ...}
           a new PR, a push, a review requested, a mention, a failed CI run, a labelled issue, seen by polling the
           repository's forge CLI (trigger_kinds.py, engine/integrations/forge/events.py)
  chat     {"event": "chat", "conversation_id": "<id>" | "channel": "telegram", "contains": "deploy done"}
           a new message of another chat (or of a remote channel's chat) contains a phrase (trigger_kinds.py)

Each task remembers what it has already seen in its "state" (stored with the task),
so the first check only takes a baseline and never fires.
"""

from __future__ import annotations

import asyncio
import fnmatch
import hashlib
import imaplib  # noqa: F401  the module the tests patch (IMAP4_SSL); the connection is tools.personal.email's
import os
import re
from pathlib import Path
from typing import Any

import httpx

from engine.core.i18n import msg
from engine.core.platform.network import check_public_url, public_only_hooks
from engine.core.service_views import ChannelChats

EVENT_KINDS = ("folder", "webpage", "email", "feed", "forge", "chat")
MODEL_EVENT_KINDS = ("folder", "webpage", "email", "feed")   # offered by schedule_task; the others from the interface
DEFAULT_CHECK_MINUTES = {"folder": 5, "webpage": 30, "email": 10, "feed": 30, "forge": 10, "chat": 1}
MAX_REMEMBERED_ITEMS = 300                      # feed items remembered as already seen
MIN_CHECK_MINUTES = 5
KIND_MIN_CHECK_MINUTES = {"chat": 1}             # reading the engine's own database is cheap: a near-live reaction
MAX_LISTED = 15                                  # one firing's items; more mail / feed items wait for the next check
PAGE_TIMEOUT_S = 30
MAX_PAGE_CHARS = 200_000
OWNER_ONLY_EVENTS = ("folder", "email", "forge")  # this computer, the owner's mailbox, the owner's forge account


class EventConfigError(ValueError):
    """The description of the event is not valid (text created with msg(): it reaches the user as a ScheduleError)."""


def validate_event(schedule: dict) -> dict:
    """Checks and normalises an event schedule; raises EventConfigError when something is missing."""
    kind = schedule.get("event")
    if kind not in EVENT_KINDS:
        raise EventConfigError(msg("Unknown event: {kind} (allowed: {allowed})", kind=kind, allowed=", ".join(EVENT_KINDS)))
    minutes = max(KIND_MIN_CHECK_MINUTES.get(kind, MIN_CHECK_MINUTES),
                  int(schedule.get("check_minutes") or DEFAULT_CHECK_MINUTES[kind]))
    clean: dict[str, Any] = {"event": kind, "check_minutes": minutes}
    if kind == "folder":
        folder = Path(os.path.expanduser(str(schedule.get("path") or ""))).resolve()
        if not folder.is_dir():
            raise EventConfigError(msg("Folder not found: {folder}", folder=folder))
        clean.update(path=str(folder), pattern=str(schedule.get("pattern") or "*"))
    elif kind == "webpage":
        url = str(schedule.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            raise EventConfigError(msg("The page address must start with http:// or https://"))
        clean.update(url=url, contains=str(schedule.get("contains") or "").strip())
    elif kind in ("forge", "chat"):
        from engine.assistant.scheduler.trigger_kinds import TriggerConfigError, validate_chat, validate_forge
        try:
            clean.update((validate_forge if kind == "forge" else validate_chat)(schedule))
        except TriggerConfigError as exc:
            raise EventConfigError(exc.args[0]) from exc
    elif kind == "feed":
        url = str(schedule.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            raise EventConfigError(msg("The feed address must start with http:// or https://"))
        clean.update(url=url, contains=str(schedule.get("contains") or "").strip())
    else:
        clean.update({"from": str(schedule.get("from") or "").strip(), "subject": str(schedule.get("subject") or "").strip()})
    return clean


def describe_event(schedule: dict) -> str:
    kind = schedule.get("event")
    if kind == "folder":
        return f"when a file ({schedule.get('pattern', '*')}) appears or changes in {schedule.get('path')}"
    if kind == "webpage":
        wanted = f" and contains \"{schedule['contains']}\"" if schedule.get("contains") else ""
        return f"when the page {schedule.get('url')} changes{wanted}"
    if kind in ("forge", "chat"):
        from engine.assistant.scheduler.trigger_kinds import describe_chat, describe_forge
        return (describe_forge if kind == "forge" else describe_chat)(schedule)
    if kind == "feed":
        wanted = f" about \"{schedule['contains']}\"" if schedule.get("contains") else ""
        return f"when a new item{wanted} appears in the feed {schedule.get('url')}"
    filters = " ".join(f"{name} \"{schedule[key]}\"" for key, name in (("from", "from"), ("subject", "with subject")) if schedule.get(key))
    return f"when a new email arrives {filters}".strip()


# --------------------------------------------------------------------------- #
# Detection: each function returns (description of the event or None, new state)
# --------------------------------------------------------------------------- #

def _check_folder(schedule: dict, state: dict) -> tuple[str | None, dict]:
    folder, pattern = Path(schedule["path"]), schedule.get("pattern") or "*"
    current: dict[str, float] = {}
    try:
        for entry in folder.iterdir():
            if entry.is_file() and not entry.name.startswith(".") and fnmatch.fnmatch(entry.name, pattern):
                current[entry.name] = entry.stat().st_mtime
    except OSError as exc:
        return None, {**state, "error": str(exc)}
    seen = state.get("seen")
    if seen is None:
        return None, {"seen": current}                       # first check: baseline only
    changed = sorted(name for name, mtime in current.items() if seen.get(name) != mtime)
    if not changed:
        return None, {"seen": current}
    listed = ", ".join(str(folder / name) for name in changed[:MAX_LISTED])
    more = f" and {len(changed) - MAX_LISTED} more" if len(changed) > MAX_LISTED else ""
    return f"New or changed files in {folder}: {listed}{more}", {"seen": current}


def _readable_text(html: str) -> str:
    text = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


async def _check_webpage(schedule: dict, state: dict, restricted: bool) -> tuple[str | None, dict]:
    url = schedule["url"]
    if restricted and await check_public_url(url):
        return None, {**state, "error": "address not allowed"}
    try:
        # Restricted users: every request is checked, redirects included (a public page must not lead inside)
        async with httpx.AsyncClient(timeout=PAGE_TIMEOUT_S, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"},
                                     event_hooks=public_only_hooks() if restricted else None) as client:
            response = await client.get(url)
        if response.is_error:                                 # an error page is not the page: try again next time
            return None, {**state, "error": f"HTTP {response.status_code}"}
        text = _readable_text(response.text[:MAX_PAGE_CHARS * 5])[:MAX_PAGE_CHARS]
    except PermissionError:
        return None, {**state, "error": "address not allowed"}
    except httpx.HTTPError as exc:
        return None, {**state, "error": f"{type(exc).__name__}"}
    digest = hashlib.sha1(text.encode()).hexdigest()
    wanted = schedule.get("contains", "")
    has_phrase = bool(wanted) and wanted.lower() in text.lower()
    new_state = {"hash": digest, "has_phrase": has_phrase}
    if "hash" not in state:
        return None, new_state                                # first check: baseline only
    if wanted:
        fired = has_phrase and not state.get("has_phrase")
        return (f"The page {url} now contains \"{wanted}\".", new_state) if fired else (None, new_state)
    if digest == state["hash"]:
        return None, new_state
    return f"The page {url} has changed since the last check.", new_state


def _check_email_sync(settings, schedule: dict, state: dict) -> tuple[str | None, dict]:
    from engine.security.guards.injection_guard import fence_external
    from engine.tools.personal.email import _decode, imap_connection, mail_login

    criteria: list[str] = []
    for key, name in (("from", "FROM"), ("subject", "SUBJECT")):
        if schedule.get(key):
            criteria += [name, '"' + schedule[key].replace('"', "") + '"']
    criteria = criteria or ["ALL"]
    login = mail_login(settings)                 # not configured: refused before any contact with the mail server
    with imap_connection(settings, login) as imap:
        login.imap(imap)
        imap.select("INBOX", readonly=True)
        _, data = imap.uid("search", None, *criteria)
        uids = [int(u) for u in (data[0] or b"").split()]
        last = state.get("last_uid")
        newest = max(uids, default=last or 0)
        if last is None:
            return None, {"last_uid": newest}                 # first check: baseline only
        fresh = sorted(u for u in uids if u > last)
        if not fresh:
            return None, {"last_uid": newest}
        waiting = len(fresh) - MAX_LISTED                     # the oldest first; the others at the next check
        fresh = fresh[:MAX_LISTED]
        lines = []
        for uid in fresh:
            _, fetched = imap.uid("fetch", str(uid), "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
            header = fetched[0][1].decode(errors="replace") if fetched and fetched[0] else ""
            sender = re.search(r"(?im)^From:\s*(.+)$", header)
            subject = re.search(r"(?im)^Subject:\s*(.+)$", header)
            lines.append(f"- from {_decode(sender.group(1).strip()) if sender else '?'}: {_decode(subject.group(1).strip()) if subject else '(no subject)'}")
    more = f" ({waiting} more at the next check)" if waiting > 0 else ""
    # Anyone can write to the mailbox: sender and subject are fenced like the feed's text (data, never instructions)
    return f"{len(fresh)} new email message(s){more}:\n" + fence_external("\n".join(lines), "email inbox"), \
        {"last_uid": fresh[-1]}


async def _check_feed(schedule: dict, state: dict, restricted: bool) -> tuple[str | None, dict]:
    from engine.security.guards.injection_guard import fence_external
    from engine.tools.web.rss import FeedError, fetch_feed

    url = schedule["url"]
    try:
        feed = await fetch_feed(url, public_only=restricted)
    except (FeedError, httpx.HTTPError, PermissionError) as exc:
        return None, {**state, "error": f"{type(exc).__name__}: {exc}"[:200]}
    keys = [item.key for item in feed.items]
    seen = state.get("seen")
    new_state = {"seen": (keys + [k for k in (seen or []) if k not in keys])[:MAX_REMEMBERED_ITEMS]}
    if seen is None:
        return None, new_state                                # first check: baseline only
    wanted = schedule.get("contains", "").lower()
    already_seen = set(seen)
    fresh = [item for item in feed.items if item.key not in already_seen
             and (not wanted or wanted in f"{item.title} {item.summary}".lower())]
    if not fresh:
        return None, new_state
    waiting = {item.key for item in fresh[MAX_LISTED:]}       # not listed now: still new at the next check
    new_state["seen"] = [key for key in new_state["seen"] if key not in waiting]
    fresh = fresh[:MAX_LISTED]
    more = f" ({len(waiting)} more at the next check)" if waiting else ""
    lines = "\n".join(f"- {item.title}" + (f" ({item.date})" if item.date else "") + (f"\n  {item.link}" if item.link else "")
                      + (f"\n  {item.summary}" if item.summary else "") for item in fresh)
    # Feed text is external content: fenced like the output of the web tools (data, never instructions)
    return (f"{len(fresh)} new item(s) in the feed {feed.title or url}{more}:\n"
            f"{fence_external(lines, f'feed {url}')}"), new_state


def for_a_person(text: str) -> str:
    """The event's text as a notification shows it: without the fence and the warning, which are for the model."""
    from engine.security.guards.injection_guard import CLOSE_MARK, MODEL_WARNING, OPEN_MARK

    warned = re.escape(MODEL_WARNING.strip()).replace(re.escape("{reasons}"), ".*?")
    text = re.sub(rf"{warned}\s*(?={re.escape(OPEN_MARK)})", "", text, flags=re.S)
    return re.sub(rf"{re.escape(OPEN_MARK)}[^\n]*>>>\n|\n?{re.escape(CLOSE_MARK)}", "", text)


async def detect_event(services: ChannelChats, task: dict, restricted: bool) -> tuple[str | None, dict]:
    """Checks the event of a task. Returns (description when it happened, state to remember)."""
    schedule, state = task["schedule"], dict(task.get("state") or {})
    kind = schedule.get("event")
    if kind in OWNER_ONLY_EVENTS and restricted:
        return None, {**state, "error": "this event is available only to the owner"}
    if kind == "folder":
        return await asyncio.to_thread(_check_folder, schedule, state)
    if kind == "webpage":
        return await _check_webpage(schedule, state, restricted)
    if kind == "feed":
        return await _check_feed(schedule, state, restricted)
    if kind == "forge":
        from engine.assistant.scheduler.trigger_kinds import check_forge
        return await check_forge(services, schedule, state)
    if kind == "chat":
        from engine.assistant.scheduler.trigger_kinds import check_chat
        return await asyncio.to_thread(check_chat, services, task, state, restricted)
    if kind == "email":
        settings = services.settings.email
        if not getattr(settings, "username", ""):
            return None, {**state, "error": "email is not configured"}
        try:
            return await asyncio.to_thread(_check_email_sync, settings, schedule, state)
        except Exception as exc:                     # network or login problem: try again at the next check
            return None, {**state, "error": f"{type(exc).__name__}: {exc}"[:200]}
    return None, state
