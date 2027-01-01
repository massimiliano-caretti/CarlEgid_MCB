"""
Per-project trust for the programs found INSIDE the open project that CarlEgid runs outside the sandbox:
language servers in node_modules/.bin (engine/coding/lsp/servers.py) and the formatters of the
project's .venv / venv / node_modules bin folders (engine/coding/assist/auto_format.py), the lint / build tools of
the language packs found in the project (lang_check: node_modules/.bin, vendor/bin, bin/, wrappers at its root; asked
here) and the project's eslint / tsc of the coding verification (static_checks.py: never asked, left out while not
allowed). Such a program is code
shipped with the folder: in a project the user cloned or downloaded it is someone else's code.

Rule (deterministic, agent.project_local_tools = "ask_downloaded", the default):

  foreign_reason(root)  a project "looks cloned or downloaded" when
                          1. its folder is under the Downloads folder ($XDG_DOWNLOAD_DIR, else the XDG_DOWNLOAD_DIR
                             line of ~/.config/user-dirs.dirs, else ~/Downloads), or
                          2. it is a git repository with at least one remote and none of its root commits (the
                             first commits, `git rev-list --max-parents=0 HEAD`) was authored by the user's GLOBAL git
                             identity (`git config --global user.email` / `user.name`; the repository's own config
                             is not read for this, a cloned repository could set it). No global identity = foreign.
                        Anything else (no git, a repository without remote, without commits, or started by the user,
                        outside Downloads) is the user's own project: unchanged, no question. CarlEgid has no archive
                        extraction marker, so extracted archives count only through rule 1.
  local_tools_allowed(root)  own project -> True; otherwise the remembered answer (False while not answered)
  ensure_local_tools(context, root, program)  the first time a project-local program would run in a foreign
                        project: ONE permission dialog (always asked, also with "approve all"); an explicit allow or
                        deny is stored per project in <data_dir>/project_trust.json and never asked again; a dialog
                        that expires or is dismissed (chat stopped) denies that one use only and asks again next
                        time. Network users and chats without computer access are never asked (not allowed).
  Denied (or not answered yet) = the program of the same name on PATH, or none (no language server: jedi / text
  search; no formatting) - never the project-local one.

agent.project_local_tools = "trust" restores the previous behaviour (project-local programs always used).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.core.i18n import msg

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

MODE_ASK, MODE_TRUST = "ask_downloaded", "trust"
PERMISSION_TOOL = "project_local_tools"
STORE_NAME = "project_trust.json"
GIT_TIMEOUT_S = 5

_reasons: dict[str, str] = {}                 # realpath -> reason ("" = own project), for the engine's lifetime
_locks: dict[str, asyncio.Lock] = {}
_stores: dict[str, "TrustStore"] = {}


def _real(path: Path | str) -> Path:
    return Path(os.path.realpath(os.path.expanduser(str(path))))


def mode_of(settings: Any = None) -> str:
    agent = getattr(settings, "agent", settings)
    mode = str(getattr(agent, "project_local_tools", MODE_ASK) or MODE_ASK).strip().lower()
    return MODE_TRUST if mode == MODE_TRUST else MODE_ASK


# --------------------------------------------------------------------------- #
# The rule
# --------------------------------------------------------------------------- #

def download_dir() -> Path:
    """The user's Downloads folder (XDG), ~/Downloads when nothing says otherwise."""
    home = Path.home()
    configured = os.environ.get("XDG_DOWNLOAD_DIR", "")
    if not configured:
        config_home = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
        try:
            text = (config_home / "user-dirs.dirs").read_text(encoding="utf-8", errors="replace")
            match = re.search(r'^\s*XDG_DOWNLOAD_DIR\s*=\s*"?([^"\n]+)"?', text, re.MULTILINE)
            configured = match.group(1).strip() if match else ""
        except OSError:
            configured = ""
    configured = configured.replace("${HOME}", str(home)).replace("$HOME", str(home))
    return _real(configured) if configured else _real(home / "Downloads")


def _git(cwd: Path, *args: str) -> tuple[int, str]:
    try:
        from engine.sandbox.git_safety import git_argv     # the repository's own config never runs programs
        completed = subprocess.run(git_argv(cwd, *args), capture_output=True, text=True, timeout=GIT_TIMEOUT_S,
                                   env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0",
                                        "LC_ALL": "C"})
        return completed.returncode, completed.stdout
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def _global_identity() -> tuple[str, str]:
    """(email, name) of the user's global git configuration (never a repository's own)."""
    values = []
    for key in ("user.email", "user.name"):
        try:
            completed = subprocess.run(["git", "config", "--global", "--get", key], capture_output=True, text=True,
                                       timeout=GIT_TIMEOUT_S, cwd=str(Path.home()),
                                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
            values.append(completed.stdout.strip() if completed.returncode == 0 else "")
        except (OSError, subprocess.SubprocessError):
            values.append("")
    return values[0], values[1]


def _git_reason(root: Path) -> str:
    code, top = _git(root, "rev-parse", "--show-toplevel")
    if code != 0 or not top.strip():
        return ""                                             # not a repository (or git missing)
    code, remotes = _git(root, "remote")
    if code != 0 or not remotes.strip():
        return ""                                             # no remote: a local repository of the user
    code, roots = _git(root, "rev-list", "--max-parents=0", "HEAD")
    shas = roots.split()
    if code != 0 or not shas:
        return ""                                             # no commits yet
    email, name = _global_identity()
    authors = []
    for sha in shas[:20]:
        code, out = _git(root, "log", "-1", "--format=%ae%n%an", sha)
        lines = out.splitlines() if code == 0 else []
        author_email, author_name = (lines + ["", ""])[:2]
        if (email and author_email.strip().lower() == email.lower()) or (name and author_name.strip() == name):
            return ""                                         # started by the user
        authors.append(author_email.strip() or author_name.strip() or "?")
    return f"cloned repository (first commit by {authors[0]})"


def foreign_reason(root: Path | str) -> str:
    """Why the project looks cloned or downloaded ("" = the user's own project). Cached per folder."""
    real = _real(root)
    key = str(real)
    if key in _reasons:
        return _reasons[key]
    reason = ""
    downloads = download_dir()
    if real == downloads or real.is_relative_to(downloads):
        reason = f"folder under {downloads}"
    else:
        reason = _git_reason(real)
    _reasons[key] = reason
    return reason


def is_project_local(executable: str | Path | None, root: Path | str | None) -> bool:
    """True when the program lives inside the project folder."""
    if not executable or root is None:
        return False
    path = Path(executable)
    real_root = _real(root)
    # the bin folder itself (node_modules/.bin/x is often a link into the package: the link is what is found)
    folder = _real(path.parent) if path.is_absolute() else None
    return folder is not None and (folder == real_root or folder.is_relative_to(real_root))


# --------------------------------------------------------------------------- #
# Remembered answers
# --------------------------------------------------------------------------- #

class TrustStore:
    """{project realpath: {"allowed": bool, "at": epoch, "reason": str}} in a JSON file (atomic writes)."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._lock = threading.Lock()

    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def get(self, root: Path | str) -> bool | None:
        entry = self._load().get(str(_real(root)))
        return bool(entry.get("allowed")) if isinstance(entry, dict) else None

    def set(self, root: Path | str, allowed: bool, reason: str = "") -> None:
        with self._lock:
            data = self._load()
            data[str(_real(root))] = {"allowed": bool(allowed), "at": int(time.time()), "reason": reason}
            self._write(data)

    def forget(self, root: Path | str) -> None:
        with self._lock:
            data = self._load()
            if data.pop(str(_real(root)), None) is not None:
                self._write(data)

    def entries(self) -> dict[str, Any]:
        return self._load()

    def _write(self, data: dict[str, Any]) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError as exc:
            logger.warning("Project trust not saved in %s: %s", self.path, exc)


def store_for(settings: Any = None) -> TrustStore:
    """The store of the engine's data folder (settings.paths.data_dir; the engine's settings when not given)."""
    if settings is None:
        try:
            from engine.core.settings import get_settings
            settings = get_settings()
        except Exception:
            settings = None
    paths = getattr(settings, "paths", None)
    data_dir = Path(getattr(paths, "data_dir", None) or Path.home() / ".carlegid")
    path = str(_real(data_dir) / STORE_NAME)
    store = _stores.get(path)
    if store is None:
        store = _stores[path] = TrustStore(path)
    return store


# --------------------------------------------------------------------------- #
# Decisions
# --------------------------------------------------------------------------- #

def local_tools_allowed(root: Path | str | None, settings: Any = None) -> bool:
    """May CarlEgid run a program found inside this project, outside the sandbox? (never asks)"""
    if root is None or mode_of(settings) == MODE_TRUST:
        return True
    if not foreign_reason(root):
        return True                                           # the user's own project: unchanged
    return store_for(settings).get(root) is True


async def ensure_local_tools(context: "ToolContext", root: Path | str | None, program: str | Path) -> bool:
    """
    local_tools_allowed(), asking the user ONCE per foreign project (permission dialog, remembered).
    Never asks network users or chats without computer access (False for them).
    """
    if root is None:
        return True
    settings = getattr(getattr(context, "services", None), "settings", None)
    if mode_of(settings) == MODE_TRUST:
        return True
    reason = await asyncio.to_thread(foreign_reason, root)
    if not reason:
        return True
    store = store_for(settings)
    remembered = store.get(root)
    if remembered is not None:
        return remembered
    permissions = getattr(context.services, "permissions", None)
    if (permissions is None or not hasattr(permissions, "request") or getattr(context, "restricted", False)
            or not getattr(context, "computer_access", True)):
        return False
    key = str(_real(root))
    lock = _locks.setdefault(key, asyncio.Lock())
    async with lock:                                          # one dialog per project, even for parallel calls
        remembered = store.get(root)
        if remembered is not None:
            return remembered
        summary = msg("Run {program}, found inside the project {root}, outside the sandbox? The project looks cloned "
                      "or downloaded ({reason}): its programs are someone else's code. The answer is remembered for "
                      "this project; if you deny, CarlEgid uses the program installed on your computer, or none.",
                      program=str(program), root=key, reason=reason)
        report: dict = {}
        allowed = await permissions.request(
            context.conversation_id, PERMISSION_TOOL, {"root": key, "program": str(program)}, summary, context.emit,
            force_ask=True, always_ask=True, report=report)
        if not report.get("answered", True):
            # Expired or the chat was stopped: denied for this use only, asked again next time
            logger.info("Project-local programs of %s: no answer, not used this time (%s)", key, reason)
            return False
        store.set(root, bool(allowed), reason)
        logger.info("Project-local programs of %s %s (%s)", key, "allowed" if allowed else "denied", reason)
        return bool(allowed)


def reset_cache() -> None:
    """Forgets the cached classifications (tests, a project folder that changed nature)."""
    _reasons.clear()
