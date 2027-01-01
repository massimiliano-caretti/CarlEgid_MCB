"""
Incremental repository graph index ("search before writing", technique 11).

One SQLite database per project (data/repo_index/<hash>.db) with files, symbols, imports, references (calls),
tests <-> code links and git co-change / churn; see index.py for the schema and extractors.py for the languages.

Public API (all safe to call from worker threads; none raises into the caller's turn):

    get_index(root)                      the RepoIndex of a project (created on first use) or None when disabled
    ready_index(root, wait_s)            the index once a complete build exists: starts the background build when
                                         needed and waits up to wait_s (progress in the activity line); None if not ready
    existing_index(root)                 the index only if a complete build already exists (never builds)
    start_background_build(root)         build / refresh in a daemon thread (project open)
    related_context(root, ...)           ranked context (definitions, callers/callees, tests, co-change) -> RelatedContext
    explorer_hints(root, question)       short index digest for the explorer
    after_write(context, path, before, after) -> str
                                         CarlEgid's own edits: re-index the file now and return the
                                         "search before writing" note for new functions / classes ("" when none)
    build_status(root)                   progress of the build (state, done, total)

Semantic code search (semantic.py): embeddings of code chunks stored in the same database by content hash, built in
the background only when the embedding model fits next to the main model; search_code / find_related fuse them with
the text / graph results by RRF and degrade to text search when they are not built.

LSP (engine/coding/lsp) is an optional precise symbol source: files of the regex-extracted languages re-indexed
after an edit take the documentSymbol of an already running language server (lsp_source.py); never required.

The first scan of a project (and a refresh of many changed files) parses in worker processes (scan_pool.py, PERF-5c):
the same database as a scan in one thread, rowids included.

Settings (agent.*): repo_index (on/off), repo_index_max_files, repo_index_git_commits, repo_index_duplicate_notes,
repo_index_scan_workers (-1 auto, 0 serial).
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from engine.coding.repo_index.index import RepoIndex, db_path_for, default_db_dir
from engine.coding.repo_index.retrieval import RelatedContext, related

logger = logging.getLogger(__name__)

DEFAULT_MAX_FILES = 50_000
DEFAULT_GIT_COMMITS = 300
ACTIVITY_PHASE = "tool:repo_index"          # shown as "Running repo_index… (n/m files)" by the activity line

_registry: dict[str, RepoIndex] = {}
_threads: dict[str, threading.Thread] = {}
_registry_lock = threading.Lock()
_pruned = False


def _agent_setting(name: str, default: Any) -> Any:
    try:
        from engine.core.settings import get_settings
        return getattr(get_settings().agent, name, default)
    except Exception:
        return default


def enabled() -> bool:
    return _agent_setting("repo_index", True) is not False


def _key(root: Path) -> str:
    return str(Path(root).resolve())


def _prune_stale(directory: Path) -> None:
    """Index databases of folders that no longer exist are deleted (once per process)."""
    global _pruned
    if _pruned:
        return
    _pruned = True
    try:
        for db in directory.glob("*.db"):
            try:
                with contextlib.closing(sqlite3.connect(str(db), timeout=1)) as connection:   # closed on errors too
                    row = connection.execute("SELECT value FROM meta WHERE key = 'root'").fetchone()
            except sqlite3.Error:
                continue
            if row and row[0] and not Path(row[0]).exists():
                for suffix in ("", "-wal", "-shm"):
                    try:
                        Path(f"{db}{suffix}").unlink(missing_ok=True)
                    except OSError:
                        pass
    except OSError:
        pass


def get_index(root: Path | str | None, create: bool = True) -> RepoIndex | None:
    if root is None or not enabled():
        return None
    root = Path(root)
    if not root.is_dir():
        return None
    key = _key(root)
    with _registry_lock:
        index = _registry.get(key)
        if index is not None or not create:
            if index is not None and not Path(index.db_path).exists():       # database removed under us
                _registry.pop(key, None)
                index = None
            if index is not None or not create:
                return index
        directory = default_db_dir()
        _prune_stale(directory)
        try:
            index = RepoIndex(root, db_path_for(root, directory),
                              max_files=int(_agent_setting("repo_index_max_files", DEFAULT_MAX_FILES) or DEFAULT_MAX_FILES),
                              git_commits=int(_agent_setting("repo_index_git_commits", DEFAULT_GIT_COMMITS) or 0),
                              scan_workers=_agent_setting("repo_index_scan_workers", -1))
        except (sqlite3.Error, OSError) as exc:
            logger.warning("Repository index not available for %s: %s", root, exc)
            return None
        _registry[key] = index
        return index


def existing_index(root: Path | str | None) -> RepoIndex | None:
    """The index of root if a complete build exists (on disk or in memory); never starts a build."""
    if root is None or not enabled():
        return None
    root = Path(root)
    with _registry_lock:
        index = _registry.get(_key(root))
    if index is None:
        if not db_path_for(root, default_db_dir()).exists():
            return None
        index = get_index(root)
    return index if index is not None and index.complete else None


def _run_build(index: RepoIndex) -> None:
    try:
        index.refresh()
    except Exception as exc:
        logger.warning("Repository index build failed for %s: %s", index.root, exc, exc_info=True)


def start_background_build(root: Path | str | None) -> bool:
    """Build / refresh the index in a daemon thread (no-op when one is running). True when started."""
    index = get_index(root)
    if index is None:
        return False
    key = _key(index.root)
    with _registry_lock:
        thread = _threads.get(key)
        if thread is not None and thread.is_alive():
            return False
        context = contextvars.copy_context()
        thread = threading.Thread(target=context.run, args=(_run_build, index), name=f"repo-index-{index.root.name}",
                                  daemon=True)
        _threads[key] = thread
        thread.start()
    return True


def building(root: Path | str | None) -> bool:
    if root is None:
        return False
    thread = _threads.get(_key(Path(root)))
    return thread is not None and thread.is_alive()


def build_status(root: Path | str | None) -> dict:
    index = get_index(root, create=False) if root is not None else None
    if index is None:
        return {"state": "none"}
    status = index.progress.as_dict()
    status["complete"] = index.complete
    status["running"] = building(root)
    return status


def ready_index(root: Path | str | None, wait_s: float = 2.0, fresh: bool = True) -> RepoIndex | None:
    """
    The complete index of root, refreshed for external changes (throttled), or None when it is not ready within
    wait_s. Starts the background build when needed; while waiting the activity line shows the progress.
    """
    index = get_index(root)
    if index is None:
        return None
    if index.complete:
        if building(root):
            return index                        # a refresh is running: the previous complete state is usable
        if fresh:
            if not index.swept_in_this_process:
                start_background_build(root)    # index of an earlier session: catch up in the background
                return index
            try:
                index.ensure_fresh()
            except Exception as exc:
                logger.debug("Repository index refresh failed: %s", exc)
        return index
    start_background_build(root)
    deadline = time.monotonic() + max(0.0, wait_s)
    if wait_s > 0:
        from engine.agents.runs import activity
        with activity.phase(ACTIVITY_PHASE):
            while time.monotonic() < deadline and building(root):
                progress = index.progress
                if progress.total:
                    activity.report(ACTIVITY_PHASE, progress=(progress.done, progress.total),
                                    label=f"indexing {progress.done}/{progress.total} files")
                time.sleep(0.05)
    return index if index.complete and not building(root) else None


def wait_for_build(root: Path | str | None, timeout_s: float = 60.0) -> bool:
    """Blocks until the background build of root ends (tests, tools that need the full index)."""
    key = _key(Path(root)) if root is not None else ""
    thread = _threads.get(key)
    if thread is not None:
        thread.join(timeout_s)
    index = get_index(root, create=False)
    return bool(index and index.complete)


def related_context(root: Path | str | None, query: str = "", symbols: list[str] | None = None,
                    files: list[str] | None = None, hops: int = 2, limit: int = 40,
                    wait_s: float = 0.0) -> RelatedContext | None:
    index = ready_index(root, wait_s=wait_s)
    if index is None:
        return None
    try:
        return related(index, query=query, symbols=symbols, files=files, hops=hops, limit=limit)
    except sqlite3.Error as exc:
        logger.warning("Repository index query failed: %s", exc)
        return None


def explorer_hints(root: Path | str | None, question: str, max_chars: int = 1200) -> str:
    """Digest of the index for a question (definitions, callers, tests) given to the explorer as a starting point."""
    try:
        context = related_context(root, query=question, hops=1, limit=24)
    except Exception as exc:
        logger.debug("Explorer hints failed: %s", exc)
        return ""
    if context is None or not context.items:
        return ""
    body = context.format(max_per_kind=5, max_chars=max_chars)
    return ("Starting points from the repository index (symbols / callers / tests related to the question; "
            f"verify by reading the code):\n{body}") if body else ""


def after_write_sync(project_root: Path | None, path: Path, before: str | None, after: str | None,
                     conversation_id: str = "") -> str:
    """Re-index an edited file and return the duplicate-helper note ("" when none). Never raises."""
    try:
        if project_root is None or not enabled():
            return ""
        root = Path(project_root).resolve()
        try:
            relative = Path(path).resolve().relative_to(root).as_posix()
        except ValueError:
            return ""
        from engine.coding.repo_index.walker import is_source
        if not is_source(relative):
            return ""
        index = get_index(root)
        if index is None:
            return ""
        if not index.complete:
            # first edit in a project not indexed yet: small projects are built now, big ones in the background
            index = ready_index(root, wait_s=1.5, fresh=False)
            if index is None:
                return ""
        if building(root):
            return ""                           # the running build picks the file up (mtime) and holds the lock
        index.update_paths([Path(path)])
        if _agent_setting("repo_index_duplicate_notes", True) is False:
            return ""
        from engine.coding.repo_index.duplicates import duplicate_note
        return duplicate_note(index, relative, before, after, conversation_id)
    except Exception as exc:
        logger.warning("Repository index update after an edit failed: %s", exc, exc_info=True)
        return ""


async def after_write(context: Any, path: Path, before: str | None, after: str | None) -> str:
    """Edit tools hook: "\\n\\n<note>" to append to the tool result, or ""."""
    root = getattr(context, "project_root", None)
    if root is None:
        return ""
    index = get_index(root, create=False)
    if index is not None:                       # optional precise symbols from language servers already running
        from engine.coding.repo_index.lsp_source import make_provider
        index.set_lsp_source(make_provider(asyncio.get_running_loop()))
    note = await asyncio.to_thread(after_write_sync, root, path, before, after,
                                   str(getattr(context, "conversation_id", "") or ""))
    return f"\n\n{note}" if note else ""


def forget(root: Path | str) -> None:
    """Drops the in-memory index of root (tests; the database stays)."""
    with _registry_lock:
        index = _registry.pop(_key(Path(root)), None)
    if index is not None:
        index.close()


__all__ = ["RepoIndex", "RelatedContext", "after_write", "after_write_sync", "build_status", "building",
           "existing_index", "explorer_hints", "forget", "get_index", "ready_index", "related", "related_context",
           "start_background_build", "wait_for_build"]
