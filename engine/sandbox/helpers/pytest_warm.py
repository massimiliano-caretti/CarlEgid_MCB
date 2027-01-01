"""
Warm pytest server (run in the project's interpreter, inside the test sandbox; engine/sandbox/core/warm_tests.py
starts it and talks to it). Standard library only: it runs under any Python the project uses.

At start it does what every cold `python -m pytest` does before reading the project: imports pytest, pytest's own
plugins and the installed plugins of the `pytest11` entry points. It NEVER imports a module of the project: sys.path
is the cold run's (the current folder first, as `-m` puts it), a plugin whose file lies in the current folder is
skipped, and a module from the current folder found in sys.modules afterwards makes the server refuse every run
("unsafe"), as does a thread left running by an import (a fork would copy a half-held lock).

Then one JSON request per line on stdin:
    {"argv": [pytest arguments], "timeout": seconds, "head": bytes, "tail": bytes}
For each one it forks: the child starts its own session (a process group the server can kill), reads /dev/null as
stdin, writes stdout and stderr into one pipe (as the cold run's single stream), reseeds `random`, and runs pytest
exactly as `python -m pytest <argv>` does (runpy, run_name "__main__"); every module of the project is imported fresh
in the child, which then exits. The parent's state never changes between runs, so an edited module, a changed
conftest.py or a new file is read as a cold run reads it.
The answer, one JSON line: {"code": exit code, "output": base64 of the output (its head and tail beyond the limits,
as the engine's CappedOutput keeps it), "timed_out": bool, "seconds": float}.
The first line written at start: {"ready": true, "unsafe": "" or why, "top_level": [preloaded top-level names],
"site_dirs": [the sys.path folders outside the current folder], "pid": ...}.

Usage: python pytest_warm.py            (stdin / stdout are the protocol; it ends at the end of stdin)
"""

import base64
import json
import os
import select
import signal
import sys
import time
import traceback

HELPER_DIR = os.path.dirname(os.path.abspath(__file__))
TERM_GRACE_S = 2.0
READ_CHUNK = 65536
PROTOCOL_FDS = []                                          # the server's private stdin / stdout (closed in a child)


def _under(path, folder):
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _cold_sys_path(cwd):
    """sys.path as `python -m pytest` started in cwd has it: the current folder first (unless safe_path), no helper."""
    if sys.path and os.path.realpath(sys.path[0] or ".") == os.path.realpath(HELPER_DIR):
        del sys.path[0]
    if not getattr(sys.flags, "safe_path", False):
        sys.path.insert(0, cwd)


def _preload(cwd):
    """Imports pytest and its plugins (never the project's modules); returns why the server is unsafe ("" = safe)."""
    import importlib
    import threading
    import pytest  # noqa: F401
    try:
        from _pytest.config import default_plugins
    except ImportError:
        default_plugins = ()
    for name in default_plugins:
        try:
            importlib.import_module("_pytest." + name)
        except Exception:
            pass
    if not os.environ.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD"):
        try:
            from importlib.metadata import entry_points
            found = entry_points()
            plugins = found.select(group="pytest11") if hasattr(found, "select") else found.get("pytest11", [])
        except Exception:
            plugins = []
        import importlib.util
        for plugin in plugins:
            module = str(getattr(plugin, "module", "") or plugin.value.split(":")[0]).strip()
            try:
                spec = importlib.util.find_spec(module.split(".")[0])
                origin = getattr(spec, "origin", None) or ""
                locations = list(getattr(spec, "submodule_search_locations", None) or [])
                if any(_under(path, cwd) for path in [origin, *locations] if path):
                    continue                               # the project's own plugin: read fresh in every run
                importlib.import_module(module)
            except Exception:
                pass                                       # the run itself reports it, as a cold run would
    for name, module in list(sys.modules.items()):
        path = getattr(module, "__file__", None)
        if path and _under(path, cwd):
            return f"a module of the current folder was imported at start: {name}"
    if threading.active_count() != 1:
        return f"{threading.active_count()} threads after the imports"
    return ""


def _capped(chunks_head, tail, dropped):
    data = bytes(chunks_head)
    if dropped:
        data += f"\n[... {dropped} bytes of output omitted ...]\n".encode()
    return data + bytes(tail)


def _exit_code(error):
    """The exit code Python gives a SystemExit escaping the main module."""
    code = error.code
    if code is None:
        return 0
    if isinstance(code, int):
        return code
    try:
        sys.stderr.write(f"{code}\n")
    except Exception:
        pass
    return 1


def _child(argv, write_fd):
    """In the forked child: pytest as `python -m pytest argv`; never returns."""
    code = 1
    try:
        os.setsid()
        for fd in PROTOCOL_FDS:                            # the child never holds (or writes) the protocol
            try:
                os.close(fd)
            except OSError:
                pass
        null = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null, 0)
        os.dup2(write_fd, 1)
        os.dup2(write_fd, 2)
        for fd in (null, write_fd):
            if fd > 2:
                os.close(fd)
        if "random" in sys.modules:
            sys.modules["random"].seed()                   # a cold run starts from a fresh seed
        import runpy
        sys.argv = ["pytest"] + list(argv)
        try:
            runpy.run_module("pytest", run_name="__main__", alter_sys=True)
            code = 0
        except SystemExit as error:
            code = _exit_code(error)
        except BaseException:
            traceback.print_exc()
            code = 1
        try:
            import atexit
            atexit._run_exitfuncs()
        except BaseException:
            pass
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except Exception:
                pass
    finally:
        os._exit(code & 0xFF)                              # what the system makes of sys.exit(code) in a cold run


def _kill(pid):
    for sig, wait in ((signal.SIGTERM, TERM_GRACE_S), (signal.SIGKILL, 5.0)):
        try:
            os.killpg(pid, sig)
        except OSError:
            pass
        end = time.monotonic() + wait
        while time.monotonic() < end:
            try:
                done, _status = os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                return
            if done:
                return
            time.sleep(0.02)


def _run(request):
    argv, timeout = list(request.get("argv") or []), float(request.get("timeout") or 900)
    head_limit, tail_limit = int(request.get("head") or 2**20), int(request.get("tail") or 4 * 2**20)
    for stream in (sys.stdout, sys.stderr):                # nothing buffered here may reach the child's output
        try:
            stream.flush()
        except Exception:
            pass
    read_fd, write_fd = os.pipe()
    started = time.monotonic()
    pid = os.fork()
    if pid == 0:
        os.close(read_fd)
        _child(argv, write_fd)
    os.close(write_fd)
    head, tail, total = bytearray(), bytearray(), 0
    deadline, timed_out = started + timeout, False
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            timed_out = True
            break
        ready, _, _ = select.select([read_fd], [], [], min(left, 1.0))
        if not ready:
            continue
        chunk = os.read(read_fd, READ_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        room = head_limit - len(head)
        if room > 0:
            head += chunk[:room]
            chunk = chunk[room:]
        if chunk:
            tail += chunk
            if len(tail) > 2 * tail_limit:
                del tail[:len(tail) - tail_limit]
    os.close(read_fd)
    if timed_out:
        _kill(pid)
        code = -1
    else:
        while True:
            left = deadline - time.monotonic()
            done, status = os.waitpid(pid, os.WNOHANG)
            if done:
                code = os.waitstatus_to_exitcode(status) if hasattr(os, "waitstatus_to_exitcode") else (
                    os.WEXITSTATUS(status) if os.WIFEXITED(status) else -os.WTERMSIG(status))
                break
            if left <= 0:
                timed_out = True
                _kill(pid)
                code = -1
                break
            time.sleep(0.005)
    tail = tail[-tail_limit:] if tail else tail
    dropped = max(0, total - len(head) - len(tail))
    return {"code": code, "timed_out": timed_out, "seconds": round(time.monotonic() - started, 3),
            "output": base64.b64encode(_capped(head, tail, dropped)).decode("ascii")}


def main():
    cwd = os.getcwd()
    # The protocol keeps private copies of stdin / stdout: a print of an imported module never corrupts it
    requests = os.fdopen(os.dup(0), "rb", buffering=0)
    replies = os.fdopen(os.dup(1), "wb", buffering=0)
    PROTOCOL_FDS.extend([requests.fileno(), replies.fileno()])
    null = os.open(os.devnull, os.O_RDWR)
    os.dup2(null, 0)
    os.dup2(2, 1)
    os.close(null)
    _cold_sys_path(cwd)
    started = time.monotonic()
    try:
        unsafe = _preload(cwd)
    except BaseException as error:                         # pytest missing, a broken install: every run goes cold
        unsafe = f"preload failed: {type(error).__name__}: {error}"
    top = sorted({name.split(".")[0] for name in sys.modules})
    site_dirs = [path for path in sys.path if path and os.path.isdir(path) and not _under(path, cwd)]
    files = sorted({str(getattr(module, "__file__", "") or "") for module in list(sys.modules.values())} - {""})
    replies.write((json.dumps({"ready": True, "unsafe": unsafe, "top_level": top, "site_dirs": site_dirs,
                               "files": files, "pid": os.getpid(),
                               "preload_s": round(time.monotonic() - started, 3)}) + "\n").encode())
    buffer = b""
    while True:
        chunk = requests.read(65536)
        if not chunk:
            return 0
        buffer += chunk
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            if not line.strip():
                continue
            try:
                request = json.loads(line)
                if request.get("quit"):
                    return 0
                reply = {"error": unsafe} if unsafe else _run(request)
            except Exception as error:
                reply = {"error": f"{type(error).__name__}: {error}"}
            replies.write((json.dumps(reply) + "\n").encode())


if __name__ == "__main__":
    sys.exit(main())
