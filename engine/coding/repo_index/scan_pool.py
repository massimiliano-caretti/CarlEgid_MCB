"""
The first scan of a code project in worker processes (PERF-5c): parsing and extraction, ~2/3 of a cold build
(ast.parse alone 40%), run by a few worker processes while this thread writes the facts to SQLite in file order.

The output is the serial build's, byte for byte (rowids included):
  - every file's result comes from the same function (index_common.read_extract) and is consumed in file order;
  - the worker processes have the parent's sys.path and tree-sitter grammars (checked at the start: else serial);
  - a result that can depend on where it was computed is computed again here, by the call a serial build makes:
    the recursion (a file too deep for the worker: the worker is given one frame less than this thread, so anything
    too deep here fails there first), the regex extractor's time budget, a tree-sitter language that fell back to
    the regex extractor;
  - any failure (a worker that cannot start or dies, a chunk that raised) makes the rest of the build serial.

Workers: agent.repo_index_scan_workers (-1 auto = min(4, half the cores); 0 = serial; n = at most n), never more than
half the cores, at a low priority (nice). Below SCAN_PARALLEL_FROM files to read the build stays serial (starting
the processes costs more than it saves). Memory is bounded: each worker reads at most PER_WORKER chunks ahead and
at most AHEAD_FILES results wait for the writer. No worker outlives its build: closed at the end (also on an error or
a budget that stops early), killed at the engine's exit, ended by the end of its stdin and (Linux) by the kernel when
its parent thread ends (scan_worker.py).
"""

from __future__ import annotations

import atexit
import logging
import os
import pickle
import subprocess
import sys
import threading
import weakref
from pathlib import Path
from typing import Iterator

from engine.coding.repo_index import extractors
from engine.coding.repo_index.extractors.tree_sitter_generic import TREE_SITTER_LANGUAGES
from engine.coding.repo_index.index_common import SCAN_PARALLEL_FROM, _Extracted
from engine.coding.repo_index.scan_worker import frame_depth, read_frame, read_raw, write_frame

logger = logging.getLogger("engine.coding.repo_index.index")

MAX_AUTO_WORKERS = 4
NICE = 10
PER_WORKER = 2                      # chunks sent to a worker before its first reply is read
AHEAD_FILES = 1200                  # results waiting for the writer at most (bounded memory)
CHUNK_MIN, CHUNK_MAX = 8, 48
START_TIMEOUT_S = 30.0
WAIT_S = 1.0
BOOT = "import sys; sys.path.insert(0, sys.argv[1]); from engine.coding.repo_index.scan_worker import main; main()"
ENGINE_PARENT = str(Path(__file__).resolve().parents[3])
CONTEXT_BOUND_ERRORS = ("recursion", "nested", "partially extracted")

_live: "weakref.WeakSet[_Pool]" = weakref.WeakSet()


def worker_count(setting) -> int:
    """Worker processes for the setting: -1 auto (min(4, half the cores)), 0 serial, n at most n; <= half the cores."""
    try:
        wanted = int(setting)
    except (TypeError, ValueError):
        wanted = -1
    if wanted == 0:
        return 0
    half = (os.cpu_count() or 1) // 2
    return max(0, min(MAX_AUTO_WORKERS if wanted < 0 else wanted, half))


class _Failed(Exception):
    pass


class _Worker:
    def __init__(self, popen: subprocess.Popen):
        self.popen = popen
        self.outstanding = 0
        self.hello: dict | None = None
        self.alive = True


class _Pool:
    def __init__(self) -> None:
        self.cond = threading.Condition()
        self.workers: list[_Worker] = []
        self.done: dict[int, bytes] = {}            # chunk number -> its reply, pickled
        self.failed = ""
        self.closed = False
        self.chunks: list[list] = []
        self.sent = self.consumed = self.ahead = 0

    def start(self, count: int, hello: dict) -> dict[str, bool] | None:
        """The workers started and greeted; their tree-sitter grammars (all the same), or None (failed: closed)."""
        _live.add(self)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
        try:
            for _ in range(count):
                popen = subprocess.Popen([sys.executable, "-c", BOOT, ENGINE_PARENT], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=flags)
                worker = _Worker(popen)
                self.workers.append(worker)
                threading.Thread(target=self._reader, args=(worker,), name="repo-index-scan-reader",
                                 daemon=True).start()
                write_frame(popen.stdin, hello)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self.failed = f"{type(exc).__name__}: {exc}"
        with self.cond:
            self.cond.wait_for(lambda: self.failed or self.closed or all(w.hello is not None for w in self.workers),
                               START_TIMEOUT_S)
            grammars = [w.hello["tree_sitter"] for w in self.workers if w.hello is not None]
        if self.failed or self.closed or len(grammars) != count or any(g != grammars[0] for g in grammars):
            logger.info("Repository index: worker processes not used (%s): one file at a time",
                        self.failed or ("engine stopping" if self.closed else "no answer / different grammars"))
            self.close(kill=True)
            return None
        return grammars[0]

    def _reader(self, worker: _Worker) -> None:
        try:
            worker.hello = read_frame(worker.popen.stdout)
            with self.cond:
                self.cond.notify_all()
            # replies stay pickled here: the writer's thread loads them (two threads loading would fight for the GIL)
            while worker.hello is not None and (data := read_raw(worker.popen.stdout)) is not None:
                number = int.from_bytes(data[:8], "big")
                with self.cond:
                    self.done[number] = data[8:]
                    worker.outstanding -= 1
                    self.cond.notify_all()
        except Exception as exc:                            # a broken frame: the worker is not trusted any more
            logger.debug("Repository index worker reply unreadable: %s", exc)
        with self.cond:
            worker.alive = False
            if not self.closed and not self.failed:
                self.failed = f"worker {worker.popen.pid} ended"
            self.cond.notify_all()

    def _sendable(self) -> _Worker | None:
        """The worker to send the next chunk to (the least busy), when the window allows one (lock held)."""
        if self.sent >= len(self.chunks) or self.sent >= self.consumed + self.ahead:
            return None
        idle = [w for w in self.workers if w.alive and w.outstanding < PER_WORKER]
        return min(idle, key=lambda w: w.outstanding) if idle else None

    def _feeder(self) -> None:
        """Sends the chunks in order as workers free up, also while the writer is busy with SQLite. The only thread
        that writes to the workers, outside the lock: a full pipe blocks it alone (the readers keep draining)."""
        while True:
            with self.cond:
                self.cond.wait_for(lambda: self.closed or self.failed or self._sendable() is not None)
                worker = None if self.closed or self.failed else self._sendable()
                if worker is None:
                    return
                worker.outstanding += 1
                number = self.sent
                self.sent += 1
            try:
                write_frame(worker.popen.stdin, (number, self.chunks[number]))
            except (OSError, ValueError) as exc:
                with self.cond:
                    self.failed = self.failed or f"{type(exc).__name__}: {exc}"
                    self.cond.notify_all()
                return
            if number + 1 >= len(self.chunks):
                return

    def results(self, chunks: list[list], ahead: int) -> Iterator[list]:
        """The replies of the chunks, in order (_Failed when a worker fails)."""
        with self.cond:
            self.chunks, self.ahead = chunks, ahead
        threading.Thread(target=self._feeder, name="repo-index-scan-feeder", daemon=True).start()
        for number in range(len(chunks)):
            with self.cond:
                while number not in self.done:
                    if self.failed or self.closed:              # closed: the engine stops (stop_workers)
                        raise _Failed(self.failed or "closed")
                    self.cond.wait(WAIT_S)
                data = self.done.pop(number)
                self.consumed = number + 1
                self.cond.notify_all()
            try:
                ok, payload = pickle.loads(data)
            except Exception as exc:                        # a broken reply: this thread does the rest
                raise _Failed(f"reply unreadable: {exc}") from exc
            if not ok:
                raise _Failed(str(payload))
            yield payload

    def close(self, kill: bool = False) -> None:
        with self.cond:
            self.closed = True
            self.cond.notify_all()
        for worker in self.workers:
            popen = worker.popen
            try:
                if kill:
                    popen.kill()
                else:
                    popen.stdin.close()                     # the end of its input: the worker exits
                popen.wait(timeout=5)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                try:
                    popen.kill()
                    popen.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            for stream in (popen.stdin, popen.stdout):
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass
        _live.discard(self)


@atexit.register
def stop_workers() -> int:
    """The engine stops (engine/app/main.py) or exits: the workers of a build still running end now (never orphans;
    the build goes on in its own thread, one file at a time, with the same result). How many pools were running."""
    pools = list(_live)
    for pool in pools:
        pool.close(kill=True)
    return len(pools)


def _context_bound(item: _Extracted | None, tree_sitter: dict[str, bool]) -> bool:
    """A result that can depend on where it was computed: computed again by this thread (see the module doc)."""
    facts = item.facts if item is not None else None
    if facts is None:
        return False
    if facts.error and any(marker in facts.error for marker in CONTEXT_BOUND_ERRORS):
        return True
    return facts.source == "regex" and tree_sitter.get(facts.language, False)


def parallel_items(index, files: list[str], known: dict, workers: int) -> Iterator[_Extracted | None]:
    """What index._read returns for every file, in order (RefreshMixin._items), extraction by worker processes."""
    # the recursion left to an extraction of a serial build: genexpr -> _read -> read_extract -> extract_data ->
    # extract, the generator at this frame's depth
    headroom = sys.getrecursionlimit() - (frame_depth() + 4)
    prepared = [index._job(relative, known.get(relative)) for relative in files]
    pending = [number for number, (_, job) in enumerate(prepared) if job is not None]
    languages = sorted({extractors.language_of(files[number]) for number in pending}
                       & (extractors.JS_FAMILY | set(TREE_SITTER_LANGUAGES)))
    pool, tree_sitter = None, None
    if len(pending) >= SCAN_PARALLEL_FROM and sys.executable:
        pool = _Pool()
        tree_sitter = pool.start(workers, {
            "sys_path": list(sys.path), "parent": os.getpid(), "nice": NICE, "root": str(index.root),
            "use_tree_sitter": index.use_tree_sitter, "languages": languages, "headroom": headroom})
        mine = {language: bool(index.use_tree_sitter and extractors.tree_sitter_available(language))
                for language in languages}
        if tree_sitter is not None and tree_sitter != mine:
            logger.info("Repository index: the worker processes' grammars differ from the engine's: one file at a time")
            pool.close(kill=True)
            tree_sitter = None
    cursor = 0
    try:
        if tree_sitter is not None:
            size = max(CHUNK_MIN, min(CHUNK_MAX, len(pending) // (workers * 16)))
            chunks = [pending[start:start + size] for start in range(0, len(pending), size)]
            replies = pool.results([[prepared[number][1][1:6] for number in chunk] for chunk in chunks],
                                   max(workers * PER_WORKER, AHEAD_FILES // size))
            try:
                for chunk, reply in zip(chunks, replies):
                    if len(reply) != len(chunk):
                        raise _Failed(f"{len(reply)} results for {len(chunk)} files")
                    for number, item in zip(chunk, reply):
                        while cursor < number:              # unchanged / too large files: known already
                            yield prepared[cursor][0]
                            cursor += 1
                        if _context_bound(item, tree_sitter):
                            item = index._read(files[number], known.get(files[number]))
                        yield item
                        cursor += 1
                pool.close()                                # every chunk answered: the workers end now
            except _Failed as exc:
                logger.warning("Repository index: a worker process failed (%s): the rest one file at a time", exc)
                pool.close(kill=True)
        for number in range(cursor, len(files)):            # serial: the rest, or everything
            item, job = prepared[number]
            yield item if job is None else index._read(files[number], known.get(files[number]))
    finally:
        if pool is not None and not pool.closed:            # stopped early (a budget, an error): killed at once
            pool.close(kill=True)
