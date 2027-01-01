"""
Setup of the isolated copies of the project (Arena, best-of-N, tree search, team mode, isolated delegation, the
pipeline checks and the chat worktree mode: engine/coding/workspace/worktrees.py).

A git worktree has only the tracked and untracked-not-ignored files of the project: the git-ignored ones (.env of
the tests, generated code, build output) are missing, and nothing installs or builds what the project needs, so an
attempt can fail or be scored wrongly for reasons of environment. The project can declare, in the YAML front matter
of CarlEgid.md (next to the hooks of engine/coding/workspace/project_hooks.py):

    ---
    copy_include:              # files or folders of the project copied into every copy (globs: "build/**/*.json")
      - .env.test
      - generated/
    setup:                     # commands run once in every new copy, before the attempt starts
      - npm ci
      - make codegen
    setup_timeout: 900         # seconds per command (default 600, at most 1800 like the hooks)
    ---

copy_include
  - only paths inside the project (no absolute paths, no "..", no symbolic links, never .git), files at most
    MAX_INCLUDE_FILE_BYTES each and MAX_INCLUDE_TOTAL_BYTES in all; a file already in the copy is never overwritten
  - secret-looking files (.env*, keys, certificates, .npmrc, .pypirc, .netrc, credential / secret / token in the
    name) are copied ONLY when an entry names that exact path (a glob or a folder never brings them)
  - copying reads the user's project and writes only in the copy

setup
  - the same permission as the project hooks (the run_shell policy; the dialog shows the exact commands; "always"
    is remembered for the project and that exact set of commands), never for network users, without computer
    access or in plan mode
  - runs in the sandbox of the hooks with the copy as its only writable folder (never the user's project: the
    environments linked from the project are readable only) and the network of a package install (on, or the
    limited network when agent.sandbox_network_limited is "all"), only for the setup
  - a failure does not stop the attempt: it is shown as a status line and kept in the copy's metadata; within a
    group (one arena) a setup that failed or was not allowed is not tried again for the next copies

One prepared copy shared by all the attempts of an arena was considered and not done: installed environments and
build outputs record absolute paths (venv scripts, editable installs, compiler caches), so a copy of a prepared copy
would point into the first one. Each copy runs the setup itself.

Nothing declared = nothing happens: the copies are made exactly as before.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.core.i18n import msg
from engine.core.platform.os_support import sandboxed_shell_argv
from engine.core.service_views import ToolTurn

if TYPE_CHECKING:
    from engine.coding.workspace.worktrees import Worktree, WorktreeManager
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

SETUP_EVENT = "setup"
DEFAULT_SETUP_TIMEOUT_S = 600
MAX_SETUP_COMMANDS = 5
MAX_INCLUDE_ENTRIES = 50
MAX_INCLUDE_FILE_BYTES = 64 * 1024 * 1024
MAX_INCLUDE_TOTAL_BYTES = 400 * 1024 * 1024
OUTPUT_LIMIT = 1500
GLOB_CHARS = re.compile(r"[*?\[]")
SECRET_NAME = re.compile(
    r"(^\.env(\..*)?$|\.(pem|key|p12|pfx|jks|keystore|kdbx|asc|gpg)$|^id_(rsa|dsa|ecdsa|ed25519)|^\.npmrc$|^\.pypirc$|"
    r"^\.netrc$|^\.htpasswd$|^\.git-credentials$|credential|secret|token)", re.IGNORECASE)

# Setup status kept on the Worktree ("" = nothing declared)
STATUS_OK, STATUS_PENDING, STATUS_FAILED, STATUS_SKIPPED = "ok", "pending", "failed", "skipped"


@dataclass(frozen=True)
class CopySetup:
    copy_include: tuple[str, ...] = ()
    setup: tuple[str, ...] = ()
    timeout_s: int = DEFAULT_SETUP_TIMEOUT_S

    @property
    def declared(self) -> bool:
        return bool(self.copy_include or self.setup)


def _strings(value: Any, key: str = "command") -> list[str]:
    if isinstance(value, (str, dict)):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    found = []
    for entry in value:
        if isinstance(entry, dict):
            entry = entry.get(key) or entry.get("path") or ""
        text = " ".join(str(entry or "").split("\n")).strip()
        if text:
            found.append(text)
    return found


def parse_copy_setup(text: str) -> CopySetup:
    """copy_include / setup / setup_timeout of the front matter of CarlEgid.md (nothing declared = empty)."""
    from engine.coding.workspace.project_hooks import MAX_TIMEOUT_S, _front_matter

    front = _front_matter(text or "")
    include = tuple(_strings(front.get("copy_include"), "path")[:MAX_INCLUDE_ENTRIES])
    setup = tuple(_strings(front.get("setup"))[:MAX_SETUP_COMMANDS])
    try:
        timeout = int(front.get("setup_timeout") or DEFAULT_SETUP_TIMEOUT_S)
    except (TypeError, ValueError):
        timeout = DEFAULT_SETUP_TIMEOUT_S
    return CopySetup(include, setup, max(1, min(timeout, MAX_TIMEOUT_S)))


def load_copy_setup(root: Path) -> CopySetup | None:
    """The declaration of the project at `root`; None when CarlEgid.md declares nothing."""
    from engine.coding.workspace.project_hooks import HOOKS_FILE

    notes = Path(root) / HOOKS_FILE
    if not notes.is_file():
        return None
    try:
        config = parse_copy_setup(notes.read_text(encoding="utf-8", errors="replace")[:20000])
    except OSError:
        return None
    return config if config.declared else None


# --------------------------------------------------------------------------- #
# copy_include
# --------------------------------------------------------------------------- #

def _safe_relative(source: Path, path: Path) -> Path | None:
    """The path relative to the project when it is a real file/folder inside it (no symbolic link on the way)."""
    try:
        relative = path.relative_to(source)
    except ValueError:
        return None
    if not relative.parts or relative.parts[0] == ".git":
        return None
    current = source
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            return None
    return relative


def included_files(source: Path, entries: tuple[str, ...] | list[str]) -> list[Path]:
    """Relative paths of the files the entries select (rules in the module docstring)."""
    source = Path(source).resolve()
    selected: dict[Path, None] = {}
    for entry in entries:
        text = str(entry or "").strip().rstrip("/")
        pattern = Path(text)
        if not text or pattern.is_absolute() or ".." in pattern.parts or text.startswith("~"):
            logger.info("copy_include entry %r ignored (only paths inside the project)", entry)
            continue
        literal = not GLOB_CHARS.search(text)
        matches = [source / pattern] if literal else sorted(source.glob(text))
        for match in matches:
            relative = _safe_relative(source, match)
            if relative is None or not match.exists():
                continue
            if match.is_file():
                # a secret-looking file only when this entry names exactly this path
                if SECRET_NAME.search(match.name) and not (literal and relative == pattern):
                    continue
                selected[relative] = None
            elif match.is_dir():
                for inner in sorted(match.rglob("*")):
                    inner_relative = _safe_relative(source, inner)
                    if inner_relative is None or not inner.is_file() or SECRET_NAME.search(inner.name):
                        continue
                    selected[inner_relative] = None
    return list(selected)


def copy_included(source: Path, tree: Path, entries: tuple[str, ...] | list[str]) -> list[str]:
    """Copies the selected files into the copy (never over a file it already has); returns the copied paths."""
    source = Path(source).resolve()
    copied: list[str] = []
    total = 0
    for relative in included_files(source, entries):
        origin, target = source / relative, Path(tree) / relative
        try:
            size = origin.stat().st_size
        except OSError:
            continue
        if size > MAX_INCLUDE_FILE_BYTES:
            logger.info("copy_include: %s skipped (larger than %d MB)", relative, MAX_INCLUDE_FILE_BYTES // 2**20)
            continue
        if total + size > MAX_INCLUDE_TOTAL_BYTES:
            logger.info("copy_include: size cap reached, the remaining files are not copied")
            break
        if target.exists() or target.is_symlink():
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(origin, target)
        except OSError as exc:
            logger.info("copy_include: %s not copied: %s", relative, exc)
            continue
        total += size
        copied.append(relative.as_posix())
    return copied


# --------------------------------------------------------------------------- #
# setup
# --------------------------------------------------------------------------- #

def _hook_set(source: Path, config: CopySetup):
    from engine.coding.workspace.project_hooks import HOOKS_FILE, Hook, HookSet

    return HookSet(Path(source), [Hook(SETUP_EVENT, command, config.timeout_s, "", HOOKS_FILE) for command in config.setup])


async def run_setup(services: ToolTurn, context: "ToolContext", source: Path, tree: Path,
                    config: CopySetup) -> tuple[str, str]:
    """
    The setup commands in the copy `tree` of the project `source`: (status, note). The permission is asked for the
    project `source` (the context is the one of the run that makes the copy).
    """
    from engine.coding.analysis.output_digest import smart_truncate
    from engine.coding.workspace.project_hooks import authorize
    from engine.coding.workspace.worktrees import LINKED_ENV_DIRS
    from engine.tools.code.execution import run_process
    from engine.sandbox.core import PURPOSE_INSTALL, plan_for

    if not config.setup:
        return STATUS_OK, ""
    hook_set = _hook_set(source, config)
    authorization_context = dataclasses.replace(context, project_root=Path(source))
    refusal = await authorize(services, authorization_context, hook_set, summary=msg(
        "Run the setup of the isolated copies of the project {root} (in each copy, never in the project):\n\n{commands}",
        root=source, commands=hook_set.describe()))
    if refusal:
        return STATUS_SKIPPED, f"[setup of the copy not run: {refusal}]"
    tree = Path(tree)
    # The environments linked from the project (.venv, node_modules) are readable, never writable
    readable = [Path(source) / name for name in LINKED_ENV_DIRS if (Path(source) / name).is_dir()]
    work_context = dataclasses.replace(context, project_root=tree, extra_roots=())
    for hook in hook_set.hooks:
        await context.status(msg("Setup of the isolated copy: {command}", command=hook.command[:120]))
        plan = plan_for(work_context, purpose=PURPOSE_INSTALL, writable=[tree], readable=readable, cwd=tree,
                        include_project=False, timeout_s=hook.timeout_s)
        code, output = await run_process(sandboxed_shell_argv(plan.prefix, hook.command), tree, hook.timeout_s,
                                         base_env=plan.environment(), extra_env={"CARLEGID_HOOK_EVENT": SETUP_EVENT})
        if code != 0:
            return STATUS_FAILED, (f"[setup of the copy] $ {hook.command} -> FAILED (exit code {code})\n"
                                   f"{smart_truncate(output.strip() or '(no output)', OUTPUT_LIMIT)}")
    return STATUS_OK, ""


async def prepare_copy(manager: "WorktreeManager", worktree: "Worktree", context: "ToolContext | None",
                       defer_setup: bool = False) -> str:
    """
    copy_include and setup of a new copy (WorktreeManager.create, before its baseline). Returns the setup status
    ("" = nothing declared). defer_setup: the setup is left "pending" for the first turn in the copy (chat worktree).
    """
    config = await asyncio.to_thread(load_copy_setup, worktree.source)
    if config is None:
        return ""
    if context is not None:
        from engine.coding.workspace.project_hooks import global_hooks_allowed
        if not global_hooks_allowed(context):
            return STATUS_SKIPPED
    if config.copy_include:
        copied = await asyncio.to_thread(copy_included, worktree.source, worktree.path, config.copy_include)
        if copied:
            logger.info("copy_include: %d file(s) copied into %s", len(copied), worktree.path)
    if not config.setup:
        return STATUS_OK
    if defer_setup or context is None:
        return STATUS_PENDING
    async with manager.setup_lock(worktree.group):        # one permission dialog per group
        previous = manager.setup_outcome(worktree.group)
        if previous is not None:
            return previous                               # failed / not allowed for an earlier copy of the group
        try:
            status, note = await run_setup(context.services, context, worktree.source, worktree.path, config)
        except asyncio.CancelledError:
            raise
        except Exception as exc:                          # the copy is still usable: the attempt goes on
            logger.warning("Setup of the copy %s failed: %s", worktree.path, exc)
            status, note = STATUS_FAILED, f"[setup of the copy failed: {type(exc).__name__}: {exc}]"
    if status != STATUS_OK:
        manager.remember_setup(worktree.group, status)
        logger.info("Setup of %s: %s", worktree.path, note[:300])
        await context.status(note[:600])
    return status


async def run_pending_chat_setup(services: ToolTurn, context: "ToolContext") -> None:
    """
    At the start of a turn of a chat in worktree mode: the setup left pending when the worktree started (no permission
    dialog can be shown outside a turn). Nothing pending = nothing happens.
    """
    from engine.coding.workspace import chat_worktree

    root = getattr(context, "project_root", None)
    if root is None or getattr(getattr(services, "settings", None), "paths", None) is None:
        return
    worktree = chat_worktree.current(services, context.conversation_id)
    if worktree is None or worktree.setup != STATUS_PENDING or worktree.path != Path(root):
        return
    config = await asyncio.to_thread(load_copy_setup, worktree.source)
    manager = chat_worktree.manager(services)
    if config is None or not config.setup:
        status, note = STATUS_OK, ""
    else:
        from engine.coding.workspace.project_hooks import global_hooks_allowed
        if not global_hooks_allowed(context):
            return                                        # stays pending for a turn that may run it
        before = await asyncio.to_thread(manager.hash_tree, worktree.path)
        status, note = await run_setup(services, context, worktree.source, worktree.path, config)
        after = await asyncio.to_thread(manager.hash_tree, worktree.path)
        # What the setup changed is not a change of the chat: the baseline takes it in, file by file
        for name in set(before) | set(after):
            if before.get(name) != after.get(name):
                if name in after:
                    worktree.baseline[name] = after[name]
                else:
                    worktree.baseline.pop(name, None)
    worktree.setup = status
    manager.save(worktree)
    if note:
        await context.status(note[:600])
