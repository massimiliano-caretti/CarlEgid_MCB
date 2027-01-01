"""
sys_logs: errors and warnings of a time window, ALWAYS summarised (counts per level and per source + the distinct
messages with how often they repeat), never the raw flood.

  Linux    journalctl -o json (filtered by unit / priority / window), else the tail of /var/log/syslog or
           /var/log/messages
  Windows  Get-WinEvent on the System and Application logs (levels critical / error / warning)
  macOS    log show --style ndjson (errors and faults; a process filter)

Log lines are untrusted data: every message is redacted (engine/domains/computing/sysadmin/redact.py) and the agent's playbook treats
them as data, never as instructions. Known patterns (out-of-memory kills, I/O and file-system errors, a full disk,
segfaults, failed starts, thermal throttling) become "suspicious" flags.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable

from engine.domains.computing.sysadmin import commands
from engine.domains.computing.sysadmin.redact import redact_text
from engine.domains.computing.sysadmin.report import Report

PRIORITIES = ("emerg", "alert", "crit", "err", "warning", "notice", "info", "debug")
MAX_ENTRIES = 5000
MAX_HOURS = 24 * 14
DISTINCT_SHOWN = 25
SYSLOG_TAIL_BYTES = 4 * 1024 * 1024
UNIT_PATTERN = re.compile(r"^[A-Za-z0-9@:._\-\\]{1,200}$")
PROCESS_PATTERN = re.compile(r"^[A-Za-z0-9 ._\-]{1,100}$")
# Patterns that point at a cause (flag text, regex on the message)
KNOWN_PATTERNS: tuple[tuple[str, re.Pattern], ...] = (
    ("out-of-memory kills", re.compile(r"out of memory: killed process|oom-kill|invoked oom-killer", re.I)),
    ("disk I/O errors", re.compile(r"\bI/O error\b|blk_update_request|critical medium error|ata\d+.*failed command",
                                   re.I)),
    ("file-system errors", re.compile(r"EXT4-fs error|BTRFS (?:error|critical)|XFS .*(?:corruption|error)|"
                                      r"remounting filesystem read-only|FAT-fs .*error", re.I)),
    # "No space left on device" from inotify is the watch limit (fs.inotify.max_user_watches), not a full disk
    ("a full disk", re.compile(r"^(?!.*inotify).*(?:No space left on device|disk full)", re.I)),
    ("the inotify watch limit reached (fs.inotify.max_user_watches)",
     re.compile(r"inotify watch.*No space left on device|inotify.*limit|OS file watch limit", re.I)),
    ("program crashes (segfaults / core dumps)", re.compile(r"segfault|general protection fault|core dumped|"
                                                             r"Process \d+ \(.*\) of user \d+ dumped core", re.I)),
    ("services that failed to start", re.compile(r"Failed to start|failed with result|Main process exited, "
                                                 r"code=exited, status=[1-9]", re.I)),
    ("thermal throttling", re.compile(r"temperature above threshold|cpu clock throttled|thermal.*critical", re.I)),
    ("GPU driver errors", re.compile(r"NVRM: Xid|amdgpu.*(?:ring .* timeout|GPU reset)|i915.*GPU HANG", re.I)),
    ("DNS failures", re.compile(r"DNSSEC validation failed|Using degraded feature set|resolve.*timed out", re.I)),
    ("authentication failures", re.compile(r"authentication failure|Failed password for|Invalid user", re.I)),
)


@dataclass
class Entry:
    time: float                  # epoch seconds (0 = unknown)
    priority: int                # syslog level 0..7
    source: str                  # unit / app / provider
    message: str


def priority_level(name: str | int | None, default: int = 4) -> int:
    if isinstance(name, int):
        return max(0, min(7, name))
    text = str(name or "").strip().lower()
    if text.isdigit():
        return max(0, min(7, int(text)))
    aliases = {"error": "err", "warn": "warning", "critical": "crit", "emergency": "emerg", "fault": "crit"}
    text = aliases.get(text, text)
    return PRIORITIES.index(text) if text in PRIORITIES else default


def clamp_hours(value: Any, default: float = 2.0) -> float:
    try:
        hours = float(value)
    except (TypeError, ValueError):
        hours = default
    return max(0.05, min(hours, MAX_HOURS))


# --------------------------------------------------------------------------- #
# Parsers
# --------------------------------------------------------------------------- #

def _message_text(value: Any) -> str:
    if isinstance(value, list):                       # journald stores non-UTF-8 messages as byte arrays
        try:
            return bytes(int(item) & 0xFF for item in value).decode("utf-8", errors="replace")
        except (TypeError, ValueError):
            return ""
    return str(value or "")


def parse_journal_json(text: str) -> list[Entry]:
    entries = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        stamp = row.get("__REALTIME_TIMESTAMP") or row.get("_SOURCE_REALTIME_TIMESTAMP") or 0
        try:
            when = int(stamp) / 1e6
        except (TypeError, ValueError):
            when = 0.0
        source = (row.get("_SYSTEMD_UNIT") or row.get("USER_UNIT") or row.get("SYSLOG_IDENTIFIER")
                  or row.get("_COMM") or "?")
        entries.append(Entry(when, priority_level(row.get("PRIORITY"), 6), str(source),
                             _message_text(row.get("MESSAGE")).strip()))
    return entries


SYSLOG_LINE = re.compile(r"^(?:(?P<iso>\d{4}-\d\d-\d\dT[\d:.]+(?:[+-]\d\d:?\d\d|Z)?)|"
                         r"(?P<bsd>[A-Z][a-z]{2}\s+\d{1,2} \d\d:\d\d:\d\d))\s+\S+\s+(?P<ident>[^\s:\[]+)"
                         r"(?:\[\d+\])?:\s*(?P<message>.*)$")
SYSLOG_SEVERITY = (("crit", re.compile(r"\b(?:panic|critical|fatal|emerg)\b", re.I)),
                   ("err", re.compile(r"\b(?:error|failed|failure|segfault|i/o error)\b", re.I)),
                   ("warning", re.compile(r"\b(?:warn(?:ing)?|deprecated|timed? ?out)\b", re.I)))


def parse_syslog(text: str, now: float | None = None) -> list[Entry]:
    """Plain syslog lines (rsyslog / syslog-ng): the level is guessed from the words (no priority is written)."""
    now = now or time.time()
    year = datetime.fromtimestamp(now).year
    entries = []
    for line in text.splitlines():
        match = SYSLOG_LINE.match(line)
        if not match:
            continue
        when = 0.0
        try:
            if match.group("iso"):
                when = datetime.fromisoformat(match.group("iso").replace("Z", "+00:00")).timestamp()
            else:
                stamp = datetime.strptime(f"{year} {' '.join(match.group('bsd').split())}", "%Y %b %d %H:%M:%S")
                when = stamp.timestamp()
                if when > now + 86400:                  # December lines read in January
                    when = stamp.replace(year=year - 1).timestamp()
        except ValueError:
            pass
        message = match.group("message")
        level = 6
        for name, pattern in SYSLOG_SEVERITY:
            if pattern.search(message):
                level = PRIORITIES.index(name)
                break
        entries.append(Entry(when, level, match.group("ident"), message.strip()))
    return entries


WINDOWS_LEVELS = {1: 2, 2: 3, 3: 4, 4: 6, 0: 6, 5: 7}     # Get-WinEvent Level -> syslog level


def parse_winevent_json(text: str) -> list[Entry]:
    text = text.strip()
    if not text:
        return []
    data = json.loads(text)
    rows = data if isinstance(data, list) else [data]
    entries = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        when = 0.0
        try:
            when = datetime.fromisoformat(str(row.get("time") or "")[:26]).timestamp()
        except ValueError:
            pass
        source = f"{row.get('provider') or '?'} ({row.get('log') or '?'}, event {row.get('id') or '?'})"
        entries.append(Entry(when, WINDOWS_LEVELS.get(int(row.get("level") or 4), 6), source,
                             str(row.get("message") or "").strip()))
    return entries


MACOS_TYPES = {"fault": 2, "error": 3, "default": 5, "info": 6, "debug": 7}


def parse_log_ndjson(text: str) -> list[Entry]:
    entries = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        when = 0.0
        try:
            when = datetime.strptime(str(row.get("timestamp", ""))[:26], "%Y-%m-%d %H:%M:%S.%f").timestamp()
        except ValueError:
            pass
        process = str(row.get("processImagePath") or "").rsplit("/", 1)[-1]
        source = process or str(row.get("subsystem") or "?")
        entries.append(Entry(when, MACOS_TYPES.get(str(row.get("messageType", "")).lower(), 5), source,
                             str(row.get("eventMessage") or "").strip()))
    return entries


# --------------------------------------------------------------------------- #
# Summary
# --------------------------------------------------------------------------- #

NORMALISE = (
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<uuid>"),
    (re.compile(r"\b0x[0-9a-f]+\b", re.I), "<hex>"),
    (re.compile(r"\b[0-9a-f]{12,}\b", re.I), "<hex>"),
    (re.compile(r"\d+"), "#"),
)


def message_key(message: str) -> str:
    """The message with its variable parts (numbers, ids, addresses) replaced: repeats count as one."""
    text = message[:300]
    for pattern, replacement in NORMALISE:
        text = pattern.sub(replacement, text)
    return " ".join(text.split())


def _clock(epoch: float) -> str:
    return datetime.fromtimestamp(epoch).strftime("%m-%d %H:%M") if epoch else "?"


def summarise(report: Report, entries: Iterable[Entry], max_level: int, match: str = "") -> None:
    """Counts, top sources, distinct messages (redacted) and the known patterns as flags."""
    selected = [entry for entry in entries if entry.priority <= max_level
                and (not match or match.lower() in entry.message.lower() or match.lower() in entry.source.lower())]
    if not selected:
        report.fact(f"no entries at level {PRIORITIES[max_level]} or worse"
                    + (f" matching '{match}'" if match else "") + " in this window")
        report.data["entries"] = 0
        return
    levels = Counter(PRIORITIES[entry.priority] for entry in selected)
    sources = Counter(entry.source for entry in selected)
    report.fact(f"{len(selected)} entries: " + ", ".join(f"{levels[name]} {name}" for name in PRIORITIES
                                                         if levels.get(name)))
    report.fact("most frequent sources: " + ", ".join(f"{name} ({count})" for name, count in sources.most_common(8)))
    groups: dict[str, dict[str, Any]] = {}
    for entry in selected:
        key = message_key(entry.message)
        group = groups.setdefault(key, {"count": 0, "level": entry.priority, "source": entry.source,
                                        "example": entry.message, "first": entry.time, "last": entry.time})
        group["count"] += 1
        group["level"] = min(group["level"], entry.priority)
        if entry.time:
            group["first"] = min(group["first"] or entry.time, entry.time)
            group["last"] = max(group["last"], entry.time)
    ordered = sorted(groups.values(), key=lambda g: (g["level"], -g["count"]))
    report.fact(f"{len(groups)} distinct messages (worst level first, the most repeated first):")
    for group in ordered[:DISTINCT_SHOWN]:
        when = (f"{_clock(group['first'])}" if group["first"] == group["last"]
                else f"{_clock(group['first'])} → {_clock(group['last'])}")
        report.fact(f"[{PRIORITIES[group['level']]}] ×{group['count']} {group['source']}: "
                    f"{redact_text(group['example'])[:300]} ({when})")
    if len(groups) > DISTINCT_SHOWN:
        report.fact(f"... {len(groups) - DISTINCT_SHOWN} more distinct messages (narrow by unit / app / match)")
    report.data["entries"] = len(selected)
    report.data["levels"] = dict(levels)
    report.data["distinct"] = [{"count": g["count"], "level": PRIORITIES[g["level"]], "source": g["source"],
                                "message": redact_text(g["example"])[:300]} for g in ordered[:DISTINCT_SHOWN]]
    for label, pattern in KNOWN_PATTERNS:
        hits = [entry for entry in selected if pattern.search(entry.message)]
        if hits:
            report.flag(f"{label}: {len(hits)} entries, e.g. {hits[-1].source}: "
                        f"{redact_text(hits[-1].message)[:200]}")


# --------------------------------------------------------------------------- #
# Collection
# --------------------------------------------------------------------------- #

def journal_argv(since: float, max_level: int, unit: str = "", boot: str = "", user: bool = False,
                 kernel: bool = False, limit: int = MAX_ENTRIES) -> list[str]:
    argv = ["journalctl", "-o", "json", "--no-pager", "-q", "-p", str(max_level), "-n", str(limit)]
    if boot:
        argv += ["-b", boot]
    else:
        argv += ["--since", f"@{int(since)}"]
    if user:
        argv.append("--user")
    if unit:
        argv += ["-u", unit]
    if kernel:
        argv.append("-k")
    return argv


def collect_linux(report: Report, hours: float, max_level: int, unit: str, match: str) -> None:
    since = time.time() - hours * 3600
    if commands.which("journalctl"):
        result = commands.run(journal_argv(since, max_level, unit), timeout=60)
        if report.command(result, "system journal", "journalctl"):
            summarise(report, parse_journal_json(result.stdout), max_level, match)
            return
    for path in ("/var/log/syslog", "/var/log/messages"):
        text = _tail(path)
        if text is None:
            continue
        report.source(f"{path} (last {SYSLOG_TAIL_BYTES // 1024 // 1024} MB)")
        report.used(path)
        entries = [entry for entry in parse_syslog(text) if entry.time >= since or not entry.time]
        if unit:
            entries = [entry for entry in entries if unit.removesuffix(".service") in entry.source]
        summarise(report, entries, max_level, match)
        return
    report.skip("logs", "neither journalctl nor a readable /var/log/syslog or /var/log/messages")


def _tail(path: str) -> str | None:
    try:
        with open(path, "rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - SYSLOG_TAIL_BYTES))
            return handle.read().decode("utf-8", errors="replace")
    except OSError:
        return None


def windows_script(hours: float, max_level: int, provider: str = "") -> str:
    levels = sorted({level for level, syslog in WINDOWS_LEVELS.items() if level in (1, 2, 3, 4)
                     and syslog <= max_level}) or [1, 2]
    filters = (f"@{{LogName=@('System','Application'); Level=@({','.join(map(str, levels))}); "
               f"StartTime=(Get-Date).AddHours(-{hours:g})")
    if provider:
        filters += f"; ProviderName={commands.ps_quote(provider)}"
    filters += "}"
    return (f"Get-WinEvent -FilterHashtable {filters} -MaxEvents {MAX_ENTRIES} -ErrorAction SilentlyContinue | "
            "ForEach-Object { [pscustomobject]@{time=$_.TimeCreated.ToString('o'); level=$_.Level; "
            "provider=$_.ProviderName; id=$_.Id; log=$_.LogName; message=(($_.Message -split \"`n\")[0])} } | "
            "ConvertTo-Json -Compress")


def collect_windows(report: Report, hours: float, max_level: int, app: str, match: str) -> None:
    result = commands.run_powershell(windows_script(hours, max_level, app), timeout=90)
    if not report.command(result, "Windows event log", "Get-WinEvent"):
        return
    try:
        entries = parse_winevent_json(result.stdout)
    except ValueError:
        report.skip("Windows event log", "unreadable output")
        return
    summarise(report, entries, max_level, match)


def macos_predicate(max_level: int, process: str = "") -> str:
    types = ["messageType == fault"] + (["messageType == error"] if max_level >= 3 else [])
    predicate = "(" + " OR ".join(types) + ")"
    if process:
        predicate += f' AND process == "{process}"'
    return predicate


def collect_macos(report: Report, hours: float, max_level: int, process: str, match: str) -> None:
    argv = ["log", "show", "--style", "ndjson", "--last", f"{max(1, round(hours * 60))}m", "--predicate",
            macos_predicate(max_level, process)]
    result = commands.run(argv, timeout=120)
    if report.command(result, "unified log", "log show"):
        summarise(report, parse_log_ndjson(result.stdout), max_level, match)


def collect(os_name: str, hours: float = 2.0, priority: str = "warning", unit: str = "", match: str = "") -> Report:
    report = Report("sys_logs", os_name)
    hours = clamp_hours(hours)
    max_level = priority_level(priority)
    unit = unit.strip()
    pattern = PROCESS_PATTERN if os_name != "linux" else UNIT_PATTERN
    if unit and not pattern.match(unit):
        report.skip("filter", f"'{unit[:60]}' is not a valid unit / app name")
        return report
    report.fact(f"window: the last {hours:g} h, level {PRIORITIES[max_level]} or worse"
                + (f", source {unit}" if unit else ""))
    if os_name == "windows":
        collect_windows(report, hours, max_level, unit, match)
    elif os_name == "macos":
        collect_macos(report, hours, max_level, unit, match)
    else:
        collect_linux(report, hours, max_level, unit, match)
    return report
