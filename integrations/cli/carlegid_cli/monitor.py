"""
`carlegid monitor`: a live monitor of the engine in the terminal (the screen: carlegid_cli/monitor_view.py).

Every refresh is ONE request, GET /api/system/monitor?requests=N (engine/maintenance/live_monitor.py): GPU and who
holds it, CPU / RAM, the running turns with their live speeds, the newest /v1 requests, the jobs. The engine answers
it from memory and shared caches, so watching does not slow a running turn. The route is owner-only, like the
doctor: from this computer the CLI is the owner; from another device it needs an admin account's token (carlegid
login, or CARLEGID_TOKEN). The address, the key and HTTPS come from the same place as every other command (client.py).
An engine without the route (an older version) is read from its older routes instead, with fewer details, and no
more often than every LEGACY_MIN_INTERVAL_S.

    carlegid monitor                         the live screen, refreshed every 2 s; q or Ctrl-C quits
    carlegid monitor --interval 1            refresh every second (at least MIN_INTERVAL_S)
    carlegid monitor --requests 20           more API requests (0-100; a short terminal shows fewer)
    carlegid monitor --once [--json]         one snapshot as text (or the engine's answer as JSON), then exit
    carlegid monitor --color never --glyphs ascii

Read only: it never changes anything on the engine. Exit codes: 0 done (q, Ctrl-C), 1 the engine not reachable or
refused (--once), 2 a usage error.
"""

from __future__ import annotations

import argparse
import json
from contextlib import nullcontext
import os
import shutil
import signal
import sys
import time
from typing import Any, Callable, TextIO

from carlegid_cli.client import EngineClient, EngineError

COMMAND = "monitor"
EXIT_OK, EXIT_ERROR, EXIT_USAGE = 0, 1, 2
DEFAULT_INTERVAL_S = 2.0
MIN_INTERVAL_S = 0.5
LEGACY_MIN_INTERVAL_S = 5.0          # an older engine is read from four routes: not more often
MAX_REQUESTS = 100
KEY_POLL_S = 0.2                     # keys and terminal resizes are looked at this often between refreshes
OWNER_ONLY = ("the monitor is for the owner: run it on the engine's computer, or sign in with an admin account "
              "(carlegid login, or CARLEGID_TOKEN)")


def add_parser(commands) -> None:
    monitor = commands.add_parser(
        COMMAND, help="live monitor: GPU, CPU / RAM, the running turn and its speed, API requests, jobs",
        description="A live view of the running engine, refreshed in place: the GPU (VRAM, use, temperature, who "
                    "holds it, the models resident), CPU and RAM of the computer and of CarlEgid's processes, the "
                    "turn running now (model, engine, phase, live tokens/s), the last turns' speeds, the newest "
                    "/v1 requests and the background jobs. One cheap request per refresh; read only. Owner only.",
        epilog="Keys: q or Ctrl-C quits (the terminal is restored). Exit codes: 0 done, 1 the engine not reachable "
               "or refused (--once), 2 a usage error.")
    monitor.add_argument("--engine", metavar="URL", help="engine address (default: from config/settings.yaml)")
    monitor.add_argument("--once", action="store_true", help="print one snapshot and exit (no live screen)")
    monitor.add_argument("--json", action="store_true", help="with --once: print the engine's snapshot as JSON")
    monitor.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_S, metavar="SECONDS",
                         help=f"seconds between refreshes (default {DEFAULT_INTERVAL_S:g}, at least "
                              f"{MIN_INTERVAL_S:g})")
    monitor.add_argument("--requests", type=int, default=10, metavar="N",
                         help=f"recent API requests shown (default 10, 0-{MAX_REQUESTS})")
    monitor.add_argument("--color", choices=("auto", "always", "never"), default="auto",
                         help="colours (default auto: on a terminal, unless NO_COLOR is set)")
    monitor.add_argument("--glyphs", choices=("unicode", "ascii"), default=None,
                         help="sparklines and bars (default: unicode on a UTF-8 terminal, else ascii)")


# --------------------------------------------------------------------------- #
# Reading the engine
# --------------------------------------------------------------------------- #

def fetch(client: EngineClient, requests: int, timeout: float) -> dict:
    """The engine's snapshot; an engine without the route: legacy_snapshot. Raises EngineError."""
    try:
        return client.request("GET", f"/api/system/monitor?requests={requests}", timeout=timeout)
    except EngineError as exc:
        if exc.status != 404:
            raise
    return legacy_snapshot(client, requests, timeout)


def legacy_snapshot(client: EngineClient, requests: int, timeout: float) -> dict:
    """The same shape from the routes an older engine has (version, ready, the API monitor, the operations view);
    what they do not say stays None (unknown). Raises EngineError when the engine does not answer at all."""
    def get(path: str) -> Any:
        try:
            return client.request("GET", path, timeout=timeout)
        except EngineError as exc:
            if exc.status in (0, 401, 403):
                raise
            return None

    version = get("/api/version") or {}
    ready = get("/api/ready")
    requests_log = get(f"/api/api-monitor?limit={requests}")
    operations = get("/api/system/operations") or {}
    gpu, ram, turns = operations.get("gpu") or {}, operations.get("ram") or {}, operations.get("turns")
    devices = [{"index": "", "name": "", "memory_used_mb": gpu.get("used_mb"), "memory_total_mb": gpu.get("total_mb"),
                "utilization_pct": None, "temperature_c": None, "power_w": None}] if gpu.get("available") else None
    machine = None
    if ram.get("total_mb"):
        used = ram["total_mb"] - ram["available_mb"] if ram.get("available_mb") is not None else None
        machine = {"cpu_pct": None, "cpus": None, "load_1m": None, "ram_total_mb": ram["total_mb"], "ram_used_mb": used}
    return {
        "legacy": True, "version": version.get("version"), "time": time.time(), "uptime_s": None,
        "ready": {"status": ready.get("status"), "problems": {}} if isinstance(ready, dict) else
        {"status": "not ready" if ready is None and version else None, "problems": {}},
        "ollama": None,
        "gpu": {"devices": devices, "holders": None,
                "resident": [{"engine": item.get("backend") or "ollama", "model": item.get("name"), "owner": None,
                              "vram_mb": item.get("vram_mb"), "size_mb": item.get("size_mb"),
                              "context": item.get("context")} for item in operations.get("models") or []]},
        "machine": machine, "processes": None,
        "turns": {"running": None, "running_count": turns.get("running"), "waiting": turns.get("queued"),
                  "max_parallel": turns.get("max_parallel"), "recent": None} if isinstance(turns, dict) else None,
        "requests": {key: requests_log.get(key) for key in ("enabled", "total", "records")}
        if isinstance(requests_log, dict) else None,
        "jobs": operations.get("jobs") if operations else None, "calibration": None,
    }


def _problem(exc: EngineError) -> str:
    return OWNER_ONLY if exc.status in (401, 403) else exc.detail


# --------------------------------------------------------------------------- #
# The terminal
# --------------------------------------------------------------------------- #

def _is_tty(stream: Any) -> bool:
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError):
        return False


class Keys:
    """Single key presses without Enter (POSIX: cbreak mode, Ctrl-C still a signal; Windows: msvcrt); restored on
    exit. Without a terminal it only waits."""

    def __init__(self, stdin: Any):
        self._stdin, self._saved, self._fd = stdin, None, None
        self._msvcrt: Any = None

    def __enter__(self) -> "Keys":
        if not _is_tty(self._stdin):
            return self
        try:
            import termios
            import tty

            self._fd = self._stdin.fileno()
            self._saved = termios.tcgetattr(self._fd)
            tty.setcbreak(self._fd)
        except ImportError:                                   # Windows
            try:
                import msvcrt
                self._msvcrt = msvcrt
            except ImportError:
                pass
        except (OSError, ValueError, AttributeError):
            self._fd = None
        return self

    def __exit__(self, *exc: object) -> None:
        if self._saved is not None:
            import termios

            termios.tcsetattr(self._fd, termios.TCSADRAIN, self._saved)
            self._saved = None

    def read(self, timeout: float) -> str:
        """The keys pressed within `timeout` seconds ("" = none)."""
        if self._msvcrt is not None:
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                if self._msvcrt.kbhit():
                    return self._msvcrt.getwch()
                time.sleep(0.05)
            return ""
        if self._saved is None:
            time.sleep(max(0.0, timeout))
            return ""
        import select

        ready, _, _ = select.select([self._fd], [], [], max(0.0, timeout))
        return os.read(self._fd, 32).decode("utf-8", "replace") if ready else ""


class Screen:
    """The alternate screen, the cursor hidden; every frame redrawn in place; the terminal restored on exit."""

    def __init__(self, out: TextIO):
        self.out = out

    def __enter__(self) -> "Screen":
        self.out.write("\033[?1049h\033[?25l\033[H\033[2J")
        self.out.flush()
        return self

    def __exit__(self, *exc: object) -> None:
        self.out.write("\033[0m\033[?25h\033[?1049l")
        self.out.flush()

    def draw(self, lines: list[str]) -> None:
        self.out.write("\033[H" + "".join(f"{line}\033[K\r\n" for line in lines[:-1])
                       + (f"{lines[-1]}\033[K" if lines else "") + "\033[J")
        self.out.flush()


def _terminate(signum: int, frame: Any) -> None:
    raise KeyboardInterrupt                                   # SIGTERM: leave through the same restoring path


# --------------------------------------------------------------------------- #
# Command
# --------------------------------------------------------------------------- #

def _options(args: argparse.Namespace, out: TextIO, address: str):
    from carlegid_cli.monitor_view import ASCII, UNICODE, ViewOptions

    color = args.color == "always" or (args.color == "auto" and _is_tty(out) and not os.environ.get("NO_COLOR"))
    glyphs = args.glyphs or ("unicode" if "utf" in str(getattr(out, "encoding", "") or "").lower() else "ascii")
    return ViewOptions(color=color, glyphs=UNICODE if glyphs == "unicode" else ASCII, requests=args.requests,
                       address=address, live=not args.once, interval=args.interval)


def cmd_monitor(client: EngineClient, args: argparse.Namespace, out: TextIO, err: TextIO, stdin: Any = None,
                terminal_size: Callable[[], os.terminal_size] | None = None) -> int:
    from carlegid_cli.monitor_view import render

    problem = ("--json needs --once" if args.json and not args.once else
               f"--interval must be at least {MIN_INTERVAL_S:g} seconds" if args.interval < MIN_INTERVAL_S else
               f"--requests must be between 0 and {MAX_REQUESTS}" if not 0 <= args.requests <= MAX_REQUESTS else "")
    if problem:
        err.write(f"carlegid monitor: error: {problem}\n")
        return EXIT_USAGE
    size = terminal_size or (lambda: shutil.get_terminal_size((100, 40)))
    if not args.once and not _is_tty(out):              # a pipe or a file: one snapshot, never screen codes
        err.write("carlegid monitor: the output is not a terminal: one snapshot (as with --once)\n")
        args.once = True
    options = _options(args, out, client.base_url)
    timeout = max(5.0, args.interval * 2)
    if args.once:
        try:
            snapshot = fetch(client, args.requests, timeout)
        except EngineError as exc:
            err.write(f"error: {_problem(exc)}\n")
            return EXIT_ERROR
        if args.json:
            out.write(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n")
        else:
            out.write("\n".join(render(snapshot, size().columns, None, options)) + "\n")
        out.flush()
        return EXIT_OK
    return live(client, options, out, stdin if stdin is not None else sys.stdin, size, timeout)


def live(client: EngineClient, options: Any, out: TextIO, stdin: Any, size: Callable[[], os.terminal_size],
         timeout: float, keys: Any = None) -> int:
    """The live screen until q or Ctrl-C (a failed refresh keeps the last snapshot on screen with the reason).
    keys: something with read(timeout) -> str instead of the terminal's keys (tests)."""
    import threading
    from dataclasses import replace

    from carlegid_cli.monitor_view import History, render

    history, snapshot, error, view = History(), None, "", options
    previous = None
    if threading.current_thread() is threading.main_thread():
        previous = signal.signal(signal.SIGTERM, _terminate)
    try:
        with Screen(out) as screen, (Keys(stdin) if keys is None else nullcontext(keys)) as keys:
            next_refresh, shown = 0.0, None
            while True:
                now = time.monotonic()
                if now >= next_refresh:
                    try:
                        snapshot, error = fetch(client, options.requests, timeout), ""
                        history.add(snapshot)
                    except EngineError as exc:
                        error = _problem(exc) if exc.status else "the engine does not answer (retrying)"
                        history.gap()
                    slower = max(options.interval, LEGACY_MIN_INTERVAL_S)
                    view = replace(options, interval=slower) if (snapshot or {}).get("legacy") else options
                    next_refresh, shown = time.monotonic() + view.interval, None
                columns, rows = size()
                columns, rows = max(1, columns), max(1, rows)
                if shown != (columns, rows):
                    try:
                        lines = render(snapshot, columns, rows, view, history, error)
                    except Exception as exc:                  # noqa: BLE001 - a display fault never ends the monitor
                        lines = [f"carlegid monitor: display error ({type(exc).__name__}: {exc})"[:columns - 1 or 1]]
                    screen.draw(lines)
                    shown = (columns, rows)
                if "q" in keys.read(min(KEY_POLL_S, max(0.0, next_refresh - time.monotonic()))).lower():
                    return EXIT_OK
    except KeyboardInterrupt:
        return EXIT_OK
    finally:
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)


__all__ = ["COMMAND", "add_parser", "cmd_monitor", "fetch", "legacy_snapshot"]
