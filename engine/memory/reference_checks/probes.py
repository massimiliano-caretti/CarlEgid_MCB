"""
The probes of the references a memory names (SG-8): does the file still exist, the function still sit in its file,
the setting still have that value, the program still sit on this computer, the local address still answer?

    probe(reference, context)            Finding | None for a file, function, setting or program reference: None when
                                         it cannot be one here (a relative path no known folder starts with, a dotted
                                         name of no module of a known folder); stat calls and a cached read, no network
    probe_addresses(references, context) the findings of the addresses: a HEAD to this computer or to a private origin
                                         the owner configured (network.resolve_own_url, pinned), never a public one
                                         (marked "not checked", nothing fetched, no name resolved)
"""

from __future__ import annotations

import asyncio
import dataclasses
import functools
import os
import re
import shutil
import socket
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from engine.memory.reference_checks import patterns as p
from engine.memory.reference_checks.extract import FILE, PROGRAM, SETTING, SYMBOL, Reference

OK, STALE, UNCHECKED = "ok", "stale", "unchecked"
# What the model reads after a stale reference ("[stale: ...]"); the panel translates the codes itself
REASONS = {
    "file_missing": "no longer exists",
    "module_missing": "module {module} not found",
    "symbol_missing": "{name} is no longer in {file}",
    "setting_missing": "this setting no longer exists",
    "setting_changed": "the setting is now {value}",
    "setting_secret_changed": "the setting has another value now",
    "program_missing": "program not found on this computer",
    "url_down": "nothing answers at this address now",
    "url_gone": "the address answers {status}",
}
SOURCE_MAX_BYTES = 2_000_000          # a larger source file is not read: its functions stay unchecked
PROGRAM_TTL_S = 60.0
URL_CONNECT_S = 0.3                   # a local service accepts at once or is down
URL_READ_S = 0.15                     # connected but slow to answer: it is there (a busy Ollama answers in 0.2 s)
GONE_STATUSES = frozenset({404, 410})


@dataclass(frozen=True)
class ProbeContext:
    roots: tuple[Path, ...] = ()              # folders a relative path or a module starts from (project, CarlEgid)
    settings: Any = None                      # the engine's settings (None: keys unchecked)
    local_origins: frozenset[str] = frozenset()   # configured services' origins (network.url_origin)
    files: bool = True                        # the files are on this computer (False: a remote workspace)

    def key(self) -> tuple:
        return self.roots, id(self.settings), self.files


@dataclass(frozen=True)
class Finding:
    kind: str
    ref: str
    status: str                                # ok | stale | unchecked
    code: str = ""
    params: tuple[tuple[str, str], ...] = ()
    start: int = 0                             # the reference's span in the memory's text
    end: int = 0

    def text(self) -> str:
        """The reason in English, for the model ("" when it has none)."""
        template = REASONS.get(self.code, "")
        return template.format(**dict(self.params)) if template else ""

    def to_dict(self) -> dict:
        return {"kind": self.kind, "ref": self.ref, "status": self.status, "code": self.code,
                "params": dict(self.params), "text": self.text()}


def _finding(reference: Reference, state: str, code: str = "", **params: Any) -> Finding:
    return Finding(reference.kind, reference.ref, state, code, tuple((k, str(v)) for k, v in params.items()),
                   reference.start, reference.end)


# --------------------------------------------------------------------------- #
# Files and folders
# --------------------------------------------------------------------------- #

def _exists(path: str | Path) -> bool:
    try:
        return os.path.lexists(path)
    except (OSError, ValueError):
        return False


def _with_tail(path: str, tail: str) -> bool:
    """A last name with spaces: "/home/x/PYTHON" + " CODE/proj" -> "/home/x/PYTHON CODE/proj" (at most 4 words)."""
    words = tail.split()[:4]
    for count in range(1, len(words) + 1):
        candidate = f"{path} {' '.join(words[:count])}".rstrip(p.PATH_TRAILING)
        if _exists(candidate):
            return True
    return False


def resolve_path(raw: str, context: ProbeContext, tail: str = "") -> tuple[str, Path | None]:
    """(OK | STALE | "", the path found): "" when the path cannot be checked here (a relative path no root starts
    with, a Windows path elsewhere)."""
    if not context.files or (len(raw) > 2 and raw[1] == ":" and os.name != "nt"):
        return "", None
    path = os.path.expanduser(raw) if raw.startswith("~") else raw
    if os.path.isabs(path):
        found = _exists(path) or bool(tail and _with_tail(path, tail))
        return (OK, Path(path)) if found else (STALE, None)
    relative = path[2:] if path.startswith("./") else path
    parts = Path(relative).parts
    anchor_parts = list(parts[:next((i for i, part in enumerate(parts) if part != ".."), len(parts)) + 1])
    anchored = [root for root in context.roots if _exists(root.joinpath(*anchor_parts))]
    for root in anchored:
        if _exists(root / relative):
            return OK, root / relative
    return (STALE, None) if anchored else ("", None)


def probe_file(reference: Reference, context: ProbeContext) -> Finding | None:
    state, _ = resolve_path(reference.path, context, reference.tail)
    if not state:
        return None
    return _finding(reference, OK) if state == OK else _finding(reference, STALE, "file_missing")


# --------------------------------------------------------------------------- #
# Functions and classes in their file or module
# --------------------------------------------------------------------------- #

@functools.lru_cache(maxsize=64)
def _source(path: str, mtime_ns: int, size: int) -> str | None:
    if size > SOURCE_MAX_BYTES:
        return None
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def source_text(path: Path) -> str | None:
    """The file's text, read again only when it changed (size and time), None when unreadable or too large."""
    try:
        info = path.stat()
    except OSError:
        return None
    return _source(str(path), info.st_mtime_ns, info.st_size) if path.is_file() else None


@functools.lru_cache(maxsize=512)
def _definition(name: str) -> re.Pattern:
    return re.compile(p.DEFINITION.replace("NAME", re.escape(name)), re.MULTILINE)


def defines(text: str, name: str) -> bool:
    """Every part of "Class.method" is defined in the source text."""
    return all(_definition(part).search(text) for part in name.split(".") if part)


def _module_file(names: list[str], roots: tuple[Path, ...]) -> tuple[str, Path | None, list[str]]:
    """(OK | STALE | "", the module's file, the names left after it) for "pkg.module.function" under the roots."""
    anchored = False
    for root in roots:
        if not ((root / names[0]).is_dir() or (root / f"{names[0]}.py").is_file()):
            continue
        anchored = True
        for count in range(len(names), 0, -1):
            base = root.joinpath(*names[:count])
            for candidate in (Path(f"{base}.py"), base / "__init__.py"):
                if candidate.is_file():
                    return OK, candidate, names[count:]
    return (STALE, None, []) if anchored else ("", None, [])


def probe_symbol(reference: Reference, context: ProbeContext) -> Finding | None:
    if not context.files:
        return None
    if reference.module:
        state, path, left = _module_file(f"{reference.module}.{reference.name}".split("."), context.roots)
        if state == STALE:
            return _finding(reference, STALE, "module_missing", module=reference.module)
        names, file_label = ".".join(left), reference.module
    else:
        state, path = resolve_path(reference.path, context)
        if state == STALE:
            return _finding(reference, STALE, "file_missing")
        names, file_label = reference.name, reference.path
    if not state or path is None:
        return None
    if not names:
        return _finding(reference, OK)                       # the module itself
    text = source_text(path)
    if text is None:
        return _finding(reference, UNCHECKED, "unreadable")
    if defines(text, names):
        return _finding(reference, OK)
    if reference.module and path.name == "__init__.py":     # "pkg.gone.f": the package has no "gone" module any more
        return _finding(reference, STALE, "module_missing", module=reference.module)
    return _finding(reference, STALE, "symbol_missing", name=names, file=file_label)


# --------------------------------------------------------------------------- #
# Settings keys
# --------------------------------------------------------------------------- #

_MISSING = object()


def setting_value(settings: Any, key: str) -> Any:
    """The current value of a dotted key (dataclass fields, mapping keys and plain attributes only, never a property
    or a method), or _MISSING."""
    value = settings
    for part in key.split("."):
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            if part not in {field.name for field in dataclasses.fields(value)}:
                return _MISSING
            value = getattr(value, part)
        elif isinstance(value, dict):
            if part not in value:
                return _MISSING
            value = value[part]
        elif part in getattr(value, "__dict__", {}) and not isinstance(value, type):
            value = vars(value)[part]
        else:
            return _MISSING
    return value


def _claimed(text: str, current: Any, strong: bool) -> tuple[bool, Any]:
    """(the memory states a value comparable with the current one, that value)."""
    word = text.strip().lower()
    if isinstance(current, bool):
        if word in p.TRUE_WORDS or word in p.FALSE_WORDS:
            return True, word in p.TRUE_WORDS
        return False, None
    if isinstance(current, (int, float)):
        try:
            return True, float(word)
        except ValueError:
            return False, None
    if isinstance(current, str) and strong:
        return True, text.strip()
    return False, None


def _same_text(current: str, claimed: str) -> bool:
    """Equal ignoring case; "true" and "on" (or "false" and "off") are the same switch position."""
    current, claimed = current.strip().lower(), claimed.strip().lower()
    for words in (p.TRUE_WORDS, p.FALSE_WORDS):
        if current in words and claimed in words:
            return True
    return current == claimed


def probe_setting(reference: Reference, context: ProbeContext) -> Finding | None:
    if context.settings is None:
        return None
    current = setting_value(context.settings, reference.name)
    if current is _MISSING:
        return _finding(reference, STALE, "setting_missing") if reference.named else None
    comparable, claimed = _claimed(reference.value or "", current, reference.strong) if reference.value else (False, None)
    if not comparable:
        return _finding(reference, OK)
    same = (abs(float(current) - claimed) < 1e-9 if isinstance(claimed, float)
            else _same_text(current, claimed) if isinstance(current, str) else current == claimed)
    if same:
        return _finding(reference, OK)
    if p.SECRET_KEY.search(reference.name):
        return _finding(reference, STALE, "setting_secret_changed")
    shown = str(current).lower() if isinstance(current, bool) else str(current)
    return _finding(reference, STALE, "setting_changed", value=shown[:60] or '""')


# --------------------------------------------------------------------------- #
# Programs
# --------------------------------------------------------------------------- #

_programs: dict[str, tuple[float, bool]] = {}


@functools.lru_cache(maxsize=1)
def _search_path(environment_path: str) -> str:
    extra = [os.path.expanduser(folder) for folder in p.EXTRA_PROGRAM_DIRS]
    return os.pathsep.join([*environment_path.split(os.pathsep), *extra])


def program_found(name: str) -> bool:
    """On PATH or in the usual install folders (cached for PROGRAM_TTL_S)."""
    now = time.monotonic()
    cached = _programs.get(name)
    if cached and now - cached[0] < PROGRAM_TTL_S:
        return cached[1]
    found = shutil.which(name, path=_search_path(os.environ.get("PATH", ""))) is not None
    if len(_programs) > 512:
        _programs.clear()
    _programs[name] = (now, found)
    return found


def probe_program(reference: Reference, context: ProbeContext) -> Finding | None:
    if not context.files:
        return None
    return _finding(reference, OK) if program_found(reference.name) else _finding(reference, STALE, "program_missing")


PROBES = {FILE: probe_file, SYMBOL: probe_symbol, SETTING: probe_setting, PROGRAM: probe_program}


def probe(reference: Reference, context: ProbeContext) -> Finding | None:
    """The finding of a file, function, setting or program reference (addresses: probe_addresses)."""
    try:
        return PROBES[reference.kind](reference, context)
    except (OSError, ValueError, RuntimeError):
        return _finding(reference, UNCHECKED, "unreadable")


# --------------------------------------------------------------------------- #
# Addresses: this computer's services only
# --------------------------------------------------------------------------- #

def _own_name(host: str) -> bool:
    from engine.core.platform.network import is_this_computer

    host = host.lower().strip("[]")
    return (host == "localhost" or host.endswith(".localhost") or is_this_computer(host)
            or host == socket.gethostname().lower())


def is_local_address(url: str, context: ProbeContext) -> bool:
    """An address of this computer, or of a service the owner configured on a private address."""
    from engine.core.platform.network import url_origin

    host = urlsplit(url).hostname or ""
    return bool(host) and (_own_name(host) or url_origin(url) in context.local_origins)


async def probe_addresses(references: list[Reference], context: ProbeContext) -> list[Finding]:
    """The findings of the addresses: public ones "not checked" (never fetched), local ones by a HEAD."""
    findings = [_finding(reference, UNCHECKED, "public_url") for reference in references
                if not is_local_address(reference.ref, context)]
    local = [reference for reference in references if is_local_address(reference.ref, context)]
    if not local:
        return findings
    import httpx

    from engine.core.platform.http_client import make_client
    from engine.core.platform.network import resolve_own_url

    async def own_only(url: str):
        return await resolve_own_url(url, context.local_origins)

    async def head(client, reference: Reference) -> Finding:
        try:
            response = await client.head(reference.ref)
        except PermissionError:
            return _finding(reference, UNCHECKED, "not_local")
        except (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout):
            return _finding(reference, OK)                 # it accepted the connection: something listens there
        except (httpx.HTTPError, OSError):
            return _finding(reference, STALE, "url_down")
        if response.status_code in GONE_STATUSES:
            return _finding(reference, STALE, "url_gone", status=response.status_code)
        return _finding(reference, OK)

    async with make_client("local", check=own_only, timeout=httpx.Timeout(URL_READ_S, connect=URL_CONNECT_S)) as client:
        findings += await asyncio.gather(*(head(client, reference) for reference in local))
    return findings


__all__ = ["Finding", "OK", "PROBES", "ProbeContext", "REASONS", "STALE", "UNCHECKED", "defines", "is_local_address",
           "probe", "probe_addresses", "program_found", "resolve_path", "setting_value", "source_text"]
