"""
colibrì, vLLM and Strata started and stopped by CarlEgid (the engine selector, engines.selector): ONLY the processes
CarlEgid started itself.

  data/engines/owned.json    {engine: {pid, pgid, create_time, url, port, model_path, model_id, argv, cwd, started_at,
                              log}}: what CarlEgid started. A process counts as CarlEgid's only while its pid is alive
                              AND its start time is the recorded one (a pid reused by another program is never
                              touched); an entry whose process is gone is dropped
  data/engines/<engine>.log  its output (appended)

Start (ensure): a server that already answers GET /health and serves the wanted model is used as it is, whoever
started it. Otherwise, when remote_models.<engine>.start_command and .model_path are set: one GPU engine at a time on
the card, so first the other engine CarlEgid started is stopped, CarlEgid's own llama-server is stopped when idle
(never in the middle of a request or a turn that holds it: then nothing starts) and Ollama is asked to unload
CarlEgid's own models (keep_alive 0, through the existing client; a model another program loaded on the GPU is never
unloaded: then nothing starts, ollama_owners.py) and their unload is confirmed by Ollama's own report and the
measured VRAM (gpu_release.py: still held after the wait, nothing starts); then the command runs, without a shell, in
a new process group, on the loopback address and the port of remote_models.<engine>.url, and GET /health is polled
until engines.start_timeout_s: ready once it answers AND lists the model it was started for (another model listed:
stopped, reported) AND readiness.py proves it (the weights it reports, tool calls, one real answer; else stopped,
reported). A process that exits, or does not answer in time, is stopped and the reason returned: the caller
falls back to Ollama (routing.py). One exception: a vLLM that exits because its KV cache cannot hold one request of
--max-model-len is started once more at the length its own output estimates (vllm_fit.py), after its processes left.
A server that runs ANOTHER model and was not started by CarlEgid is left alone (the reason says so). A server CarlEgid started that is alive but no longer answers (for engines.stop_timeout_s) is stopped
before a new start, never left running unrecorded beside it; one that will not stop blocks the start.

Stop: SIGINT to the process group (the servers shut down cleanly on Ctrl+C), then SIGTERM after
engines.stop_timeout_s; a process still alive after both is reported, never killed harder. Never a process CarlEgid
did not start. The engine's shutdown stops every server CarlEgid started (engine/app/main.py).

Release (giving the GPU back: another engine starting, a calibration measure ending): a Strata CarlEgid started is
asked to unload its model (POST /unload?wait=engines.stop_timeout_s: the server keeps running and its VRAM is free;
`released` remembers it), and stopped only when it cannot (an error, an engine that cannot unload); "busy" (a request
running) is asked again until engines.stop_timeout_s and then reported, never a signal: nothing starts beside it.
colibrì and vLLM cannot unload, they are stopped. A released Strata is a cold engine: when a turn or a
measure wants it again, the GPU is made free first as for a start (the other engine CarlEgid started released, its
idle llama-server stopped, its own Ollama models unloaded), then its next request loads the model. A Strata that
reports its model unloaded (GET /health "loaded": false) is cold in the same way, whoever unloaded it. With
engines.native_suspend (RT-8, `suspender`): every release is the cheapest native action by measured costs (a Strata
unloads or is stopped; colibri and vLLM are only stopped, their command lines and environments never changed) and a
Strata's reload is timed (native_suspend.py); off, everything above as it is.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shlex
import signal
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from engine.core.atomic_write import atomic_write
from engine.llm.engines import COLIBRI, LABELS, SERVERS, STRATA, UNLOADABLE, VLLM
from engine.llm.engines.http_probe import HttpProbe              # GET /health, /v1/models, Strata's /unload (re-exported)
from engine.llm.engines.process_host import ProcessHost          # spawn, alive, signal (re-exported)
from engine.llm.engines.start_command import command_line, log_tail   # start command, log's last line (re-exported)
from engine.llm.engines.vllm_fit import refit                     # vLLM's KV cache too big: once more

logger = logging.getLogger(__name__)


FOLDER, STATE_FILE = "engines", "owned.json"
POLL_S = 1.0
GROUP_EXIT_S = 15.0                                   # a refused start: its processes leave (VRAM back) within it
BUSY = "busy"                          # Strata's POST /unload while a request runs


@dataclass
class Owned:
    engine: str
    pid: int
    pgid: int
    create_time: float
    url: str
    port: int
    model_path: str
    model_id: str
    argv: list[str] = field(default_factory=list)
    cwd: str = ""
    started_at: float = 0.0
    log: str = ""


@dataclass
class Outcome:
    ok: bool
    engine: str
    reason: str = ""
    started: bool = False              # CarlEgid started it now
    model_id: str = ""
    cold: bool = False                 # its model loads at the next request (started now, or a released Strata)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class EngineLifecycle:
    def __init__(self, data_dir: Path | str, settings: Callable[[], Any], *, ollama: Any = None,
                 llamacpp: Callable[[], Any] | None = None, host: ProcessHost | None = None,
                 probe: HttpProbe | None = None, sleep: Callable = asyncio.sleep, clock: Callable = time.monotonic,
                 gpu: Callable | None = None, identity: Any = None):
        self.folder = Path(data_dir) / FOLDER
        self._settings, self._ollama, self._llamacpp = settings, ollama, llamacpp or (lambda: None)
        self.host, self.probe = host or ProcessHost(), probe or HttpProbe()
        # RT-2 (engines.runtime_coordinator): the coordinator, attached by coordinator.py (None = everything as before),
        # and what reads a process's program and the port listeners (process_identity.py: the OS's for the real host;
        # a host given without one, the tests' fakes, decides nothing)
        self.coordinator: Any = None
        self._identity, self._os_reader = identity, identity is None and host is None
        self._sleep, self._clock, self._gpu = sleep, clock, gpu         # gpu: the free VRAM (None = nvidia-smi)
        self._lock = asyncio.Lock()
        self._state, self._read = str(self.folder / STATE_FILE), (None, {})    # owned.json and its last reading
        self.released: set[str] = set()        # the Strata servers of CarlEgid's own that gave their VRAM back
        self.suspender: Any = None             # RT-8 (engines.native_suspend): native_suspend.NativeSuspend (None = off)

    @property
    def identity(self) -> Any:
        """process_identity's reader (made at its first use with the coordinator on; None = decides nothing)."""
        if self._identity is None and self._os_reader:
            from engine.llm.engines.process_identity import IdentityReader
            self._identity = IdentityReader()
        return self._identity

    @identity.setter
    def identity(self, reader: Any) -> None:
        self._identity, self._os_reader = reader, False

    # ------------------------------------------------------------------ the owned processes
    def _load(self) -> dict[str, dict]:
        """owned.json, read again only when it changed (a stat on a turn's common path, routing._give_back)."""
        try:
            stamp = os.stat(self._state)
            key = (stamp.st_mtime_ns, stamp.st_size, stamp.st_ino)
            if self._read[0] != key:
                data = json.loads(Path(self._state).read_text(encoding="utf-8"))
                self._read = (key, {name: entry for name, entry in data.items() if isinstance(entry, dict)}
                              if isinstance(data, dict) else {})
        except (OSError, ValueError):
            return {}
        return dict(self._read[1])

    def _save(self, entries: dict[str, dict]) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        self._read = (None, {})
        atomic_write(self.folder / STATE_FILE, json.dumps(entries, indent=1, sort_keys=True))

    def _forget(self, engine: str) -> None:
        entries = self._load()
        if entries.pop(engine, None) is not None:
            self._save(entries)

    def owned(self, engine: str) -> Owned | None:
        """The process of `engine` CarlEgid started, while it runs (same pid AND start time); None otherwise."""
        entry = self._load().get(engine)
        if not entry:
            return None
        try:
            owned = Owned(**{key: entry[key] for key in Owned.__dataclass_fields__ if key in entry})
        except TypeError:
            self._forget(engine)
            return None
        started = self.host.create_time(owned.pid)
        if started is None or abs(started - float(owned.create_time)) > 0.05 or not self.host.alive(owned.pid):
            self._forget(engine)                       # gone, or its pid now belongs to another program
            return None
        return owned

    @property
    def busy(self) -> bool:
        """A start, stop or release runs now (a start may take minutes)."""
        return self._lock.locked()

    def holding(self) -> list[str]:
        """The servers CarlEgid started that hold the GPU now (running, not released): owned.json read once, nothing
        more while it lists none (the turn's common path, routing._give_back)."""
        entries = self._load()
        return [engine for engine in SERVERS if engine in entries and engine not in self.released
                and self.owned(engine) is not None]

    def peek(self, engine: str) -> dict[str, Any] | None:
        """owned() read only (`carlegid monitor`, polled): the process of `engine` CarlEgid started while it runs; an
        entry whose process is gone is left for owned() to drop."""
        entry = self._load().get(engine)
        try:
            pid, created = int(entry["pid"]), float(entry["create_time"])        # no entry (None): TypeError
        except (TypeError, KeyError, ValueError):
            return None
        started = self.host.create_time(pid)
        if started is None or abs(started - created) > 0.05 or not self.host.alive(pid):
            return None
        return {"pid": pid, "model_id": str(entry.get("model_id") or ""), "url": str(entry.get("url") or ""),
                "started_at": entry.get("started_at")}

    # ------------------------------------------------------------------ settings
    def config(self, engine: str) -> Any:
        from engine.core.settings.models import local_server_settings

        return local_server_settings(engine, getattr(getattr(self._settings(), "remote_models", None), engine, None))

    def url(self, engine: str) -> str:
        from engine.llm.backends.openai_compatible.local_server import SERVERS as LOCAL, url_of

        return url_of(LOCAL[engine], self.config(engine))

    def _engines_settings(self) -> Any:
        return getattr(self._settings(), "engines", None)

    def plan(self, engine: str, model_id: str = "") -> tuple[list[str], str | None, dict[str, Any]] | str:
        """(argv, cwd, values) of the start of `engine`, or why it cannot be started by CarlEgid."""
        from engine.llm.backends.openai_compatible.local_server import loopback_problem
        from engine.llm.engines.identity import colibri_imports, served_id

        if engine not in SERVERS:
            return f"{engine} is not started by CarlEgid"
        if not getattr(self._engines_settings(), "selector", False):
            return "the engine selector is off (engines.selector)"
        config, url = self.config(engine), self.url(engine)
        if not config.enabled:
            return f"{LABELS[engine]} is off (remote_models.{engine}.enabled)"
        if not str(config.model_path or "").strip() or not str(config.start_command or "").strip():
            return f"no model to start {LABELS[engine]} with (remote_models.{engine}.model_path)"
        problem = loopback_problem(url)
        if problem:
            return problem
        parts = urlsplit(url)
        values = {"model_path": os.path.expanduser(str(config.model_path)), "host": parts.hostname or "127.0.0.1",
                  "port": parts.port or (443 if parts.scheme == "https" else 80),
                  "model_id": model_id or served_id(str(config.model_path), str(config.model_id or ""))}
        if not os.path.exists(values["model_path"]):
            return f"{LABELS[engine]}: {values['model_path']} does not exist"
        if engine == COLIBRI:                              # a folder of imports: the one named model_id
            imports = colibri_imports(str(config.model_path), str(config.model_id or ""))
            chosen = next((item for item in imports if not model_id or item.model_id == model_id), None)
            if chosen is None:
                return f"no colibrì import named {model_id} in remote_models.colibri.model_path"
            values["model_path"], values["model_id"] = chosen.folder, chosen.model_id
        if engine == STRATA:                               # a folder of run configs: the one serving model_id
            from engine.llm.engines.identity import strata_configs

            configs = strata_configs(str(config.model_path), str(config.model_id or ""))
            found = next((item for item in configs if not model_id or item.model_id == model_id), None)
            if found is None:
                return f"no Strata run config serving {model_id or 'a model'} in remote_models.strata.model_path"
            values["model_path"], values["model_id"] = found.path, found.model_id
        try:
            argv, cwd = command_line(str(config.start_command), values)
        except ValueError as exc:
            return f"remote_models.{engine}.start_command: {exc}"
        if cwd is not None and not os.path.isdir(cwd):
            return f"{LABELS[engine]}: the folder {cwd} of the start command does not exist"
        missing = self.missing_program(argv, cwd)
        if missing:
            return f"{LABELS[engine]} is not installed ({missing} not found)"
        return argv, cwd, values

    def missing_program(self, argv: list[str], cwd: str | None) -> str:
        """The program of a start command that is not there ("" = found): the executable, and the script it runs
        when that is a relative path ("python3 ./coli")."""
        if not argv or not self.host.program_found(argv[0], cwd):
            return argv[0] if argv else "the program"
        script = argv[1] if len(argv) > 1 else ""
        if script.startswith(("./", "../")) and not (Path(cwd or ".") / script).is_file():
            return script
        return ""

    # ------------------------------------------------------------------ start
    async def ensure(self, engine: str, model_id: str = "") -> Outcome:
        """`engine` answering and serving `model_id` ("" = any model): used as it is, else started (see the module
        docstring). Never raises."""
        async with self._lock:
            try:
                return await self._ensure(engine, model_id)
            except Exception as exc:                   # a start must never break the turn: the caller falls back
                logger.warning("Engine %s not started: %s", engine, exc, exc_info=True)
                return Outcome(False, engine, f"{type(exc).__name__}: {exc}")

    async def _ensure(self, engine: str, model_id: str) -> Outcome:
        url = self.url(engine)
        healthy = await self.probe.healthy(url)
        silent = None if healthy else self.owned(engine)
        if silent is not None:                 # busy answers again soon; stuck does not: stopped, never orphaned
            healthy = await self._answers_within(url)
            if not healthy:
                logger.warning("%s (pid %s) is alive but does not answer at %s: stopped before a new start",
                               LABELS[engine], silent.pid, url)
                stopped = await self._stop(silent)
                if not stopped.ok:
                    return stopped
        if healthy:
            key_env = str(getattr(self.config(engine), "api_key_env", "") or "").strip()
            served = await self.probe.served(url, os.environ.get(key_env, "").strip() if key_env else "")
            if not model_id or not served or model_id in served:     # an unreadable list: trusted as it is
                return await self._ready(engine, url, model_id)
            owned = self.owned(engine)
            if owned is None:
                return Outcome(False, engine, f"{LABELS[engine]} at {url} serves {', '.join(served) or 'another model'}"
                                              f", not {model_id}, and was not started by CarlEgid: left alone")
            if self.coordinator is not None:           # drained and unloaded first, never cut (coordinator.retire)
                problem = await self.coordinator.retire(owned)
                if problem:
                    return Outcome(False, engine, problem)
            else:
                stopped = await self._stop(owned)
                if not stopped.ok:
                    return stopped
        plan = self.plan(engine, model_id)
        if isinstance(plan, str):
            return Outcome(False, engine, plan)
        problem = await self._free_gpu(engine, plan)
        if problem:
            return Outcome(False, engine, problem)
        return await self._start(engine, *plan)

    async def _answers_within(self, url: str) -> bool:
        """GET /health answered again within engines.stop_timeout_s (a server busy with a long request does)."""
        deadline = self._clock() + float(getattr(self._engines_settings(), "stop_timeout_s", 20) or 20)
        while self._clock() < deadline:
            await self._sleep(POLL_S)
            if await self.probe.healthy(url):
                return True
        return False

    async def _free_gpu(self, engine: str, plan: Any = None) -> str:
        """One GPU engine at a time: the other server CarlEgid started (released: a Strata unloads, the others stop),
        its idle llama-server, CarlEgid's own models of Ollama (their unload confirmed: gpu_release.py). Another
        program's model on the GPU: nothing is stopped, nothing starts (the reason says why). With the runtime
        coordinator: its make_room (drained first, confirmed against the next model's need: coordinator.py)."""
        if self.coordinator is not None:
            from engine.llm.engines.coordinator import Need, need_of

            need = need_of(engine, plan[0], plan[2]) if isinstance(plan, tuple) else Need()
            outcome = await self.coordinator.make_room(engine, need)
            return "" if outcome.ok else f"{outcome.reason}: {LABELS[engine]} not started"
        from engine.llm.engines.ollama_owners import Held, classify

        found, entries = Held(), None
        if getattr(self._ollama, "loaded_models", None) is not None:
            try:
                entries = await self._ollama.loaded_models(max_age=0)
                found = classify(self._ollama, entries)
            except Exception as exc:                       # Ollama down: nothing of it on the GPU
                entries = None
                logger.debug("Ollama's models not read: %s", exc)
        if found.foreign:
            return f"{found.reason()}: {LABELS[engine]} not started"
        for other in SERVERS:
            owned = self.owned(other) if other != engine else None     # a released Strata: "not loaded", at once
            if owned is not None:
                released = await self._release(owned)
                if not released.ok:
                    return released.reason
        backend = self._llamacpp()
        if backend is not None and getattr(backend, "_server", None) is not None:
            await backend.yield_to_chat("\x00engine-selector", 0.0)    # an idle server of any model stops
            if getattr(backend, "_server", None) is not None:
                return "CarlEgid's llama-server is answering a request: nothing started"
        if entries is not None and (found.own or any(int(m.get("size_vram") or 0) for m in entries)):
            from engine.llm.engines import gpu_release      # keep_alive 0 for CarlEgid's own, confirmed

            problem = await gpu_release.release(self._ollama, found.own, entries, gpu=self._gpu or gpu_release.measured,
                                                sleep=self._sleep, clock=self._clock)
            if problem:
                return f"{problem}: {LABELS[engine]} not started"
        return ""

    async def _start(self, engine: str, argv: list[str], cwd: str | None, values: dict[str, Any]) -> Outcome:
        log = self.folder / f"{engine}.log"
        offset = log.stat().st_size if log.exists() else 0
        from engine.llm.engines import load_watching    # RT-5: the load measured (engines.load_profile; off: NULL)

        watch = await load_watching.begin(self, engine, values, log, offset)
        outcome = await self._spawned(engine, argv, cwd, values, log, offset, watch)
        await load_watching.end(self, watch, outcome)
        return outcome

    async def _spawned(self, engine: str, argv: list[str], cwd: str | None, values: dict[str, Any], log: Path,
                       offset: int, watch: Any, refitted: bool = False) -> Outcome:
        running = self.owned(engine)
        if running is not None:                        # never a second server beside an unrecorded first one
            return Outcome(False, engine, f"{LABELS[engine]} (pid {running.pid}) still runs: not started again")
        if self.coordinator is not None:               # the port is free of any other program (process_identity.py)
            problem = self._port_problem(int(values["port"]))
            if problem:
                return self._failed(engine, f"{problem}: {LABELS[engine]} not started")
            self.coordinator.states.observe(engine, "starting", "started by CarlEgid", model=str(values["model_id"]))
        logger.info("Starting %s: %s", LABELS[engine], " ".join(shlex.quote(part) for part in argv))
        pid = self.host.spawn(argv, cwd, log)
        watch.started(pid)
        owned = Owned(engine=engine, pid=pid, pgid=pid, create_time=self.host.create_time(pid) or 0.0,
                      url=self.url(engine), port=int(values["port"]), model_path=str(values["model_path"]),
                      model_id=str(values["model_id"]), argv=argv, cwd=cwd or "", started_at=time.time(),
                      log=str(log))
        entries = self._load()
        entries[engine] = asdict(owned)
        self._save(entries)
        timeout = float(getattr(self._engines_settings(), "start_timeout_s", 600) or 600)
        deadline = self._clock() + timeout
        while self._clock() < deadline:
            watch.sample()
            if not self.host.alive(pid):
                self._forget(engine)
                again = None if refitted or engine != VLLM else refit(argv, log, offset)
                if again is not None:                  # its KV cache did not fit: once more at the length that does
                    logger.warning("vLLM's KV cache did not fit at the asked length: started again with "
                                   "--max-model-len %s", again[1])
                    await self._group_gone(pid)
                    return await self._spawned(engine, again[0], cwd, values, log, self._log_size(log, offset), watch,
                                               refitted=True)
                return self._failed(engine, f"{LABELS[engine]} exited at start: {self._tail(log, offset)}")
            if await self.probe.healthy(owned.url):
                watch.healthy()
                served = await self.probe.served(owned.url, self._key(engine))   # [] = unreadable: trusted
                if owned.model_id and served and owned.model_id not in served:
                    await self._stop(owned)
                    return self._failed(engine, f"{LABELS[engine]} answers at {owned.url} but serves "
                                                f"{', '.join(served)}, not {owned.model_id} (stopped)")
                logger.info("%s answers at %s (pid %s)", LABELS[engine], owned.url, pid)
                from engine.llm.engines import readiness     # RT-3: its weights, tools and one real answer

                problem = await readiness.after_start(self, owned, deadline - self._clock())
                if problem:
                    await self._stop(owned)
                    return self._failed(engine, f"{problem} (stopped)")
                if self.coordinator is not None:
                    self._identified(owned)
                self.released.discard(engine)
                return Outcome(True, engine, started=True, model_id=owned.model_id, cold=True)
            await self._sleep(POLL_S)
        await self._stop(owned)
        return self._failed(engine, f"{LABELS[engine]} did not answer GET /health within {timeout:.0f} s "
                                    f"(stopped): {self._tail(log, offset)}")

    # ------------------------------------------------------------------ RT-2: identity, states
    def _failed(self, engine: str, reason: str) -> Outcome:
        if self.coordinator is not None:
            self.coordinator.states.observe(engine, "failed", reason)
        return Outcome(False, engine, reason)

    def _port_problem(self, port: int) -> str:
        from engine.llm.engines.process_identity import port_problem

        ours = {int(entry.get("pid") or 0) for name, entry in self._load().items() if self.owned(name) is not None}
        return port_problem(self.identity, port, ours)

    def _identified(self, owned: Owned) -> None:
        """Ready (readiness.py passed): what the process really is, recorded beside its port (process_identity.py)."""
        from engine.llm.engines.process_identity import record

        entries, found = self._load(), record(self.identity, owned.pid)
        if found and owned.engine in entries:
            entries[owned.engine].update(found)
            self._save(entries)
        self.coordinator.states.observe(owned.engine, "ready", "ready (readiness.py)", model=owned.model_id)

    _tail = staticmethod(log_tail)

    @staticmethod
    def _log_size(log: Path, fallback: int) -> int:
        try:
            return log.stat().st_size
        except OSError:
            return fallback

    async def _group_gone(self, pgid: int, limit_s: float = GROUP_EXIT_S) -> None:
        """Until no process of the group `pgid` is left (its VRAM given back), `limit_s` at most."""
        end = self._clock() + limit_s
        while self.host.group_alive(pgid) and self._clock() < end:
            await self._sleep(POLL_S / 2)

    async def _ready(self, engine: str, url: str, model_id: str) -> Outcome:
        """A server that answers and serves the model: as it is, unless it is a Strata whose model is unloaded
        (released by CarlEgid, or "loaded": false): then the GPU is made free first, as for a start, and its next
        request loads the model (cold)."""
        if self.suspender is not None:                 # RT-8: a Strata's reload timed (native_suspend.py)
            return await self.suspender.ready(self, engine, url, model_id)
        if engine not in UNLOADABLE:
            return Outcome(True, engine, model_id=model_id)
        cold = engine in self.released or await self.probe.loaded(url, self._key(engine)) is False
        if cold:
            problem = await self._free_gpu(engine, self.plan(engine, model_id) if self.coordinator else None)
            if problem:
                return Outcome(False, engine, problem)
            self.released.discard(engine)
        return Outcome(True, engine, model_id=model_id, cold=cold)

    def _key(self, engine: str) -> str:
        name = str(getattr(self.config(engine), "api_key_env", "") or "").strip()
        return os.environ.get(name, "").strip() if name else ""

    # ------------------------------------------------------------------ release and stop
    async def release(self, engine: str, drain: bool = True) -> Outcome:
        """Gives the GPU back from `engine` when CarlEgid started it: a Strata unloads its model and keeps running
        (busy: asked again until engines.stop_timeout_s, drain=False: once, then reported), anything else (or a Strata
        that cannot unload) is stopped. Never another program's server."""
        async with self._lock:
            owned = self.owned(engine)
            if owned is None:
                return Outcome(False, engine, f"{LABELS.get(engine, engine)} was not started by CarlEgid: left alone")
            return await self._release(owned, drain)

    async def _release(self, owned: Owned, drain: bool = True) -> Outcome:
        if self.suspender is not None:                 # RT-8: the cheapest native action, measured (native_suspend.py)
            return await self.suspender.release(self, owned, drain)
        return await self._release_today(owned, drain)

    async def _release_today(self, owned: Owned, drain: bool = True) -> Outcome:
        if owned.engine in UNLOADABLE:
            from engine.llm.backends.openai_compatible.strata import UNLOADED

            wait = float(getattr(self._engines_settings(), "stop_timeout_s", 20) or 20) if drain else 0.0
            deadline = self._clock() + wait
            answer = await self.probe.unload(owned.url, self._key(owned.engine), wait)
            while answer == BUSY and self._clock() < deadline:     # its request drains, within the bound
                await self._sleep(POLL_S)
                answer = await self.probe.unload(owned.url, self._key(owned.engine), max(0.0, deadline - self._clock()))
            if answer == BUSY:                         # a request runs: never a signal that would cut it
                logger.info("%s (pid %s) is busy: its model stays on the GPU", LABELS[owned.engine], owned.pid)
                return Outcome(False, owned.engine, f"{LABELS[owned.engine]} is answering a request (busy after "
                                                    f"{wait:.0f} s): its model was not unloaded")
            if answer in UNLOADED:
                logger.info("%s (pid %s) unloaded its model: its VRAM is free, the server keeps running",
                            LABELS[owned.engine], owned.pid)
                self.released.add(owned.engine)
                return Outcome(True, owned.engine)
            logger.info("%s (pid %s) did not unload its model (%s): stopped", LABELS[owned.engine], owned.pid, answer)
        return await self._stop(owned)

    async def stop(self, engine: str) -> Outcome:
        """Stops `engine` when CarlEgid started it; never another program's server."""
        async with self._lock:
            owned = self.owned(engine)
            if owned is None:
                return Outcome(False, engine, f"{LABELS.get(engine, engine)} was not started by CarlEgid: left alone")
            return await self._stop(owned)

    async def _stop(self, owned: Owned) -> Outcome:
        wait = float(getattr(self._engines_settings(), "stop_timeout_s", 20) or 20)
        if self.coordinator is not None:               # never a signal to a process that is no longer what started
            from engine.llm.engines.process_identity import verify

            problem = verify(self.identity, self._load().get(owned.engine) or {})
            if problem:
                logger.warning("%s: %s: forgotten, never signalled", LABELS[owned.engine], problem)
                self._forget(owned.engine)
                return self._failed(owned.engine, f"{LABELS[owned.engine]}: {problem}: left alone")
        for number in (signal.SIGINT, signal.SIGTERM):
            started = self.host.create_time(owned.pid)
            if started is None or abs(started - float(owned.create_time)) > 0.05 or not self.host.alive(owned.pid):
                break                                      # gone (or no longer ours): nothing to signal
            logger.info("Stopping %s (pid %s): %s", LABELS[owned.engine], owned.pid, signal.Signals(number).name)
            self.host.signal_group(owned.pgid, number)
            deadline = self._clock() + wait
            while self._clock() < deadline and self.host.alive(owned.pid):
                await self._sleep(0.2)
        if self.host.alive(owned.pid) and self.host.create_time(owned.pid) is not None:
            return Outcome(False, owned.engine, f"{LABELS[owned.engine]} (pid {owned.pid}) still runs after SIGINT "
                                                f"and SIGTERM")
        self._forget(owned.engine)
        self.released.discard(owned.engine)
        if self.coordinator is not None:
            self.coordinator.states.observe(owned.engine, "stopped", "stopped by CarlEgid")
        return Outcome(True, owned.engine)

    async def shutdown(self) -> None:
        """The engine stops: every server CarlEgid started is stopped."""
        for engine in SERVERS:
            if self.owned(engine) is not None:
                await self.stop(engine)

    def state(self, engine: str) -> dict[str, Any] | None:
        """The owned process of `engine` for the API (None = not started by CarlEgid)."""
        owned = self.owned(engine)
        if owned is None:
            return None
        return {"pid": owned.pid, "model_id": owned.model_id, "model_path": owned.model_path, "url": owned.url,
                "started_at": owned.started_at, "log": owned.log, "released": engine in self.released,
                "ready": self._load().get(engine, {}).get("ready")}       # readiness.py after its start


__all__ = ["EngineLifecycle", "HttpProbe", "Outcome", "Owned", "ProcessHost", "command_line"]
