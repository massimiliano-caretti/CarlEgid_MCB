"""
What a temporary chat's turn starts outside its own task, installed with the write guard (write_guard.install):

  - programs: every subprocess.Popen (asyncio's subprocesses and the spawn helpers go through it) and os.posix_spawn /
    posix_spawnp started while the scope is active gets temporary_scope.subprocess_env() over its environment, so its
    temporary files and caches land in the chat's tmp/;
  - threads: a threading.Thread started in the scope runs in a copy of the starting context with a lease
    (temporary_scope.work_lease): it works for the chat only until the task (or thread) that started it ends, so a
    long-lived thread started lazily in a turn (a proxy, a camera feed, a reader, a server's worker) is ordinary
    again once that turn's task ends; a task submitted to a ThreadPoolExecutor (loop.run_in_executor included) runs
    in the submitter's context for that task only; a pool's own worker threads are never bound to the chat;
  - SQLite: a connection opened in the scope (sqlite3.connect) gets the write authorizer of sql_guard.py (the audit
    event of a new handle comes before the connection can be used: it cannot set it).

Outside a temporary chat each hook calls the original at once.
"""

from __future__ import annotations

import concurrent.futures.thread as pool_threads
import contextvars
import functools
import os
import sqlite3
import subprocess
import threading

from engine.core import temporary_scope

_original_execute_child = subprocess.Popen._execute_child
_original_posix_spawn = getattr(os, "posix_spawn", None)
_original_posix_spawnp = getattr(os, "posix_spawnp", None)
_original_thread_start = threading.Thread.start
_original_submit = pool_threads.ThreadPoolExecutor.submit
_original_connect = sqlite3.connect


def install() -> None:
    subprocess.Popen._execute_child = _execute_child
    if _original_posix_spawn is not None:
        os.posix_spawn = functools.wraps(_original_posix_spawn)(_spawn(_original_posix_spawn))
    if _original_posix_spawnp is not None:
        os.posix_spawnp = functools.wraps(_original_posix_spawnp)(_spawn(_original_posix_spawnp))
    threading.Thread.start = _thread_start
    pool_threads.ThreadPoolExecutor.submit = _submit
    sqlite3.connect = _connect


def with_scope(env):
    """The environment a program gets now: env (None = this process's) with the chat's folders over it."""
    extra = temporary_scope.subprocess_env()
    if not extra:
        return env
    return {**(os.environ if env is None else env), **extra}


def _execute_child(self, args, executable, preexec_fn, close_fds, pass_fds, cwd, env, *rest, **kwargs):
    return _original_execute_child(self, args, executable, preexec_fn, close_fds, pass_fds, cwd, with_scope(env),
                                   *rest, **kwargs)


def _spawn(original):
    def spawn(path, argv, env, *args, **kwargs):
        return original(path, argv, with_scope(env), *args, **kwargs)
    return spawn


def _thread_start(self) -> None:
    if temporary_scope.active() and getattr(self, "_target", None) is not pool_threads._worker:
        context = contextvars.copy_context()
        context.run(temporary_scope.hold, temporary_scope.work_lease())
        run = self.run
        self.run = lambda: context.run(run)
    _original_thread_start(self)


def _submit(self, fn, /, *args, **kwargs):
    if temporary_scope.active():
        return _original_submit(self, contextvars.copy_context().run, fn, *args, **kwargs)
    return _original_submit(self, fn, *args, **kwargs)


@functools.wraps(_original_connect)
def _connect(*args, **kwargs):
    connection = _original_connect(*args, **kwargs)
    if temporary_scope.active():
        from engine.storage.temporary_chat.sql_guard import guard_new_connection
        guard_new_connection(connection)
    return connection
