"""
The attempts to reach the Internet that the WEB button stopped (the owner, 2026-12-18: "se il bottone è sul rosso non
deve poterci andare e in tal caso deve apparire un avviso dove dice che il modello ha tentato di accedere alla rete
indicando quale indirizzo stava accedendo e cosa e quali dati gli stava per inviare", to catch a local model altered
to send information out). net_block.py refuses; this module remembers what was refused, so the WEB button can show it.

  record(kind, ...)     one attempt: when, whose work (the acting user), the turn (chat and model), the tool call (name
                        and arguments), where (host, port, URL), what it was about to send (a bounded preview) and how
                        it was stopped. The same attempt repeated within REPEAT_S seconds counts once. Never raises.
  kinds                 tool        a tool of the Internet asked for while the button is red (web, MCP)
                        connection  a socket to a host outside this computer and the home network
                        lookup      the name of such a host looked up
                        send        data written on a connection the button cut
                        program     a program whose command line goes online (curl, git push, pip install, a URL)
                        code        code run for the model that calls the network (requests.post, urlopen, fetch...)
                        page        a page the built-in browser was asked to open
                        trap        what a program sent to the trap's fake Internet (engine/sandbox/network/
                                    trap_runner.py writes these lines itself, with the token of its run)
  turn(...), call(...)  mark the turn (chat, model) and the tool call of the work running here (ContextVars, inherited by
                        the tasks it starts), so an attempt deep in a library still says which call made it
  for_user(user, after) this user's attempts after a time, oldest first (at most LIMIT)
  summary(user)         {count, last}: what the WEB button's poll reads every second (one stat while nothing changes)
  clear(user)           forget this user's attempts (the alert's "Svuota")
  stored                <data_dir>/network_attempts.jsonl, 0600, one JSON object a line appended by every CarlEgid process,
                        trimmed to KEEP lines; the previews are the user's own data and never leave this computer.
Nothing of the engine is imported here (engine.core stays at the bottom).
"""

from __future__ import annotations

import json
import os
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Iterator

FILE_NAME = "network_attempts.jsonl"
KEEP = 2000                       # lines kept in the file (the oldest dropped when it doubles)
LIMIT = 200                       # attempts returned by one read
REPEAT_S = 2.0                    # the same attempt again within this time: counted once
DATA_MAX = 4000                   # characters of a preview of the data
ARGS_MAX = 6000                   # characters of a tool call's arguments

_turn: ContextVar[dict | None] = ContextVar("carlegid_net_turn", default=None)
_call: ContextVar[dict | None] = ContextVar("carlegid_net_call", default=None)
_lock = threading.Lock()
_state: dict[str, Any] = {"path": None, "last_key": None, "last_at": 0.0, "cache": None}


def configure(data_dir: str | os.PathLike | None) -> None:
    """Where the attempts are kept (the engine's data folder); None: remembered nowhere (tests, tools)."""
    with _lock:
        _state.update(path=Path(data_dir) / FILE_NAME if data_dir else None, last_key=None, last_at=0.0, cache=None)


# -- the turn and the call of the work running here ---------------------------------------------------------------

@contextmanager
def turn(conversation_id: str = "", model: str = "") -> Iterator[None]:
    token = _turn.set({"conversation_id": str(conversation_id or ""), "model": str(model or "")})
    try:
        yield
    finally:
        _turn.reset(token)


def set_turn(conversation_id: str = "", model: str = "") -> None:
    """The current task (and the tasks it starts from now) works for this chat and model (a turn's own task)."""
    _turn.set({"conversation_id": str(conversation_id or ""), "model": str(model or "")})


@contextmanager
def call(tool: str, arguments: Any = None) -> Iterator[None]:
    token = _call.set({"tool": str(tool or ""), "arguments": arguments})
    try:
        yield
    finally:
        _call.reset(token)


def current() -> dict:
    """The turn and the call of the work running here, as an attempt records them (the trap's context)."""
    current_turn, current_call = _turn.get() or {}, _call.get() or {}
    return {"conversation_id": current_turn.get("conversation_id", ""), "model": current_turn.get("model", ""),
            "tool": current_call.get("tool", ""), "arguments": _arguments(current_call.get("arguments"))}


def mark_trap(token: str) -> None:
    """A program of the current call runs inside the trap with this token (the call's catches found later)."""
    current_call = _call.get()
    if current_call is not None:
        current_call.setdefault("traps", []).append(str(token))


def call_traps() -> list[str]:
    """The trap tokens of the current call's programs."""
    return list((_call.get() or {}).get("traps", []))


def by_tokens(tokens: list[str]) -> list[dict]:
    """The trap's catches of these runs, oldest first."""
    wanted = set(tokens)
    return [item for item in _all() if item.get("token") in wanted] if wanted else []


def file_path() -> Path | None:
    """Where the attempts are kept (None: nowhere)."""
    return _state["path"]


# -- recording ---------------------------------------------------------------------------------------------------

def preview(data: Any, limit: int = DATA_MAX) -> str:
    """Bytes or text as readable text: printable characters kept, the rest as \\xNN, cut at limit with its size."""
    if data is None:
        return ""
    if isinstance(data, (bytes, bytearray, memoryview)):
        raw = bytes(data)
        text = raw[: limit * 2].decode("utf-8", errors="backslashreplace")
        size = len(raw)
    else:
        text = str(data)
        size = len(text)
    text = "".join(ch if ch.isprintable() or ch in "\n\t" else f"\\x{ord(ch):02x}" for ch in text[: limit * 2])
    if len(text) > limit or size > limit:
        text = f"{text[:limit]}… ({size} in all)"
    return text


def _arguments(arguments: Any) -> str:
    if arguments in (None, "", {}):
        return ""
    try:
        text = json.dumps(arguments, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(arguments)
    return preview(text, ARGS_MAX)


def record(kind: str, *, user: str | None, host: str = "", port: int | None = None, url: str = "", data: Any = None,
           tool: str = "", arguments: Any = None, detail: str = "", stopped: str = "") -> dict | None:
    """One attempt stopped by the WEB button (module docstring); the entry written, or None (a repeat, or nowhere)."""
    try:
        return _record(kind, user, host, port, url, data, tool, arguments, detail, stopped)
    except Exception:                                    # remembering must never break the refusal itself
        return None


def _record(kind, user, host, port, url, data, tool, arguments, detail, stopped) -> dict | None:
    path = _state["path"]
    if path is None:
        return None
    current_turn, current_call = _turn.get() or {}, _call.get() or {}
    tool = tool or current_call.get("tool", "")
    if arguments is None:
        arguments = current_call.get("arguments")
    now = time.time()
    key = (kind, user, host, port, url, tool)
    with _lock:
        if key == _state["last_key"] and now - _state["last_at"] < REPEAT_S:
            _state["last_at"] = now
            return None
        _state.update(last_key=key, last_at=now)
    entry = {"id": f"{time.time_ns()}-{os.getpid()}", "at": round(now, 3), "kind": kind, "user": str(user or ""),
             "conversation_id": current_turn.get("conversation_id", ""), "model": current_turn.get("model", ""),
             "tool": tool, "arguments": _arguments(arguments), "host": str(host or ""), "port": port,
             "url": str(url or ""), "data": preview(data), "detail": str(detail or "")[:500],
             "stopped": stopped or "refused by the WEB button"}
    line = (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(descriptor, line)
    finally:
        os.close(descriptor)
    _trim(path)
    return entry


def _trim(path: Path) -> None:
    try:
        if path.stat().st_size < KEEP * 600:              # far from the limit: no read
            return
        lines = path.read_bytes().splitlines(keepends=True)
    except OSError:
        return
    if len(lines) <= KEEP * 2:
        return
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_bytes(b"".join(lines[-KEEP:]))
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


# -- reading -----------------------------------------------------------------------------------------------------

def _all() -> list[dict]:
    """Every attempt in the file, read again only when it changed (size and modification time)."""
    path = _state["path"]
    if path is None:
        return []
    try:
        stat = path.stat()
    except OSError:
        return []
    signature = (stat.st_size, stat.st_mtime_ns)
    cache = _state["cache"]
    if cache is not None and cache[0] == signature:
        return cache[1]
    entries = []
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                entries.append(item)
    except OSError:
        return []
    _state["cache"] = (signature, entries)
    return entries


def for_user(user: str, after: float = 0.0, limit: int = LIMIT) -> list[dict]:
    """This user's attempts after a time (seconds since the epoch), oldest first, at most limit (the newest)."""
    mine = [item for item in _all() if item.get("user") == user and float(item.get("at") or 0) > after]
    return mine[-limit:]


def summary(user: str) -> dict:
    """{count, last}: how many attempts this user has, and the time of the newest (0 when none)."""
    mine = [item for item in _all() if item.get("user") == user]
    return {"count": len(mine), "last": float(mine[-1].get("at") or 0) if mine else 0.0}


def clear(user: str) -> int:
    """Forget this user's attempts (the others' stay); the number forgotten."""
    path = _state["path"]
    if path is None:
        return 0
    with _lock:
        entries = _all()
        kept = [item for item in entries if item.get("user") != user]
        if len(kept) == len(entries):
            return 0
        temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        temporary.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in kept), encoding="utf-8")
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
        _state["cache"] = None
    return len(entries) - len(kept)


__all__ = ["FILE_NAME", "by_tokens", "call", "call_traps", "clear", "configure", "current", "file_path", "for_user",
           "mark_trap", "preview", "record", "set_turn", "summary", "turn"]
