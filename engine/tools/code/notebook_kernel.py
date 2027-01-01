"""
The machine kernels of CodiCEBook notebooks (docs/ARTIFACTS.md §5 "notebook", the `kernel` capability): one Jupyter
kernel per notebook, started only after a human click, kept while the notebook works and closed by itself when idle.

The kernel speaks the Jupyter protocol (jupyter_client; ipykernel, or IJulia / IRkernel: notebook_languages.py), all
in the AGENT's environment, not the engine's: the engine starts engine/sandbox/helpers/notebook_kernel.py there, which
starts the kernel as its child and relays the protocol as JSON lines; the engine never imports jupyter_client. Both run
under the SAME sandbox plan as python_session (plan_for, purpose "script"): the network off, the resource limits (memory:
the notebook's own setting), no secret environment variables, the HOME hidden, the agent's environment read-only, the
notebook's own working folder the only writable one (sandbox_plan below). Kernels never run in the engine's process.

    host().open(key, ...)        the notebook's kernel, started under plan_factory() (KernelRefused: budget, refusal)
    kernel.execute(run, cell, code)   queued in the kernel; its events stream to the waiters and to on_event
    kernel.wait(after, timeout)  the events after a sequence number (a long poll), or a resync with every run kept
    kernel.complete(code, pos)   the kernel's own completion at the cursor (never while a cell runs; bounded wait)
    kernel.interrupt() / host().close(key, reason) / host().close_idle() / shutdown_all()

The page closed while a cell runs (decided 2026-12-15): nothing stops. The kernel and its queue go on; every run's
outputs are kept here (as the notebook would hold them) until a page of the notebook acknowledges them, so the owner
who opens it again sees what ran meanwhile, live if it is still running. A kernel whose results nobody has seen yet is
kept UNSEEN_KEEP_S (not the idle timeout) for him to come back; the engine stopping ends it. Idleness counts executions
only: a page left open does not keep a kernel alive. A run that finishes while no page follows the kernel (no long
poll for FOLLOW_GRACE_S) is written into the notebook by the engine itself (the on_unseen hook: kernel_results.py, a
new version of the .ipynb) and acknowledged: never lost after the 24 h keep, never written twice; so are the results
still kept when the kernel closes with no page following it.

The budget (interface.notebook_kernel_budget, default 1 on this 8 GB machine): a notebook opening a kernel while that
many others hold one is refused, naming the one that holds it (never queued); its owner may close it from there.
Widgets (interface.notebook_widgets): the comms, relayed both ways and their models kept, are notebook_comms.py.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from engine.core.i18n import msg
from engine.core.platform import spawn
from engine.core.platform.os_support import kill_tree
from engine.tools.code.notebook_comms import COMM_EVENTS, comm_event, widget_state

if TYPE_CHECKING:
    from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

HELPER = Path(__file__).resolve().parents[2] / "sandbox" / "helpers" / "notebook_kernel.py"
MARKER = "@@CodiCEBook@@"
STREAM_CHARS = 200_000                  # per run: the rest goes to a file of the notebook's folder (the helper)
START_TIMEOUT_S = 60
LINE_LIMIT_BYTES = 64 * 1024 * 1024
MAX_EVENTS = 5000                       # kept for the live stream; a page further behind gets a resync of the runs
MAX_RUNS = 400                          # runs kept until a page acknowledges them (the oldest seen ones go first)
UNSEEN_KEEP_S = 24 * 3600               # a kernel holding results nobody has seen waits this long for its owner
INTERRUPT_GRACE_S = 15                  # a cell over its time limit is interrupted; still running this long after: closed
FOLLOW_GRACE_S = 45.0                   # a page that long polled within this is following the kernel (polls <= 20 s)
WRITE_DELAY_S = 2.0                     # results of unwatched runs written this long after the last one finished
COMPLETE_TIMEOUT_S = 3.0                # a completion not answered by then is answered empty (jedi loads in ~1 s)
MAX_PENDING_COMPLETIONS = 8
FINISHED = ("ok", "error", "aborted", "dead")


@dataclass(frozen=True)
class KernelLimits:
    memory_mb: int = 4096
    cell_s: float = 7200.0              # 0 = no limit
    idle_s: float = 1800.0
    budget: int = 1
    output_bytes: int = 1024 * 1024     # a single output larger than this leaves the .ipynb (the runtime's hook)

    @classmethod
    def from_settings(cls, interface: Any) -> "KernelLimits":
        def number(name, default):
            value = getattr(interface, name, default)
            return default if value is None else value
        return cls(max(512, int(number("notebook_kernel_memory_mb", 4096))),
                   max(0.0, float(number("notebook_kernel_cell_minutes", 120))) * 60,
                   max(1.0, float(number("notebook_kernel_idle_minutes", 30))) * 60,
                   max(1, int(number("notebook_kernel_budget", 1))),
                   int(max(0.05, float(number("notebook_output_mb", 1.0))) * 1024 * 1024))


class KernelRefused(Exception):
    """A kernel that cannot start (budget, sandbox, missing ipykernel): the HTTP status and the message shown."""

    def __init__(self, status: int, message: str, holder: dict | None = None):
        super().__init__(message)
        self.status, self.message, self.holder = status, message, holder


def code_hash(code: str) -> str:
    """The page's own hash (applice_kit.js CarlEgidKit.hash: FNV-1a over UTF-16 code units, base 36), so a page
    matches a run to the code it ran."""
    data = code.encode("utf-16-le", "surrogatepass")
    value = 2166136261
    for at in range(0, len(data), 2):
        value = ((value ^ (data[at] | data[at + 1] << 8)) * 16777619) & 0xFFFFFFFF
    digits, text = "0123456789abcdefghijklmnopqrstuvwxyz", ""
    while True:
        value, rest = divmod(value, 36)
        text = digits[rest] + text
        if not value:
            return text


@dataclass
class Run:
    run_id: str
    cell_id: str
    code_hash: str
    status: str = "queued"              # queued | running | ok | error | aborted | dead
    count: int | None = None
    seconds: float = 0.0
    total: int = 0                      # characters of the streams (the page shows `shown` of them)
    outputs: list = field(default_factory=list)
    cut: dict | None = None             # {shown, file}: the whole text in the notebook's folder
    displays: dict = field(default_factory=dict)   # display_id -> indexes in outputs (update_display_data)
    clear_next: bool = False
    started: float = 0.0
    limited: bool = False               # interrupted by the cell time limit
    interrupted: bool = False           # a Stop (or the time limit) reached it while it ran
    finished_at: float = 0.0            # wall time of its end
    unwatched: bool = False             # it finished while no page followed the kernel
    files: dict | None = None           # {read, wrote, more}: the paths the cell opened (the helper's audit hook)

    def public(self) -> dict[str, Any]:
        return {"run": self.run_id, "cell": self.cell_id, "code_hash": self.code_hash, "status": self.status,
                "count": self.count, "seconds": self.seconds, "total": self.total, "outputs": self.outputs,
                "cut": self.cut, "limited": self.limited, "finished_at": self.finished_at}

    def clear_if_waiting(self) -> None:
        if self.clear_next:
            self.outputs, self.displays, self.clear_next = [], {}, False


OutputHook = Callable[[dict], Awaitable[dict]]
UnseenHook = Callable[["NotebookKernel", list], Awaitable[list]]     # the runs to write -> the run ids handled


class NotebookKernel:
    """One notebook's kernel: the helper process, its runs and the event stream of its page."""
    on_event: Callable[[dict], None] | None = None      # each event, as pushed (the run record: runtime/provenance.py)

    def __init__(self, key: str, owner: str | None, title: str, process: Any, plan: Any, folder: Path,
                 limits: KernelLimits, on_output: OutputHook | None = None, access: Any = None,
                 on_unseen: UnseenHook | None = None):
        self.key, self.owner, self.title, self.process, self.plan = key, owner, title, process, plan
        self.folder, self.limits, self.on_output = folder, limits, on_output
        self.access, self.on_unseen = access, on_unseen
        self.followed_at = time.monotonic()                 # the page that opened it follows it
        self._completions: dict[str, asyncio.Future] = {}
        self._writing: asyncio.Task | None = None
        self.info: dict[str, Any] = {}
        self.events: deque = deque()
        self.seq = 0
        self.runs: dict[str, Run] = {}
        self.order: list[str] = []
        self.started_at, self.last_active = time.time(), time.monotonic()
        self.closed = ""                                    # the reason, once closed
        self.closing = ""                                   # the reason a stop gave, before the process ends
        self.stderr: deque = deque(maxlen=40)
        self._changed, self._tasks = asyncio.Condition(), []

    # ----- state -----------------------------------------------------------------------------------------------
    @property
    def alive(self) -> bool:
        return not self.closed and self.process.returncode is None

    @property
    def busy(self) -> bool:
        return any(run.status in ("queued", "running") for run in self.runs.values())

    def unseen(self) -> bool:
        return any(run.status in FINISHED for run in self.runs.values())

    def memory_mb(self) -> float | None:
        try:
            import psutil
            parent = psutil.Process(self.process.pid)
            total = parent.memory_info().rss + sum(child.memory_info().rss for child in parent.children(recursive=True))
            return round(total / 1048576, 1)
        except Exception:
            return None

    def describe(self) -> dict[str, Any]:
        running = next((run for run in self.runs.values() if run.status == "running"), None)
        plan = self.plan.describe() if self.plan is not None else {}
        return {"key": self.key, "session": self.info.get("session", ""), "alive": self.alive, "busy": self.busy,
                "closed": self.closed, "where": "machine", "name": self.info.get("kernel_name") or "python3",
                "implementation": self.info.get("implementation", ""),
                "implementation_version": self.info.get("implementation_version", ""),
                "kernel_package": self.info.get("kernel_package", ""),
                "ipykernel": self.info.get("ipykernel", ""), "language": self.info.get("language", "python"),
                "language_version": self.info.get("language_version", ""), "python": self.info.get("python", ""),
                "folder": str(self.folder), "network": plan.get("network", "off"),
                "ro_folder": str(getattr(self.access, "folder", None) or ""),
                "isolated": bool(plan.get("isolated")), "sandbox": plan.get("sandbox", ""),
                "memory_limit_mb": self.limits.memory_mb, "cell_limit_s": self.limits.cell_s,
                "idle_s": self.limits.idle_s, "started_at": self.started_at,
                "uptime_s": round(time.time() - self.started_at, 1), "memory_mb": self.memory_mb(),
                "running": running.cell_id if running else "", "seq": self.seq,
                "queued": [run.cell_id for run in self.runs.values() if run.status == "queued"]}

    # ----- the event stream ------------------------------------------------------------------------------------
    async def _push(self, event: dict) -> None:
        self.seq += 1
        event["seq"] = self.seq
        self.events.append(event)
        if self.on_event is not None:
            self.on_event(event)
        while len(self.events) > MAX_EVENTS:
            self.events.popleft()
        async with self._changed:
            self._changed.notify_all()

    def watched(self) -> bool:
        """A page long polled the kernel within FOLLOW_GRACE_S: it writes the results in itself."""
        return time.monotonic() - self.followed_at < FOLLOW_GRACE_S

    async def wait(self, after: int, timeout: float) -> dict[str, Any]:
        """The events after `after` (waiting up to `timeout` for one), or {resync, runs} when the page is behind."""
        self.followed_at = time.monotonic()
        try:
            return await self._wait(after, timeout)
        finally:
            self.followed_at = time.monotonic()

    async def _wait(self, after: int, timeout: float) -> dict[str, Any]:
        first = self.events[0]["seq"] if self.events else self.seq + 1
        if after < first - 1 or after > self.seq:
            return {"resync": True, "runs": [run.public() for run in self.runs.values()], "seq": self.seq,
                    "events": [], "kernel": self.describe(), "widgets": widget_state(self)}
        if after >= self.seq and self.alive:
            try:
                async with self._changed:
                    await asyncio.wait_for(self._changed.wait_for(lambda: self.seq > after or not self.alive), timeout)
            except asyncio.TimeoutError:
                pass
        return {"resync": False, "events": [event for event in self.events if event["seq"] > after], "seq": self.seq}

    def unfollowed(self) -> None:
        """Started for an agent (notebook_run), not a page: nobody follows it, its results are written by the engine."""
        self.followed_at = time.monotonic() - FOLLOW_GRACE_S

    async def settled(self, run_ids: list[str], timeout: float) -> bool:
        """Whether every run of `run_ids` finished (or is gone) within `timeout`. An agent waiting here (notebook_run,
        engine/integrations/mcp_notebooks.py) is not a page following the kernel: the engine still writes the results in."""
        def done() -> bool:
            return not self.alive or all(self.runs[key].status in FINISHED for key in run_ids if key in self.runs)
        try:
            async with self._changed:
                await asyncio.wait_for(self._changed.wait_for(done), timeout)
        except asyncio.TimeoutError:
            return done()
        return True

    def acknowledge(self, run_ids: list[str]) -> int:
        """The runs a page has written into the notebook: no longer kept here."""
        gone = 0
        for run_id in run_ids:
            run = self.runs.get(str(run_id))
            if run is not None and run.status in FINISHED:
                del self.runs[run.run_id]
                gone += 1
        return gone

    # ----- running ---------------------------------------------------------------------------------------------
    async def execute(self, cell_id: str, code: str) -> Run:
        if not self.alive:
            raise KernelRefused(409, msg("The kernel is not running: run the cell again to start it"))
        run = Run(uuid.uuid4().hex[:12], str(cell_id)[:80], code_hash(code))
        self.runs[run.run_id] = run
        while len(self.runs) > MAX_RUNS:
            oldest = next((key for key, kept in self.runs.items() if kept.status in FINISHED), None)
            if oldest is None:
                break
            del self.runs[oldest]
        self.last_active = time.monotonic()
        await self._send({"op": "exec", "run": run.run_id, "code": code})
        await self._push({"kind": "queued", "run": run.run_id, "cell": run.cell_id, "code_hash": run.code_hash})
        return run

    async def interrupt(self) -> None:
        if self.alive:
            self.last_active = time.monotonic()
            await self._send({"op": "interrupt"})

    async def _send(self, command: dict) -> None:
        try:
            self.process.stdin.write((json.dumps(command) + "\n").encode())
            await self.process.stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise KernelRefused(409, msg("The kernel is not running: run the cell again to start it")) from exc

    async def complete(self, code: str, pos: int, timeout: float = COMPLETE_TIMEOUT_S) -> dict[str, Any]:
        """The kernel's completion at `pos` (code points), {matches, start, end, types}; empty, without asking, while a
        cell runs (the kernel answers only after it) or when too many are pending, and after `timeout`."""
        empty = {"matches": [], "start": pos, "end": pos, "types": [], "running": self.alive, "busy": self.busy}
        if not self.alive or self.busy or len(self._completions) >= MAX_PENDING_COMPLETIONS:
            return empty
        request = uuid.uuid4().hex[:12]
        future = asyncio.get_running_loop().create_future()
        self._completions[request] = future
        try:
            await self._send({"op": "complete", "id": request, "code": code, "pos": max(0, int(pos))})
            reply = await asyncio.wait_for(future, timeout)
        except (asyncio.TimeoutError, KernelRefused):
            return {**empty, "timed_out": True}
        finally:
            self._completions.pop(request, None)
        return {"matches": reply.get("matches") or [], "start": int(reply.get("start") or 0),
                "end": int(reply.get("end") or 0), "types": reply.get("types") or [], "running": True, "busy": False}

    async def _apply(self, event: dict) -> None:
        kind, run = event.pop("ev", ""), self.runs.get(str(event.get("run", "")))
        if kind == "completion":
            future = self._completions.get(str(event.get("id", "")))
            if future is not None and not future.done():
                future.set_result(event)
            return
        if kind == "dead":
            await self._died(self.closing or msg("The kernel process ended"))
            return
        if kind in COMM_EVENTS:                             # widgets: notebook_comms.py
            return await self._push(comm_event(self, kind, event))
        if run is None:
            return
        out = {"kind": kind, "run": run.run_id, "cell": run.cell_id}
        if kind == "busy":
            run.status, run.started = "running", time.monotonic()
        elif kind == "stream":
            name, text = str(event.get("name", "stdout")), str(event.get("text", ""))
            run.clear_if_waiting()
            last = run.outputs[-1] if run.outputs else None
            if last and last.get("output_type") == "stream" and last.get("name") == name:
                last["text"] += text
            else:
                run.outputs.append({"output_type": "stream", "name": name, "text": text})
            out.update(name=name, text=text)
        elif kind == "cut":
            run.cut = {"shown": int(event.get("shown") or 0), "file": str(event.get("file") or "")}
            out.update(run.cut)
        elif kind in ("output", "update"):
            output = event.get("output") or {}
            if self.on_output is not None and output.get("output_type") != "error":
                output = await self.on_output(output)
            display = str(event.get("display_id") or "")
            if kind == "update":
                for index in run.displays.get(display, []):
                    run.outputs[index] = output
            else:
                run.clear_if_waiting()
                if display:
                    run.displays.setdefault(display, []).append(len(run.outputs))
                run.outputs.append(output)
            out.update(output=output, display_id=display)
        elif kind == "clear":
            if event.get("wait"):
                run.clear_next = True
            else:
                run.outputs, run.displays = [], {}
            out.update(wait=bool(event.get("wait")))
        elif kind == "done":
            run.status = str(event.get("status") or "error")
            run.count, run.seconds, run.interrupted = event.get("count"), float(event.get("seconds") or 0), bool(
                event.get("interrupted"))
            run.total, run.files = int(event.get("total") or 0), event.get("files")
            run.finished_at, run.unwatched = time.time(), not self.watched()
            self.last_active = time.monotonic()
            if run.unwatched:
                self._write_later()
            out.update(status=run.status, count=run.count, seconds=run.seconds, total=run.total, limited=run.limited)
        else:
            return
        await self._push(out)

    # ----- results nobody follows: written into the notebook by the engine ---------------------------------------
    def _write_later(self) -> None:
        if self.on_unseen is not None and (self._writing is None or self._writing.done()):
            self._writing = asyncio.ensure_future(self._write_after(WRITE_DELAY_S))

    async def _write_after(self, delay: float) -> None:
        await asyncio.sleep(delay)
        await self.write_unseen()

    async def write_unseen(self, every: bool = False) -> int:
        """Writes the finished runs that ended with no page following (every: all finished runs still kept, the
        kernel closing) into the notebook, unless a page follows now; the runs handled are acknowledged."""
        if self.on_unseen is None or self.watched():
            return 0
        runs = [run for run in self.runs.values() if run.status in FINISHED and (every or run.unwatched)]
        if not runs:
            return 0
        try:
            handled = await self.on_unseen(self, runs)
        except Exception:                           # the store busy or gone: kept, tried again by the idle job
            logger.exception("CodiCEBook kernel %s: its results could not be written into the notebook", self.key)
            return 0
        return self.acknowledge(handled)

    async def _died(self, reason: str) -> None:
        if self.closed:
            return
        self.closed = reason
        for run in self.runs.values():
            if run.status in ("queued", "running"):
                run.status, run.finished_at = "dead", time.time()
        await self._push({"kind": "closed", "reason": reason, "session": self.info.get("session", "")})

    # ----- the helper's streams and the cell time limit ----------------------------------------------------------
    async def read_events(self) -> None:
        try:
            while True:
                line = await self.process.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", "replace")
                if not text.startswith(MARKER):
                    continue
                try:
                    await self._apply(json.loads(text[len(MARKER):]))
                except ValueError:
                    logger.warning("CodiCEBook kernel %s: an unreadable event", self.key)
        except (ValueError, asyncio.LimitOverrunError) as exc:
            logger.warning("CodiCEBook kernel %s: its events could not be read (%s)", self.key, exc)
        code = self.process.returncode if self.process.returncode is not None else await self.process.wait()
        ended = msg("The kernel stopped (memory limit {mb} MB, or ended)", mb=self.limits.memory_mb) \
            if code in (-9, 137) else msg("The kernel process ended")
        reason = self.closing or ended                      # a stop's own reason first, whoever sees the end first
        await self._died(reason)

    async def read_errors(self) -> None:
        if self.process.stderr is None:
            return
        while line := await self.process.stderr.readline():
            self.stderr.append(line.decode("utf-8", "replace").rstrip())

    async def watch_time(self) -> None:
        while self.alive and self.limits.cell_s:
            await asyncio.sleep(min(5.0, self.limits.cell_s / 4))
            now = time.monotonic()
            for run in list(self.runs.values()):
                if run.status != "running" or not run.started:
                    continue
                over = now - run.started - self.limits.cell_s
                if over > INTERRUPT_GRACE_S and run.limited:
                    await host().close(self.key, msg("A cell ran past its time limit and did not stop: the kernel "
                                                     "was closed"))
                    return
                if over > 0 and not run.limited:
                    run.limited = True
                    await self.interrupt()

    async def stop(self, reason: str) -> None:
        self.closing = self.closing or reason
        await self.write_unseen(every=True)                 # nothing a closed page has not seen is lost
        if self.process.returncode is None:
            try:
                await self._send({"op": "shutdown"})
                await asyncio.wait_for(self.process.wait(), timeout=6)
            except (KernelRefused, asyncio.TimeoutError):
                pass
        if self.process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                kill_tree(self.process.pid)
            await self.process.wait()
        await self._died(reason)
        for task in [*self._tasks, *([self._writing] if self._writing else [])]:
            if task is not asyncio.current_task():
                task.cancel()
        if getattr(self.plan, "container_engine", ""):
            await asyncio.to_thread(self.plan.release_container)


def sandbox_plan(services: SettingsView, folder: Path, limits: KernelLimits, user_id: str | None, code: str = "",
                 access: Any = None) -> Any:              # notebook_sandbox.py's plan, with what the owner opened
    from engine.tools.code.notebook_sandbox import sandbox_plan as plan
    return plan(services, folder, limits, user_id, code, access)


class KernelHost:
    """The kernels of the notebooks, by key (the artifact's id)."""

    def __init__(self):
        self.kernels: dict[str, NotebookKernel] = {}
        self._lock = asyncio.Lock()

    def get(self, key: str) -> NotebookKernel | None:
        return self.kernels.get(key)

    def holders(self, key: str) -> list[NotebookKernel]:
        return [kernel for other, kernel in self.kernels.items() if other != key and kernel.alive]

    async def open(self, key: str, *, owner: str | None, title: str, python: Path, folder: Path, limits: KernelLimits,
                   plan_factory: Callable[[], Any], on_output: OutputHook | None = None, access: Any = None,
                   on_unseen: UnseenHook | None = None, spec: dict | None = None) -> NotebookKernel:
        """`spec`: a Julia or R kernel (notebook_languages.LanguageKernel.spec()); None: ipykernel."""
        async with self._lock:
            found = self.kernels.get(key)
            if found is not None and found.alive:
                return found
            held = self.holders(key)
            if len(held) >= limits.budget:
                other = held[0]
                raise KernelRefused(409, msg("Another CodiCEBook holds the kernel this machine allows ({title}): "
                                             "close it there, or here, to run this one", title=other.title or other.key),
                                    {"key": other.key, "title": other.title, "busy": other.busy})
            folder.mkdir(parents=True, exist_ok=True)
            plan = plan_factory()
            if getattr(plan, "refusal", ""):
                raise KernelRefused(503, plan.refusal)
            env = {**plan.environment(), "PYTHONUNBUFFERED": "1"}
            try:
                process = await spawn.start(*plan.prefix, str(python), str(HELPER), str(folder), str(STREAM_CHARS),
                                            *([json.dumps(spec)] if spec else []), stdin=asyncio.subprocess.PIPE,
                                            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, cwd=folder, start_new_session=True,
                                            limit=LINE_LIMIT_BYTES, env=env)
            except OSError as exc:
                raise KernelRefused(503, msg("The kernel could not start: {error}", error=str(exc)[:200])) from exc
            kernel = NotebookKernel(key, owner, title, process, plan, folder, limits, on_output, access, on_unseen)
            kernel._tasks.append(asyncio.ensure_future(kernel.read_errors()))
            try:
                kernel.info = await asyncio.wait_for(_ready(process), START_TIMEOUT_S)
            except (asyncio.TimeoutError, ValueError, OSError) as exc:
                await kernel.stop("not started")
                tail = " ".join(list(kernel.stderr)[-3:])[-300:]
                missing = not spec and "No module named" in tail
                raise KernelRefused(503, msg("The kernel could not start: install ipykernel in the agent's "
                                             "environment") if missing else
                                    msg("The kernel could not start: {error}", error=tail or type(exc).__name__)) from exc
            kernel._tasks += [asyncio.ensure_future(kernel.read_events()), asyncio.ensure_future(kernel.watch_time())]
            self.kernels[key] = kernel
            return kernel

    async def close(self, key: str, reason: str) -> bool:
        kernel = self.kernels.pop(key, None)
        if kernel is None:
            return False
        await kernel.stop(reason)
        return True

    async def close_idle(self, now: float | None = None) -> int:
        """Closes the kernels that ran nothing for their idle time (UNSEEN_KEEP_S while they hold unseen results)."""
        now = time.monotonic() if now is None else now
        closed = 0
        for key, kernel in list(self.kernels.items()):
            if not kernel.alive:
                self.kernels.pop(key, None)
                continue
            await kernel.write_unseen()                     # a write that failed earlier, tried again
            limit = max(kernel.limits.idle_s, UNSEEN_KEEP_S) if kernel.unseen() else kernel.limits.idle_s
            if not kernel.busy and now - kernel.last_active > limit:
                await self.close(key, msg("Closed after {minutes} minutes without running anything",
                                          minutes=round(limit / 60)))
                closed += 1
        return closed

    async def shutdown_all(self) -> None:
        for key in list(self.kernels):
            await self.close(key, msg("CarlEgid stopped"))


async def _ready(process: Any) -> dict[str, Any]:
    while True:
        line = await process.stdout.readline()
        if not line:
            raise ValueError("the kernel ended before it was ready")
        text = line.decode("utf-8", "replace")
        if text.startswith(MARKER):
            event = json.loads(text[len(MARKER):])
            if event.get("ev") == "ready":
                return event


_HOST: KernelHost | None = None


def host() -> KernelHost:
    global _HOST
    if _HOST is None:
        _HOST = KernelHost()
    return _HOST


async def close_idle() -> int:
    """The scheduler's job: nothing to do (and nothing imported but this module) while no notebook has a kernel."""
    return await _HOST.close_idle() if _HOST is not None else 0


async def shutdown_all() -> None:
    if _HOST is not None:
        await _HOST.shutdown_all()
