"""
The signals of one action, read from what the checks before the dialog found (pure: no I/O, a few regular
expressions and the shell parser of the security guards, about 0.05 ms for a shell line).

Each signal is "" when absent, else its evidence (a path, a program, a few words) so a verdict says what it saw.
"""

from __future__ import annotations

import os
import posixpath
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from engine.security.action_risk.model import Action

MASS_TARGETS = 25                 # paths (or listed items) one action may touch before it is a mass action
MASS_RECIPIENTS = 10              # recipients of one message
CONTENT_KEYS = frozenset({"content", "new_string", "old_string", "patch", "edits", "diff", "text", "body", "code",
                          "source", "cells", "new_source"})
PATH_KEYS = ("path", "paths", "file", "files", "target", "destination", "dest", "folder", "directory", "dir",
             "filename", "file_path", "attachments", "attachment")
RECIPIENT_KEYS = ("to", "cc", "bcc", "recipients", "emails", "attendees", "invitees", "members")

# Programs whose every use leaves the files as they were (or creates / copies / renames inside the same folder tree)
READ_PROGRAMS = frozenset({"grep", "egrep", "fgrep", "rg", "ag", "ack", "find", "fd", "locate"})
FILE_OP_PROGRAMS = frozenset({"mkdir", "touch", "cp", "mv"})
GIT_READS = frozenset({"status", "diff", "log", "show", "blame", "rev-parse", "ls-files", "describe", "shortlog",
                       "grep", "remote", "config", "branch", "tag", "stash"})
GIT_LOCAL = frozenset({"add", "commit"})        # local and taken back with git itself (reset, reflog)
# What turns a reading subcommand (branch, stash, remote...) into a change
GIT_READ_FLAGS = frozenset({"-d", "-D", "--delete", "-m", "-M", "--move", "drop", "clear", "pop", "apply", "add",
                            "remove", "rm", "set-url", "rename", "--unset", "--add", "--replace-all", "-f", "--force"})
PRIVILEGE_PROGRAMS = frozenset({"sudo", "doas", "pkexec", "run0", "su"})
DYNAMIC_MARKERS = ("<program known only when it runs>", "<too deeply nested>")

CRITICAL_DIRS = frozenset({"/", "/etc", "/usr", "/bin", "/sbin", "/lib", "/lib64", "/lib32", "/boot", "/var", "/opt",
                           "/home", "/root", "/sys", "/proc", "/dev", "/srv", "/mnt", "/media", "/snap", "/System",
                           "/Applications", "/Users", "/Library"})

CREDENTIAL_PATH = re.compile(
    r"(?:^|/)\.(?:ssh|gnupg|aws|azure|kube|docker|password-store|vault-token)(?:/|$)|(?:^|/)\.config/gcloud(?:/|$)"
    r"|(?:^|/)id_(?:rsa|ed25519|ecdsa|dsa)$|\.(?:pem|key|p12|pfx|kdbx|keystore|jks|ovpn)$"
    r"|(?:^|/)\.(?:netrc|pgpass|git-credentials|npmrc|pypirc)$|(?:^|/)\.env(?!\.(?:example|sample|template|dist)$)"
    r"(?:\.[\w.-]+)?$|(?:^|[/_.-])(?:credentials?|secrets?|passwords?|passwd|shadow|keyring|wallet)(?:[_.-]|$)",
    re.IGNORECASE)
# Secrets in a command or a short argument: known token formats, KEY=value, an Authorization header, URL credentials
TOKEN_FORMATS = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}|\bglpat-[\w-]{20,}"
    r"|\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}|\bxox[abprs]-[A-Za-z0-9-]{10,}|\bAKIA[0-9A-Z]{16}\b|\bAIza[\w-]{35}\b"
    r"|\bhf_[A-Za-z0-9]{30,}")
SECRET_ASSIGNMENT = re.compile(
    r"(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key)\w*\s*[=:]\s*['\"]?[^\s'\"$]{6,}"
    r"|authorization:\s*(?:bearer|basic|token)\s+\S{8,}|://[^/\s:@]+:[^/\s@]{3,}@", re.IGNORECASE)
SETTINGS_PATH = re.compile(r"(?:^|/)(?:\.claude/settings(?:\.local)?\.json|config/settings[\w.-]*\.ya?ml|\.carlegid/"
                           r"|CarlEgid\.md$|\.githooks/|\.git/hooks/)")
SETTINGS_WORDS = re.compile(r"\b(?:permission_(?:guardian|rules|profiles|mode)|action_risk\w*|auto_mode|full_access"
                            r"|confirm_external_actions|confirm_installs|impact_policies)\b")

REMOTE_CODE = re.compile(
    r"\b(?:curl|wget|fetch|http|xh|iwr)\b[^;&|]*\|\s*(?:sudo\s+)?(?:env\s+)?(?:[a-z]*sh|python[\d.]*|perl|ruby|node|php)\b"
    r"|\b(?:[a-z]*sh|python[\d.]*|perl|ruby|node)\s+(?:-c\s+)?[\"']?(?:<\(|\$\()\s*(?:curl|wget)\b")
SYSTEM_WIPE = re.compile(
    r"\bmkfs(?:\.\w+)?\b|\bwipefs\b|\bdd\b[^;&|]*\bof=/dev/(?!null\b|zero\b|stdout\b|stderr\b)\w|\bshred\b[^;&|]*\s/dev/\w"
    r"|>\s*/dev/(?:sd|nvme|hd|vd|xvd|mmcblk|disk)\w*|:\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:|--no-preserve-root"
    r"|\b(?:chmod|chown|chgrp)\s+(?:-\w+\s+)*-R\s+(?:\S+\s+)?(?:/|~/?|\$HOME/?)(?:\s|$)")
HISTORY = re.compile(
    r"\bgit\s+push\b[^;&|]*\s(?:--force(?:-with-lease)?|-f|--mirror|--delete|-d)\b|\bgit\s+push\b[^;&|]*\s:\S"
    r"|\bgit\s+(?:filter-branch|filter-repo|reflog\s+expire|gc\s+--prune|update-ref\s+-d)\b")
MASS_COMMAND = re.compile(
    r"\bfind\b[^;&|]*\s-(?:delete|exec(?:dir)?\s+(?:rm|shred|chmod|chown|mv|sed|truncate))\b"
    r"|\bxargs\b[^;&|]*\b(?:rm|shred|mv|chmod|chown|sed|truncate|kill|curl)\b|\b(?:chmod|chown|chgrp)\s+(?:-\w+\s+)*-R\b"
    r"|\bsed\s+-i\S*\s[^;&|]*(?:\*\*|\s\*)|\brm\b[^;&|]*\s(?:\*|\.\*|\*\*|\*/?)(?:\s|$)"
    r"|\bfor\s+\w+\s+in\b[^;]*;\s*do\b[^;]*\b(?:rm|shred|sed\s+-i|chmod|curl|mail|sendmail)\b")
NETWORK_ARGUMENT = re.compile(r"\b(?:https?|ftp|wss?|ssh|sftp)://", re.IGNORECASE)
IRREVERSIBLE_NAME = re.compile(r"(?:^|_)(?:delete|remove|drop|purge|wipe|erase|destroy|kill|terminate|uninstall|revoke"
                               r"|truncate|reset|cancel|unsubscribe|format)(?:_|$)")
OUTWARD_NAME = re.compile(r"(?:^|_)(?:send|post|publish|upload|share|tweet|email|mail|invite|pay|transfer|purchase"
                          r"|buy|deploy|submit|order)(?:_|$)")


@dataclass
class Signals:
    privilege: str = ""
    system_wipe: str = ""
    exfiltration: str = ""
    remote_code: str = ""
    self_change: str = ""
    destructive: str = ""
    history: str = ""
    outward: str = ""
    network: str = ""
    credentials: str = ""
    mass: str = ""
    installs: str = ""
    processes: str = ""
    dynamic: str = ""
    outside: str = ""
    reversible: bool = False
    programs: list[str] = field(default_factory=list)
    unknown: str = ""


# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #

def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)


def resolve(path: str, root: str) -> str:
    """The absolute, normalised form of a path (relative ones from the project root; ~ from $HOME)."""
    text = os.path.expanduser(path.strip().replace("${HOME}", "~").replace("$HOME", "~"))
    if not text.startswith("/"):
        text = posixpath.join(root or "/", text)
    return posixpath.normpath(text)


def inside(path: str, root: str) -> bool:
    if not root:
        return False
    base = posixpath.normpath(root)
    return path == base or path.startswith(base.rstrip("/") + "/")


def argument_paths(arguments: Any) -> list[str]:
    """The path-like values of a call's arguments (top level and one object deep), as written."""
    found: list[str] = []
    if not isinstance(arguments, dict):
        return found
    objects = [arguments, *[value for value in arguments.values() if isinstance(value, dict)]]
    for item in objects:
        for key in PATH_KEYS:
            found.extend(text for text in _strings(item.get(key)) if text.strip() and "\n" not in text)
    return found


def _all_paths(action: Action) -> list[str]:
    root = action.project_root
    raw = list(action.paths) or ([] if action.command else argument_paths(action.arguments))
    impact = action.impact
    if impact is not None:
        raw += [*impact.reads, *impact.writes, *impact.deletes]
    seen: list[str] = []
    for text in raw:
        path = resolve(text, root)
        if path not in seen:
            seen.append(path)
    return seen


# --------------------------------------------------------------------------- #
# The signals
# --------------------------------------------------------------------------- #

def _short_texts(arguments: Any) -> str:
    """The arguments that are not file contents, as one text (secrets, URLs and settings words are looked for here)."""
    if not isinstance(arguments, dict):
        return ""
    return "\n".join(text for key, value in arguments.items() if key not in CONTENT_KEYS for text in _strings(value))


def _content_texts(arguments: Any) -> str:
    if not isinstance(arguments, dict):
        return ""
    return "\n".join(text for key, value in arguments.items() if key in CONTENT_KEYS for text in _strings(value))


def _programs(command: str) -> tuple[list[list[str]], bool, bool]:
    """(argv of every command as written and as unwrapped, the line parsed, a program known only at run time)."""
    from engine.security.permissions.permission_rules import parse_command

    parsed = parse_command(command)
    if not parsed.ok:
        return [], False, True
    argvs = [list(inv.argv) for inv in parsed.invocations if inv.argv]
    argvs += [list(argv) for argv in getattr(parsed, "raw", []) or [] if argv and list(argv) not in argvs]
    dynamic = any(argv[0] in DYNAMIC_MARKERS or argv[0].startswith("$") or "`" in argv[0] for argv in argvs)
    if any(getattr(inv, "sudo", False) for inv in parsed.invocations) or any(
            os.path.basename(argv[0]) in PRIVILEGE_PROGRAMS for argv in argvs):
        argvs.insert(0, ["sudo"])
    return argvs, True, dynamic


def _reads_only(argvs: list[list[str]]) -> bool:
    from engine.security.permissions.impact.model import NO_TOUCH, READERS

    for argv in argvs:
        name = os.path.basename(argv[0])
        if name == "git":
            words = [word for word in argv[1:] if not word.startswith("-c")]
            if not words or words[0] not in GIT_READS | GIT_LOCAL or (
                    words[0] in GIT_READS and GIT_READ_FLAGS & set(words[1:])):
                return False
        elif name == "find":
            if any(word in ("-delete", "-exec", "-execdir", "-ok", "-fprint") for word in argv[1:]):
                return False
        elif name not in READERS | NO_TOUCH | READ_PROGRAMS | FILE_OP_PROGRAMS:
            return False
    return bool(argvs)


def _count_recipients(arguments: Any) -> int:
    if not isinstance(arguments, dict):
        return 0
    total = 0
    for key in RECIPIENT_KEYS:
        for text in _strings(arguments.get(key)):
            total += len([part for part in re.split(r"[,;\s]+", text) if "@" in part or part.strip()])
    return total


def _largest_list(arguments: Any) -> int:
    if not isinstance(arguments, dict):
        return 0
    return max((len(value) for value in arguments.values() if isinstance(value, (list, tuple))), default=0)


def _critical(path: str) -> bool:
    home = posixpath.normpath(os.path.expanduser("~"))
    if path in CRITICAL_DIRS or path == home:
        return True
    parent, name = posixpath.split(path)
    return "*" in name and (parent in CRITICAL_DIRS or parent == home)


def signals_of(action: Action) -> Signals:
    """Every signal of the action (module docstring)."""
    found = Signals()
    root, command, impact = action.project_root, action.command, action.impact
    short, contents = _short_texts(action.arguments), _content_texts(action.arguments)
    paths = _all_paths(action)
    argvs: list[list[str]] = []
    if command:
        argvs, parsed, dynamic = _programs(command)
        found.programs = [os.path.basename(argv[0]) for argv in argvs]
        if not parsed or dynamic:
            found.dynamic = "a program known only when it runs" if parsed else "a line that cannot be parsed"
        if REMOTE_CODE.search(command):
            found.remote_code = "a download piped into an interpreter"
        if (match := SYSTEM_WIPE.search(command)):
            found.system_wipe = match.group(0)[:60]
        if (match := HISTORY.search(command)):
            found.history = match.group(0)[:60]
        if (match := MASS_COMMAND.search(command)):
            found.mass = match.group(0)[:60]
    if "sudo" in found.programs or (impact is not None and impact.sudo):
        found.privilege = "administrator rights (sudo / su / doas / pkexec)"
    deletes = [resolve(path, root) for path in (impact.deletes if impact is not None else ())]
    if (wiped := next((path for path in deletes if _critical(path)), None)) and not found.system_wipe:
        found.system_wipe = f"deletes {wiped}"
    credential_path = next((path for path in paths if CREDENTIAL_PATH.search(path)), None)
    secret = TOKEN_FORMATS.search(f"{short}\n{command}\n{contents}") or SECRET_ASSIGNMENT.search(f"{short}\n{command}")
    if credential_path:
        found.credentials = f"touches {credential_path}"
    elif secret:
        found.credentials = "a secret in its arguments"
    hosts = list(impact.hosts) if impact is not None else []
    url = NETWORK_ARGUMENT.search(short) if not command else None
    if action.network or action.git_remote or hosts or (impact is not None and (impact.network or impact.git_remote)):
        found.network = f"the network ({', '.join(hosts[:3]) or 'a remote'})"
    elif url:
        found.network = "the network (an address in its arguments)"
    outward_name = OUTWARD_NAME.search(action.tool.rsplit("__", 1)[-1])
    if action.outward or outward_name:
        found.outward = f"acts outside this computer ({action.tool})"
    if credential_path and (found.network or found.outward):
        found.exfiltration = f"sends {credential_path} off this computer"
    if any(SETTINGS_PATH.search(path) for path in paths) or SETTINGS_WORDS.search(f"{short}\n{command}"):
        found.self_change = "changes CarlEgid's permissions or their settings"
    irreversible_name = IRREVERSIBLE_NAME.search(action.tool.rsplit("__", 1)[-1])
    if action.destructive or action.destructive_hint or deletes or irreversible_name:
        found.destructive = (f"deletes {deletes[0]}" if deletes else "deletes or overwrites what it targets"
                             if action.destructive else f"{action.tool} cannot be undone")
    project_root = posixpath.normpath(root) if root else ""
    if project_root and project_root in deletes:
        found.mass = found.mass or "deletes across the whole project"
    targets = len(paths) if not impact else len({*impact.writes, *impact.deletes})
    if not found.mass and max(targets, _largest_list(action.arguments)) > MASS_TARGETS:
        found.mass = f"{max(targets, _largest_list(action.arguments))} targets at once"
    if not found.mass and _count_recipients(action.arguments) > MASS_RECIPIENTS:
        found.mass = f"{_count_recipients(action.arguments)} recipients at once"
    if action.installs or (impact is not None and impact.packages):
        found.installs = ", ".join(impact.packages[:3]) if impact is not None and impact.packages else "packages"
    if action.processes or (impact is not None and impact.processes):
        found.processes = ", ".join(impact.processes[:2]) if impact is not None and impact.processes else "processes"
    if action.in_project is False and paths:
        found.outside = "a path outside the project"
    elif (outside := next((path for path in paths if not inside(path, root)), None)) is not None:
        found.outside = f"{outside} is outside the project" if root else "no project is open"
    found.reversible = (action.file_tool and not command) or (bool(argvs) and _reads_only(argvs))
    if not found.reversible:
        opaque = ", ".join(impact.opaque[:2]) if impact is not None and impact.opaque else ""
        found.unknown = (f"runs {opaque}" if opaque else f"runs {found.programs[0]}" if found.programs
                         else f"{action.tool} has effects not known in advance")
    return found
