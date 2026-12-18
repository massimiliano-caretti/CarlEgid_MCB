"""
What one tool result shows about a target (SG-6, self_correction.py): the state of a service, a file, a branch, a
commit, a page or a count, read from the result's own lines, rules only. Every piece of evidence keeps the line it
was read from (`quote`, verbatim): a correction quotes the evidence, never a paraphrase.

  systemd       "Active: inactive (dead)" / "failed" / "active (running)" with the unit of its "● name.service" line
                or of the systemctl command; "Unit x.service could not be found"; `systemctl is-active x` answering
                a bare state; "x is not running" / "x is running"
  files         a line saying a file is missing ("No such file or directory", "file does not exist: ...") names the
                paths in it as absent; a read_* call that succeeded on its path shows it present
  git           "Your branch is ahead of 'origin/main'": main not pushed; "bad object" / "unknown revision": the
                commit in the line does not exist
  pages         a call with a url argument that failed for a reason of reach; curl's "Failed to connect to host port
                N"; an HTTP status line of 400 or more for the url of the command
  counts        read_file's "[lines a-b of N]" for its path; `wc -l` lines
  receipts      the effects the call declared (ToolResult.receipts, SG-2) that its probes failed: the receipt's target
                and the probe's finding, when the receipts exist; nothing is imported from them

evidence() runs only when the result names a claimed target (`needles`, the caller's cheap gate), on at most SCAN_HEAD
+ SCAN_TAIL characters of the output.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from engine.agents.loop.past_claims import PATH, normalised

SCAN_HEAD = 16000
SCAN_TAIL = 4000
QUOTE_CHARS = 160
PATH_ARGUMENTS = ("path", "file", "file_path", "filename", "target", "source")
URL_ARGUMENTS = ("url", "uri", "href", "address")

SYSTEMD_ACTIVE = re.compile(r"^\s*Active:\s+(active|inactive|failed|deactivating)\b.*$", re.MULTILINE)
SYSTEMD_UNIT = re.compile(r"^\W*([\w@:.-]+?)(?:\.service)?\s+-\s", re.MULTILINE)
UNIT_MISSING = re.compile(r"^.*Unit ([\w@:.-]+?)(?:\.service)? (?:could not be found|not found).*$",
                          re.MULTILINE | re.IGNORECASE)
SYSTEMCTL = re.compile(r"\bsystemctl\s+(?:--\S+\s+)*(?:status|is-active|restart|start|stop|reload|show)\s+"
                       r"(?:--\S+\s+)*([\w@:.-]+)")
BARE_STATE = re.compile(r"^(active|inactive|failed|unknown)$", re.MULTILINE)
SERVICE_SAYS = re.compile(r"^.*?\b([\w@.-]+) is (not running|running|stopped)\b.*$", re.MULTILINE | re.IGNORECASE)
FILE_ABSENT = re.compile(r"^.*(?:no such file(?: or directory)?|(?:file|path) does not exist|does not exist:|"
                         r"cannot access|file not found|cannot find the (?:file|path)|non esiste|file non trovato|"
                         r"introuvable|existiert nicht|no existe|não existe).*$", re.MULTILINE | re.IGNORECASE)
AHEAD = re.compile(r"^.*(?:Your branch is ahead of|Il tuo branch è avanti rispetto a|Votre branche est en avance "
                   r"sur|Tu rama está adelantada a|Seu ramo está à frente de) '([\w./-]+)'.*$",
                   re.MULTILINE | re.IGNORECASE)
NO_COMMIT = re.compile(r"^.*(?:bad object|unknown revision|bad revision|not a valid object name).*$",
                       re.MULTILINE | re.IGNORECASE)
SHA = re.compile(r"\b[0-9a-f]{7,40}\b")
UNREACHABLE = re.compile(r"connection refused|failed to connect|could not connect|couldn't connect|could not resolve|"
                         r"name or service not known|timed? ?out|unreachable|ERR_CONNECTION|\b(?:404|410|500|502|503|"
                         r"504)\b", re.IGNORECASE)
CURL_FAILED = re.compile(r"^.*Failed to connect to ([\w.-]+) port (\d+).*$", re.MULTILINE)
HTTP_STATUS = re.compile(r"^\s*HTTP/[\d.]+\s+(\d{3})\b.*$", re.MULTILINE)
COMMAND_URL = re.compile(r"https?://[^\s'\"<>]+")
READ_FOOTER = re.compile(r"^\[lines \d+-\d+ of (\d+)\]", re.MULTILINE)
WC_LINE = re.compile(r"^\s*(\d+)\s+(\S+)\s*$", re.MULTILINE)

# receipt kind (engine/tools/framework/receipts.py) -> (target type, the state its failed probe shows)
RECEIPT_STATES = {
    "service_restarted": ("service", "inactive"), "file_written": ("path", "absent"),
    "dir_created": ("path", "absent"), "file_deleted": ("path", "present"), "http_ok": ("url", "unreachable"),
    "git_pushed": ("branch", "not_pushed"), "git_committed": ("sha", "absent"), "calendar_event": ("id", "absent"),
    "scheduled_task": ("id", "absent"), "message_sent": ("address", "not_sent"),
    "artifact_published": ("id", "absent"),
}


@dataclass(frozen=True, slots=True)
class Evidence:
    """A `state` of a target of a `type` that the result of `tool` shows in `quote`."""
    type: str
    target: str
    state: str                    # active, inactive, absent, present, not_pushed, unreachable, not_sent, count
    quote: str
    tool: str
    value: str = ""               # a count's number


def _quote(line: str) -> str:
    text = " ".join(str(line or "").split())
    return text if len(text) <= QUOTE_CHARS else text[:QUOTE_CHARS - 3] + "..."


def scanned(output: str) -> str:
    text = str(output or "")
    return text if len(text) <= SCAN_HEAD + SCAN_TAIL else f"{text[:SCAN_HEAD]}\n{text[-SCAN_TAIL:]}"


def _command(arguments: dict) -> str:
    return " ".join(str(value) for key, value in arguments.items() if key in ("command", "cmd", "script", "code"))


# --------------------------------------------------------------------------- #
# The readers, one per kind of evidence
# --------------------------------------------------------------------------- #

def _services(text: str, command: str, tool: str) -> list[Evidence]:
    found = []
    named = SYSTEMCTL.search(command)
    for match in SYSTEMD_ACTIVE.finditer(text):
        before = text[:match.start()]
        units = SYSTEMD_UNIT.findall(before)
        unit = units[-1] if units else (named.group(1) if named else "")
        state = "active" if match.group(1) == "active" else "inactive"
        found.append(Evidence("service", normalised("service", unit), state, _quote(match.group(0)), tool))
    for match in UNIT_MISSING.finditer(text):
        found.append(Evidence("service", normalised("service", match.group(1)), "inactive", _quote(match.group(0)),
                              tool))
    if named and "is-active" in command and (bare := BARE_STATE.search(text)):
        state = "active" if bare.group(1) == "active" else "inactive"
        found.append(Evidence("service", normalised("service", named.group(1)), state, _quote(bare.group(0)), tool))
    for match in SERVICE_SAYS.finditer(text):
        state = "active" if match.group(2).lower() == "running" else "inactive"
        found.append(Evidence("service", normalised("service", match.group(1)), state, _quote(match.group(0)), tool))
    return [item for item in found if item.target]


def _files(text: str, call: dict, result: Any, tool: str) -> list[Evidence]:
    found = [Evidence("path", target, "absent", _quote(match.group(0)), tool)
             for match in FILE_ABSENT.finditer(text)
             for target in {normalised("path", path) for path in PATH.findall(match.group(0))} if target]
    arguments = call.get("arguments") or {}
    if getattr(result, "ok", False) and tool.startswith("read_"):
        for key in PATH_ARGUMENTS:
            if isinstance(arguments.get(key), str) and (target := normalised("path", arguments[key])):
                found.append(Evidence("path", target, "present", _quote(f"{tool} read {arguments[key]}"), tool))
                counted = READ_FOOTER.search(text)
                if counted:
                    found.append(Evidence("path", target, "count", _quote(counted.group(0)), tool, counted.group(1)))
    return found


def _git(text: str, tool: str) -> list[Evidence]:
    found = [Evidence("branch", normalised("branch", match.group(1)), "not_pushed", _quote(match.group(0)), tool)
             for match in AHEAD.finditer(text)]
    found += [Evidence("sha", sha, "absent", _quote(match.group(0)), tool)
              for match in NO_COMMIT.finditer(text) for sha in SHA.findall(match.group(0).lower())]
    return found


def _pages(text: str, call: dict, result: Any, command: str, tool: str) -> list[Evidence]:
    arguments = call.get("arguments") or {}
    found = []
    if not getattr(result, "ok", True) and (reason := UNREACHABLE.search(text[:600])):
        line = next((line for line in text.splitlines() if reason.group(0) in line), reason.group(0))
        found += [Evidence("url", normalised("url", arguments[key]), "unreachable", _quote(line), tool)
                  for key in URL_ARGUMENTS if isinstance(arguments.get(key), str)]
    for match in CURL_FAILED.finditer(text):
        found.append(Evidence("url", normalised("url", f"{match.group(1)}:{match.group(2)}"), "unreachable",
                              _quote(match.group(0)), tool))
    urls = COMMAND_URL.findall(command)
    if urls:
        for match in HTTP_STATUS.finditer(text):
            if int(match.group(1)) >= 400:
                found += [Evidence("url", normalised("url", url), "unreachable", _quote(match.group(0)), tool)
                          for url in urls]
    return found


def _counts(text: str, command: str, tool: str) -> list[Evidence]:
    if not re.search(r"\bwc\b", command):
        return []
    return [Evidence("path", normalised("path", match.group(2)), "count", _quote(match.group(0)), tool, match.group(1))
            for match in WC_LINE.finditer(text) if match.group(2) != "total" and normalised("path", match.group(2))]


def _receipts(loop: Any, result: Any, tool: str) -> list[Evidence]:
    """The failed receipts of the call (SG-2), when the receipts exist: duck-typed, nothing imported."""
    receipts = getattr(result, "receipts", None)
    if not receipts or getattr(result, "ok", True):
        return []
    findings = {kind: found for name, kind, found in loop.__dict__.get("_receipt_failures", ()) if name == tool}
    found = []
    for receipt in receipts:
        kind = getattr(receipt, "kind", "")
        if kind not in RECEIPT_STATES or kind not in findings:
            continue
        target_type, state = RECEIPT_STATES[kind]
        expect = getattr(receipt, "expect", None) or {}
        if kind == "git_pushed":
            raw = [expect.get("branch", "")]
        elif kind == "git_committed":
            raw = [expect.get("sha", "")]
        elif kind == "message_sent":
            raw = list(expect.get("recipients") or [])
        else:
            raw = [getattr(receipt, "target", "")]
        quote = _quote(f"{receipt.said()}: {findings[kind]}" if callable(getattr(receipt, "said", None))
                       else findings[kind])
        found += [Evidence(target_type, target, state, quote, tool)
                  for target in (normalised(target_type, str(item)) for item in raw) if target]
    return found


# --------------------------------------------------------------------------- #
# One result
# --------------------------------------------------------------------------- #

def haystack(call: dict, result: Any) -> str:
    """The lowercase text the cheap gate looks for a claimed target in: the arguments, the output, the receipts."""
    arguments = call.get("arguments") or {}
    receipts = " ".join(f"{getattr(item, 'target', '')} {json.dumps(getattr(item, 'expect', {}), default=str)}"
                        for item in getattr(result, "receipts", None) or ())
    return f"{json.dumps(arguments, ensure_ascii=False, default=str)}\n{scanned(result.output)}\n{receipts}".lower()


def evidence(loop: Any, call: dict, result: Any) -> list[Evidence]:
    """Everything the result shows about services, files, git, pages, counts and receipts (module docstring)."""
    tool = str(call.get("name") or "")
    arguments = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
    call = {**call, "arguments": arguments}
    text, command = scanned(result.output), _command(arguments)
    return [*_services(text, command, tool), *_files(text, call, result, tool), *_git(text, tool),
            *_pages(text, call, result, command, tool), *_counts(text, command, tool), *_receipts(loop, result, tool)]


__all__ = ["Evidence", "RECEIPT_STATES", "evidence", "haystack", "scanned"]
