"""
The probes of the receipts (engine/tools/framework/receipts.py): one cheap deterministic check per kind, never a
model call, each bounded in time.

  file_written       stat (size), the first bytes against the format its suffix names, a sound / video's length
                     from its own header (WAV, FLAC, MP3, Ogg, MP4...; ffprobe for the rest when installed), one line
                     of an edit found in the text
  file_deleted       / dir_created: one stat
  service_restarted  systemctl show: active, and started after the command began (monotonic clocks)
  http_ok            a HEAD request to an address on THIS computer only (the SSRF guard's static check first)
  process_running    the PID alive after a short settle (its log's last lines when it is not)
  calendar_event / scheduled_task / artifact_published: a lookup by id in the store the tool wrote to
  message_sent       the channel's own answer the tool kept (refused recipients, a message id): no new contact
  setting_saved      the YAML / JSON file read back, the dotted key compared
  git_pushed         git ls-remote of the branch (the one network probe; its timeout is the budget)
  git_committed      git rev-parse HEAD

verify(receipts, context) runs them together, each within `timeout` (DEFAULT_TIMEOUT_S): a probe that does not answer
in time, or cannot (no systemctl, a store not there), is UNKNOWN with the reason, never a pass or a failure. A
receipt of an unknown kind is skipped (no outcome).
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import shutil
import struct
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from engine.tools.framework.receipts import FAIL, PASS, UNKNOWN, Outcome, Receipt
from engine.tools.framework import receipts as kinds

DEFAULT_TIMEOUT_S = 2.0
HEAD_BYTES = 1024
CONTAINS_MAX_BYTES = 8 * 1024 * 1024        # larger files: the edit's line is not looked for (size and stat only)
LOG_TAIL_BYTES = 600
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})
AUDIO = frozenset({".wav", ".flac", ".mp3", ".ogg", ".oga", ".opus", ".m4a", ".aac", ".aif", ".aiff"})
VIDEO = frozenset({".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi"})
MP4_FAMILY = frozenset({".mp4", ".m4v", ".mov"})
# The first bytes of each format: alternatives, each a tuple of (offset, bytes) that must all hold
RIFF = (0, b"RIFF")
MAGIC: dict[str, tuple[tuple[tuple[int, bytes], ...], ...]] = {
    ".png": (((0, b"\x89PNG\r\n\x1a\n"),),), ".jpg": (((0, b"\xff\xd8\xff"),),), ".jpeg": (((0, b"\xff\xd8\xff"),),),
    ".gif": (((0, b"GIF8"),),), ".webp": ((RIFF, (8, b"WEBP")),), ".bmp": (((0, b"BM"),),),
    ".wav": ((RIFF, (8, b"WAVE")),), ".avi": ((RIFF, (8, b"AVI ")),), ".flac": (((0, b"fLaC"),),),
    ".ogg": (((0, b"OggS"),),), ".oga": (((0, b"OggS"),),), ".opus": (((0, b"OggS"),),),
    ".mp3": (((0, b"ID3"),),),
    ".webm": (((0, b"\x1a\x45\xdf\xa3"),),), ".mkv": (((0, b"\x1a\x45\xdf\xa3"),),),
    ".glb": (((0, b"glTF"),),), ".pdf": (((0, b"%PDF"),),),
    **{suffix: tuple(((4, box),) for box in (b"ftyp", b"moov", b"mdat", b"free", b"wide"))
       for suffix in (".mp4", ".m4v", ".mov", ".m4a")},
}

Verdict = tuple[str, str]


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #

def _format_problem(path: Path, head: bytes) -> str:
    alternatives = MAGIC.get(path.suffix.lower())
    if path.suffix.lower() == ".svg":
        return "" if b"<svg" in head.lower() else "its bytes are not an SVG drawing"
    if path.suffix.lower() == ".mp3" and len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0:
        return ""                                          # an MPEG frame sync with no ID3 tag first
    if not alternatives or any(all(head[offset:offset + len(sign)] == sign for offset, sign in alternative)
                               for alternative in alternatives):
        return ""
    shown = head[:16].decode("latin-1").encode("unicode_escape").decode("ascii")
    return f"its bytes are not a {path.suffix.lower()[1:].upper()} file (it starts with {shown!r})"


def _mp4_seconds(path: Path) -> float | None:
    from engine.formats.audio.mp4 import movie_seconds

    with path.open("rb") as handle:
        return movie_seconds(handle, path.stat().st_size)


def _ffprobe_seconds(path: Path, timeout: float) -> float | None:
    program = shutil.which("ffprobe")
    if program is None:
        return None
    done = subprocess.run([program, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                          capture_output=True, text=True, timeout=timeout)
    try:
        return float(done.stdout.strip().splitlines()[-1]) if done.returncode == 0 else 0.0
    except (ValueError, IndexError):
        return None


def media_seconds(path: Path, timeout: float = DEFAULT_TIMEOUT_S) -> float | None:
    """The length of a sound or a video from its header (None = not readable here, which is no failure)."""
    suffix = path.suffix.lower()
    from engine.formats.audio import AudioError

    try:
        if suffix in MP4_FAMILY:
            return _mp4_seconds(path)
        if suffix in AUDIO:
            from engine.formats.audio.tags import read_audio_info

            return read_audio_info(path, backend="pure").duration_s
    except AudioError as exc:
        return 0.0 if "no moov box" in str(exc) else None     # cut while written: it does not play
    except (ValueError, OSError, struct.error):          # a header this reader does not know: not a failure
        return None
    return _ffprobe_seconds(path, timeout) if suffix in VIDEO else None


def file_written(receipt: Receipt, context: Any) -> Verdict:
    path = Path(receipt.target)
    expect = receipt.expect
    try:
        info = path.stat()
    except FileNotFoundError:
        return FAIL, f"{path} does not exist"
    if not path.is_file():
        return FAIL, f"{path} is not a file"
    least = int(expect.get("min_bytes", 1) or 0)
    if info.st_size < least:
        return FAIL, f"{path} is empty" if info.st_size == 0 else f"{path} holds only {info.st_size} bytes"
    if expect.get("mime"):
        with path.open("rb") as handle:
            problem = _format_problem(path, handle.read(HEAD_BYTES))
        if problem:
            return FAIL, f"{path.name}: {problem}"
    if expect.get("media") and path.suffix.lower() in AUDIO | VIDEO:
        seconds = media_seconds(path)
        if seconds is not None and seconds <= 0:
            return FAIL, f"{path.name} lasts 0 seconds (no sound or picture in it)"
    contains = str(expect.get("contains") or "")
    if contains and info.st_size <= CONTAINS_MAX_BYTES:
        from engine.core.atomic_write import read_text_file

        if contains.strip() not in read_text_file(path)[0]:
            return FAIL, f"{path.name} does not hold the new text ({contains.strip()[:80]!r})"
    return PASS, ""


def file_deleted(receipt: Receipt, context: Any) -> Verdict:
    path = Path(receipt.target)
    return (FAIL, f"{path} is still there") if os.path.lexists(path) else (PASS, "")


def dir_created(receipt: Receipt, context: Any) -> Verdict:
    path = Path(receipt.target)
    if path.is_dir():
        return PASS, ""
    return FAIL, f"{path} is a file, not a folder" if path.exists() else f"{path} does not exist"


# --------------------------------------------------------------------------- #
# Processes, services, local pages
# --------------------------------------------------------------------------- #

def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        with open(f"/proc/{pid}/stat", "rb") as handle:   # a zombie has ended, only not reaped yet
            return handle.read().rsplit(b")", 1)[-1].split()[0] != b"Z"
    except (OSError, IndexError):
        return True


def _log_tail(log: str) -> str:
    try:
        with open(log, "rb") as handle:
            handle.seek(max(0, os.fstat(handle.fileno()).st_size - LOG_TAIL_BYTES))
            text = handle.read().decode("utf-8", "replace")
    except OSError:
        return ""
    return " ".join(text.split())[-LOG_TAIL_BYTES:]


async def process_running(receipt: Receipt, context: Any) -> Verdict:
    await asyncio.sleep(max(0.0, float(receipt.expect.get("settle_s") or 0)))
    pid = int(receipt.target)
    if _alive(pid):
        return PASS, ""
    tail = _log_tail(str(receipt.expect.get("log") or ""))
    return FAIL, f"the process {pid} is not running any more" + (f"; its log ends with: {tail}" if tail else "")


def service_restarted(receipt: Receipt, context: Any) -> Verdict:
    program = shutil.which("systemctl")
    if program is None:
        return UNKNOWN, "no systemctl on this computer"
    argv = [program, *(["--user"] if receipt.expect.get("user") else []), "show", receipt.target,
            "-p", "ActiveState", "-p", "ExecMainStartTimestampMonotonic", "-p", "ActiveEnterTimestampMonotonic"]
    done = subprocess.run(argv, capture_output=True, text=True, timeout=DEFAULT_TIMEOUT_S)
    values = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
    state = values.get("ActiveState", "")
    if done.returncode != 0 or not state:
        return UNKNOWN, f"systemctl could not tell the state of {receipt.target}"
    if state == "activating":
        return UNKNOWN, f"{receipt.target} is still starting"
    if state != "active":
        return FAIL, f"the service {receipt.target} is {state}"
    started = max(int(values.get("ExecMainStartTimestampMonotonic") or 0),
                  int(values.get("ActiveEnterTimestampMonotonic") or 0)) / 1e6
    if started and started + 0.05 < float(receipt.expect.get("after") or 0):
        return FAIL, f"the service {receipt.target} is active but was not restarted (running since before the command)"
    return PASS, ""


def http_ok(receipt: Receipt, context: Any) -> Verdict:
    from urllib import error, request
    from urllib.parse import urlsplit

    from engine.security.guards.url_guard import static_problem

    url = receipt.target
    if (urlsplit(url).hostname or "").lower() not in LOCAL_HOSTS:
        return UNKNOWN, "not an address on this computer: never probed"
    refused = static_problem(url)
    if refused:
        return UNKNOWN, refused
    try:
        opener = request.build_opener(request.ProxyHandler({}))     # this computer: never through a proxy
        with opener.open(request.Request(url, method="HEAD"), timeout=DEFAULT_TIMEOUT_S) as answer:
            status = answer.status
    except error.HTTPError as exc:
        status = exc.code
    except (error.URLError, OSError) as exc:
        return FAIL, f"{url} does not answer ({getattr(exc, 'reason', exc)})"
    return (PASS, "") if status < 500 and status not in (404, 410) else (FAIL, f"{url} answers {status}")


# --------------------------------------------------------------------------- #
# Stores (a lookup by id where the tool wrote)
# --------------------------------------------------------------------------- #

def _presence(found: bool, receipt: Receipt, what: str) -> Verdict:
    wanted = bool(receipt.expect.get("present", True))
    if found == wanted:
        return PASS, ""
    return FAIL, (f"no {what} {receipt.target} in the store" if wanted else f"the {what} {receipt.target} is still there")


def calendar_event(receipt: Receipt, context: Any) -> Verdict:
    calendar = getattr(getattr(context, "services", None), "calendar", None)
    if calendar is None:
        return UNKNOWN, "no calendar store"
    return _presence(calendar.get_event(receipt.target) is not None, receipt, "appointment")


def scheduled_task(receipt: Receipt, context: Any) -> Verdict:
    tasks = getattr(getattr(getattr(context, "services", None), "scheduler", None), "tasks", None)
    if tasks is None:
        return UNKNOWN, "no task store"
    return _presence(tasks.get(receipt.target) is not None, receipt, "task")


def artifact_published(receipt: Receipt, context: Any) -> Verdict:
    from engine.assistant.artifacts.store import ArtifactError
    from engine.tools.artifacts.common import service_of, viewer_of

    try:
        record = service_of(context).get(receipt.target, viewer_of(context))
    except ArtifactError as exc:
        return FAIL, f"the artifact {receipt.target} is not in the store ({getattr(exc, 'message', exc)})"
    version = int(record.get("current_version") or 0)
    wanted = int(receipt.expect.get("version") or 0)
    return (PASS, "") if version >= wanted else (FAIL, f"the artifact is at version {version}, not {wanted}")


def message_sent(receipt: Receipt, context: Any) -> Verdict:
    refused = receipt.expect.get("refused") or {}
    if refused:
        shown = "; ".join(f"{who}: {why}" for who, why in list(refused.items())[:5])
        return FAIL, f"the {receipt.target} server refused {len(refused)} recipient(s) ({shown})"
    if "message_id" in receipt.expect and not str(receipt.expect["message_id"]).strip():
        return FAIL, f"the {receipt.target} channel gave back no message id"
    return PASS, ""


def setting_saved(receipt: Receipt, context: Any) -> Verdict:
    path = Path(receipt.target)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return FAIL, f"{path} cannot be read"
    if path.suffix.lower() == ".json":
        tree = json.loads(text or "{}")
    else:
        import yaml

        tree = yaml.safe_load(text) or {}
    key = str(receipt.expect.get("key") or "")
    node: Any = tree
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return FAIL, f"{path.name} has no {key}"
        node = node[part]
    wanted = receipt.expect.get("value")
    return (PASS, "") if node == wanted else (FAIL, f"{path.name} has {key} = {node!r}")


# --------------------------------------------------------------------------- #
# Git
# --------------------------------------------------------------------------- #

async def _git(repo: str, *args: str) -> tuple[int, str]:
    from engine.core.platform import spawn
    from engine.sandbox.git_safety import git_argv_async

    process = await spawn.start(                         # spawned off the event loop (PERF1)
        *await git_argv_async(repo, *args), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        stdin=asyncio.subprocess.DEVNULL, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    try:
        out, _ = await process.communicate()
    except asyncio.CancelledError:
        if process.returncode is None:
            process.kill()                               # the budget ran out: never left running
        raise
    return int(process.returncode or 0), out.decode("utf-8", "replace")


async def git_pushed(receipt: Receipt, context: Any) -> Verdict:
    branch, sha = str(receipt.expect.get("branch") or ""), str(receipt.expect.get("sha") or "")
    code, out = await _git(receipt.target, "ls-remote", str(receipt.expect.get("remote") or "origin"),
                           f"refs/heads/{branch}")
    if code != 0:
        return UNKNOWN, f"git ls-remote failed: {' '.join(out.split())[:160]}"
    remote_sha = out.split()[0] if out.split() else ""
    if not remote_sha:
        return FAIL, f"the remote has no branch {branch}"
    return (PASS, "") if remote_sha == sha else (FAIL, f"the remote's {branch} is at {remote_sha[:10]}, not {sha[:10]}")


async def git_committed(receipt: Receipt, context: Any) -> Verdict:
    code, out = await _git(receipt.target, "rev-parse", "HEAD")
    sha = str(receipt.expect.get("sha") or "")
    if code != 0:
        return UNKNOWN, "git rev-parse failed"
    return (PASS, "") if out.strip().startswith(sha) else (FAIL, f"HEAD is {out.strip()[:10]}, not {sha[:10]}")


# --------------------------------------------------------------------------- #
# Running them
# --------------------------------------------------------------------------- #

# How each probe runs: "inline" (a lookup by id in a store the tools themselves call in the event loop, or data the
# tool kept), "thread" (a stat, a small read or a store the tools call in a thread), "async" (its own subprocess or
# wait)
PROBES: dict[str, tuple[Callable, str]] = {
    kinds.FILE_WRITTEN: (file_written, "thread"), kinds.FILE_DELETED: (file_deleted, "thread"),
    kinds.DIR_CREATED: (dir_created, "thread"), kinds.SERVICE_RESTARTED: (service_restarted, "thread"),
    kinds.HTTP_OK: (http_ok, "thread"), kinds.PROCESS_RUNNING: (process_running, "async"),
    kinds.CALENDAR_EVENT: (calendar_event, "inline"), kinds.SCHEDULED_TASK: (scheduled_task, "inline"),
    kinds.ARTIFACT_PUBLISHED: (artifact_published, "thread"), kinds.MESSAGE_SENT: (message_sent, "inline"),
    kinds.SETTING_SAVED: (setting_saved, "thread"), kinds.GIT_PUSHED: (git_pushed, "async"),
    kinds.GIT_COMMITTED: (git_committed, "async"),
}


async def check(receipt: Receipt, context: Any, timeout: float = DEFAULT_TIMEOUT_S) -> Outcome | None:
    """The outcome of one receipt (None = no probe for its kind)."""
    entry = PROBES.get(receipt.kind)
    if entry is None:
        return None
    probe, mode = entry
    try:
        if mode == "inline":
            status, found = probe(receipt, context)
        elif mode == "async" or inspect.iscoroutinefunction(probe):
            status, found = await asyncio.wait_for(probe(receipt, context), timeout)
        else:
            status, found = await asyncio.wait_for(asyncio.to_thread(probe, receipt, context), timeout)
    except (asyncio.TimeoutError, subprocess.TimeoutExpired):
        return Outcome(receipt, UNKNOWN, f"no answer within {timeout:g} s")
    except Exception as exc:                             # a probe that breaks never decides: not verified
        return Outcome(receipt, UNKNOWN, f"{type(exc).__name__}: {' '.join(str(exc).split())[:160]}")
    return Outcome(receipt, status, found)


async def verify(receipts: list[Receipt], context: Any, timeout: float = DEFAULT_TIMEOUT_S) -> list[Outcome]:
    """Every receipt with a probe, checked together (each within `timeout`), in their order."""
    if len(receipts) == 1:
        found = await check(receipts[0], context, timeout)
        return [found] if found is not None else []
    found = await asyncio.gather(*(check(receipt, context, timeout) for receipt in receipts))
    return [outcome for outcome in found if outcome is not None]


def elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 2)


__all__ = ["DEFAULT_TIMEOUT_S", "MAGIC", "PROBES", "check", "elapsed_ms", "media_seconds", "verify"]
