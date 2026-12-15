"""
Python sessions of the /v1 API (A63-10): the chat's persistent Python kernel (engine/tools/code/python_session.py,
the same KernelManager, sandbox plan, limits and idle reaper) for an API client, on only with
integrations.openai_api.python_sessions (off by default: the routes answer 404 and /v1/responses ignores its
code_interpreter tool exactly as before).

  handle   "pys_" + 32 random url-safe characters, never derived from anything. A session belongs to the caller's
           account (owner_key of the /v1 caller, as the stored responses of A63-04: a hashed account folder) and, for a
           scoped key, to that key: anything else is "not found"
  folders  data/v1_python_sessions/<account folder>/<handle>.json   the record (the engine's only, never in the sandbox)
           data/v1_python_sessions/<account folder>/<handle>/files/ the kernel's working folder: uploads land here and
                                                                    what the code writes here is listed as result files
  kernel   services.kernels under "v1-python:<account folder>:<handle>": python_session's plan (purpose "script") with
           the network off, no GPU and the session's folder the only writable one. A session runs only when that plan
           isolates it (bubblewrap or a container backend): an API caller may be another account, so the plan's
           "limits only" fallback is refused (503) here, never used
  limits   the time of one call (agent.command_timeout_s, as python_session: past it the kernel is killed and the
           variables are lost), the sandbox's memory and CPU limits, the shared idle reaper (30 minutes without a call
           close the kernel), the expiry (python_sessions_expire_minutes without a call: the kernel is closed and the
           session's folder removed), python_sessions_max sessions per account (429), uploads up to
           python_sessions_upload_mb
  files    ids "pyf_" + 22 random characters, valid only inside their session. The engine reads and writes the working
           folder through descriptors opened without following symbolic links, from the account folder down: code in
           the sandbox can rename or link what it likes, the engine never reads or writes outside the session

The previous version never reads this folder: nothing to migrate.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Iterator

from engine.api.compat.responses_store import Caller
from engine.core.service_views import PermissionsSandbox, SettingsView

logger = logging.getLogger(__name__)

FOLDER = "v1_python_sessions"
WORK = "files"
HANDLE = re.compile(r"^pys_[A-Za-z0-9_-]{32}$")
FILE_ID = re.compile(r"^pyf_[A-Za-z0-9_-]{22}$")
KERNEL_PREFIX = "v1-python:"
DEFAULT_EXPIRE_MINUTES = 20
DEFAULT_MAX = 4
DEFAULT_UPLOAD_MB = 50
MAX_LISTED = 500                       # files of one session the engine keeps track of
CHUNK = 1024 * 1024
SKIPPED = ("__pycache__",)
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
# Descriptor-relative file access (Linux, macOS): without it the working folder cannot be read without following a
# link, and the sessions are not offered at all
SAFE_FILES = os.open in os.supports_dir_fd and os.unlink in os.supports_dir_fd and hasattr(os, "fwalk") and _NOFOLLOW
_LOCKS: dict[str, asyncio.Lock] = {}


class SessionError(Exception):
    def __init__(self, status: int, message: str, code: str | None = None, param: str | None = None):
        super().__init__(message)
        self.status, self.message, self.code, self.param = status, message, code, param


@dataclass(frozen=True)
class SessionSettings:
    enabled: bool = False
    expire_minutes: float = DEFAULT_EXPIRE_MINUTES
    max_per_account: int = DEFAULT_MAX
    upload_mb: int = DEFAULT_UPLOAD_MB


def _number(raw: dict, key: str, default, kind, low):
    try:
        return max(low, kind(raw.get(key, default)))
    except (TypeError, ValueError):
        return default


def session_settings(services: SettingsView) -> SessionSettings:
    """integrations.openai_api.python_sessions(_expire_minutes, _max, _upload_mb), malformed values = the defaults."""
    raw = services.settings.integrations.get("openai_api", {}) or {}
    return SessionSettings(enabled=raw.get("python_sessions") is True,
                           expire_minutes=_number(raw, "python_sessions_expire_minutes", DEFAULT_EXPIRE_MINUTES, float, 1.0),
                           max_per_account=_number(raw, "python_sessions_max", DEFAULT_MAX, int, 1),
                           upload_mb=_number(raw, "python_sessions_upload_mb", DEFAULT_UPLOAD_MB, int, 1))


def sessions_on(services: PermissionsSandbox) -> bool:
    """The switch, the "api" feature of the profile, a kernel manager (the coding tools) and descriptor-relative file
    access (SAFE_FILES) all present."""
    from engine.core.features import active

    return bool(session_settings(services).enabled and SAFE_FILES and "api" in active(services.settings)
                and getattr(services, "kernels", None) is not None)


def session_lock(handle: str) -> asyncio.Lock:
    """One run, upload or listing of a session at a time (the kernel has its own lock too)."""
    return _LOCKS.setdefault(handle, asyncio.Lock())


# --------------------------------------------------------------------------- #
# Records
# --------------------------------------------------------------------------- #

class SessionStore:
    def __init__(self, root: Path, clock=time.time) -> None:
        self.root = root
        self._clock = clock

    def account_folder(self, account: str) -> Path:
        return self.root / hashlib.sha256(account.encode()).hexdigest()[:24]

    def _record_path(self, account: str, handle: str) -> Path:
        return self.account_folder(account) / f"{handle}.json"

    def folder(self, record: dict) -> Path:
        """The session's own folder: the sandbox's working folder (its scratch/ goes here too)."""
        return self.account_folder(record["account"]) / record["id"]

    def work(self, record: dict) -> Path:
        return self.folder(record) / WORK

    def kernel_key(self, record: dict) -> str:
        return f"{KERNEL_PREFIX}{self.account_folder(record['account']).name}:{record['id']}"

    def expired(self, record: dict, settings: SessionSettings) -> bool:
        return self._clock() - float(record.get("last_used") or 0) > settings.expire_minutes * 60

    def get(self, caller: Caller, handle: str, settings: SessionSettings) -> dict | None:
        """The caller's live session; another account's, another key's (scoped key), an expired one: None."""
        if not HANDLE.match(str(handle or "")):
            return None
        record = _read(self._record_path(caller.account, handle))
        if record is None or not caller.sees(record) or self.expired(record, settings):
            return None
        return record

    def records(self) -> Iterator[dict]:
        if not self.root.is_dir():
            return
        for path in self.root.glob("*/pys_*.json"):
            record = _read(path)
            if record is not None and HANDLE.match(str(record.get("id", ""))):
                yield record

    def create(self, caller: Caller, settings: SessionSettings) -> dict:
        live = [r for r in self.records() if r.get("account") == caller.account and not self.expired(r, settings)]
        if len(live) >= settings.max_per_account:
            raise SessionError(429, f"Too many Python sessions for this account (at most {settings.max_per_account}): "
                                    "delete one or wait until one expires", code="rate_limit_exceeded")
        now = self._clock()
        record = {"id": "pys_" + secrets.token_urlsafe(24), "account": caller.account, "key_id": caller.key_id,
                  "scope": caller.scope, "created": now, "last_used": now, "files": {}}
        self.work(record).mkdir(parents=True, exist_ok=True)
        self.save(record)
        return record

    def save(self, record: dict) -> None:
        """Written atomically; never again once the session's folder is gone (released while a run was ending)."""
        if not self.folder(record).is_dir():
            return
        path = self._record_path(record["account"], record["id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(f".{secrets.token_hex(4)}.tmp")
        temporary.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)

    def touch(self, record: dict) -> None:
        record["last_used"] = self._clock()
        self.save(record)

    def remove(self, record: dict) -> None:
        """The record and the session's folder (rmtree never follows a link the code may have left in it)."""
        self._record_path(record["account"], record["id"]).unlink(missing_ok=True)
        shutil.rmtree(self.folder(record), ignore_errors=True)
        _LOCKS.pop(record["id"], None)


def _read(path: Path) -> dict | None:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def store_for(services: SettingsView) -> SessionStore:
    return SessionStore((Path(services.settings.paths.data_dir) / FOLDER).resolve())


async def release(services: PermissionsSandbox, store: SessionStore, record: dict) -> None:
    """Closes the session's kernel (the shared manager) and removes its folder and record."""
    if services.kernels is not None:
        await services.kernels.reset(store.kernel_key(record))
    store.remove(record)


async def sweep(services: PermissionsSandbox, store: SessionStore | None = None) -> int:
    """Every expired session of every account released: its kernel closed, its folder removed. Returns how many."""
    store = store or store_for(services)
    settings = session_settings(services)
    expired = [record for record in store.records()
               if store.expired(record, settings) and not session_lock(record["id"]).locked()]   # a run goes on
    for record in expired:
        await release(services, store, record)
    return len(expired)


# --------------------------------------------------------------------------- #
# The working folder, never through a symbolic link
# --------------------------------------------------------------------------- #

def _open_dir(name: str, dir_fd: int | None) -> int:
    return os.open(name, os.O_RDONLY | _DIRECTORY | _NOFOLLOW, dir_fd=dir_fd)


def _work_fd(store: SessionStore, record: dict) -> int:
    """The working folder opened from the account folder down, no component followed when it is a link."""
    account = os.open(store.account_folder(record["account"]), os.O_RDONLY | _DIRECTORY)
    try:
        session = _open_dir(record["id"], account)
    finally:
        os.close(account)
    try:
        return _open_dir(WORK, session)
    finally:
        os.close(session)


def _parts(relative: str) -> list[str]:
    parts = [part for part in relative.replace("\\", "/").split("/") if part]
    if not parts or any(part in (".", "..") for part in parts):
        raise FileNotFoundError(relative)
    return parts


def open_result(store: SessionStore, record: dict, file_id: str) -> tuple[BinaryIO, dict]:
    """(the file opened for reading, its entry): only a regular file of the session's index, reached without links."""
    entry = (record.get("files") or {}).get(file_id) if FILE_ID.match(str(file_id or "")) else None
    if entry is None:
        raise FileNotFoundError(file_id)
    parts = _parts(str(entry.get("path", "")))
    folder = _work_fd(store, record)
    try:
        for part in parts[:-1]:
            inner = _open_dir(part, folder)
            os.close(folder)
            folder = inner
        descriptor = os.open(parts[-1], os.O_RDONLY | _NOFOLLOW, dir_fd=folder)
    finally:
        os.close(folder)
    handle = os.fdopen(descriptor, "rb")
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        handle.close()
        raise FileNotFoundError(file_id)
    return handle, entry


def clean_name(name: str) -> str:
    """An upload's name: its last component, ordinary characters, never hidden, never empty."""
    cleaned = re.sub(r"[^\w.\- ]", "_", os.path.basename(str(name or "").replace("\\", "/"))).strip().lstrip(".")
    return cleaned[:200] or "upload.bin"


def save_upload(store: SessionStore, record: dict, name: str, source: BinaryIO, limit: int) -> dict:
    """The upload into the working folder (a temporary file then a rename: a link left at that name is replaced, never
    followed); ValueError past the limit, nothing kept. Returns its index entry."""
    name = clean_name(name)
    folder = _work_fd(store, record)
    temporary = f".upload-{secrets.token_hex(6)}"
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW, 0o600, dir_fd=folder)
        try:
            with os.fdopen(descriptor, "wb") as out:
                _copy(source, out, limit)
            os.replace(temporary, name, src_dir_fd=folder, dst_dir_fd=folder)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temporary, dir_fd=folder)
            raise
    finally:
        os.close(folder)
    refresh_index(store, record)
    found = next((file_id for file_id, entry in record["files"].items() if entry["path"] == name), None)
    if found is None:                                           # past MAX_LISTED: not tracked, so not kept
        remove_file(store, record, name)
        raise SessionError(400, f"The session already holds {MAX_LISTED} files", code="too_many_files", param="file")
    record["files"][found]["source"] = "upload"
    store.save(record)
    return {**record["files"][found], "id": found}


def remove_file(store: SessionStore, record: dict, name: str) -> None:
    """One top-level entry of the working folder removed (a link is removed itself, never its target)."""
    with contextlib.suppress(OSError):
        folder = _work_fd(store, record)
        try:
            os.unlink(name, dir_fd=folder)
        finally:
            os.close(folder)


def _copy(source: BinaryIO, out: BinaryIO, limit: int) -> None:
    size = 0
    while chunk := source.read(CHUNK):
        size += len(chunk)
        if size > limit:
            raise ValueError(f"the file is larger than {limit // (1024 * 1024)} MB")
        out.write(chunk)


def _scan(store: SessionStore, record: dict) -> dict[str, tuple[int, int]]:
    """{relative path: (bytes, mtime_ns)} of the regular files of the working folder (links, hidden names and caches
    skipped), at most MAX_LISTED."""
    found: dict[str, tuple[int, int]] = {}
    try:
        folder = _work_fd(store, record)
    except OSError:
        return found
    walked = os.fwalk(".", dir_fd=folder, follow_symlinks=False)
    try:
        for directory, subdirs, files, directory_fd in walked:
            subdirs[:] = [name for name in subdirs if not name.startswith(".") and name not in SKIPPED]
            for name in files:
                try:
                    info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                except OSError:
                    continue
                if not name.startswith(".") and stat.S_ISREG(info.st_mode):
                    found[os.path.normpath(os.path.join(directory, name))] = (info.st_size, info.st_mtime_ns)
            if len(found) >= MAX_LISTED:
                break
    finally:
        walked.close()
        os.close(folder)
    return dict(list(found.items())[:MAX_LISTED])


def refresh_index(store: SessionStore, record: dict) -> list[dict]:
    """The index brought up to the folder: removed files dropped, new and changed ones recorded. Returns the new and
    changed entries (with their id): the result files of a run, or the upload just made."""
    files: dict[str, dict] = record.setdefault("files", {})
    by_path = {entry["path"]: file_id for file_id, entry in files.items()}
    present = _scan(store, record)
    for file_id in [file_id for file_id, entry in files.items() if entry["path"] not in present]:
        del files[file_id]
    changed = []
    now = int(time.time())
    for path, (size, mtime) in sorted(present.items()):
        file_id = by_path.get(path)
        entry = files.get(file_id) if file_id else None
        if entry is not None and (entry.get("bytes"), entry.get("mtime_ns")) == (size, mtime):
            continue
        if entry is None:
            file_id = "pyf_" + secrets.token_urlsafe(16)
            entry = files[file_id] = {"path": path, "created_at": now, "source": "output"}
        entry.update({"bytes": size, "mtime_ns": mtime, "updated_at": now})
        changed.append({**entry, "id": file_id})
    store.save(record)
    return changed


def file_object(record: dict, entry: dict) -> dict:
    return {"id": entry["id"], "object": "python_session.file", "session_id": record["id"],
            "filename": entry["path"], "bytes": entry.get("bytes", 0), "created_at": entry.get("created_at"),
            "source": entry.get("source", "output"),
            "url": f"/v1/python_sessions/{record['id']}/files/{entry['id']}"}


def session_object(record: dict, settings: SessionSettings) -> dict:
    files = [file_object(record, {**entry, "id": file_id}) for file_id, entry in (record.get("files") or {}).items()]
    return {"id": record["id"], "object": "python_session", "status": "active",
            "created_at": int(record.get("created") or 0), "last_active_at": int(record.get("last_used") or 0),
            "expires_after": {"anchor": "last_active_at", "minutes": settings.expire_minutes}, "files": files}


# --------------------------------------------------------------------------- #
# Running code: python_session's kernel and plan
# --------------------------------------------------------------------------- #

@dataclass
class _PlanServices:
    """What plan_for reads of a chat's services: the settings (no container task environment)."""
    settings: Any
    sandbox_environment: Any = None


@dataclass
class _PlanContext:
    """What plan_for reads of a chat's tool context, for an API session (no chat, no project)."""
    services: _PlanServices
    workspace: Path
    user_id: str | None = None
    project_root: Path | None = None
    extra_roots: tuple = ()

    @property
    def code_root(self) -> Path:
        return self.workspace


def session_plan(services: SettingsView, store: SessionStore, record: dict, user_id: str | None) -> Any:
    """python_session's plan (purpose "script", its CPU window) for the session: the session's folder the only
    writable one, the agent's environment and the kernel's helper read-only, no network, no GPU."""
    from engine.sandbox.core import PURPOSE_SCRIPT, plan_for
    from engine.tools.code.python_session import KERNEL_CPU_WINDOW_S, KERNEL_SCRIPT, python_prefix

    python = Path(os.path.expanduser(str(services.settings.agent.python_executable)))
    context = _PlanContext(_PlanServices(services.settings), store.folder(record), user_id)
    return plan_for(context, purpose=PURPOSE_SCRIPT, writable=[store.work(record)],
                    readable=[python_prefix(python), KERNEL_SCRIPT.parent], cwd=store.work(record), network=False,
                    gpu=False, timeout_s=KERNEL_CPU_WINDOW_S, include_project=False)


async def run_code(services: PermissionsSandbox, store: SessionStore, record: dict, code: str,
                   user_id: str | None) -> tuple[dict, list[dict]]:
    """(the kernel's reply, the files the call wrote) after running `code` in the session's kernel. Every word of
    the reply comes from the kernel (or from the manager: a timeout, a kernel that died)."""
    plan = session_plan(services, store, record, user_id)
    if getattr(plan, "refusal", "") or not plan.isolated:
        raise SessionError(503, "Python sessions need the sandbox's isolation (bubblewrap or a container backend) on "
                                "this computer: nothing ran", code="sandbox_unavailable")
    agent = services.settings.agent
    python = Path(os.path.expanduser(str(agent.python_executable)))
    work = store.work(record)
    async with session_lock(record["id"]):
        refresh_index(store, record)                     # uploads and earlier writes are not this call's results
        store.touch(record)                              # a long run is not expired under it
        try:
            reply = await services.kernels.execute(store.kernel_key(record), code, python, work,
                                                   float(agent.command_timeout_s), agent.sandbox, plan=plan, cwd=work)
        finally:
            written = refresh_index(store, record)
            store.touch(record)
    return reply, written
