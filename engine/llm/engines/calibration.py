"""
The engine calibration (block E2 of the engine selector, engines.selector + engines.calibration): for the chat models
in use whose SAME weights more than one engine serves (registry.py), a short benchmark of each engine, only while
the GPU is free; the results in data/engine_calibration.json (calibration_store.py), the proposals the owner decides
(proposals.py), and the table "auto" reads (routing.set_calibration). The one other file measured is a twin the owner
declared (llamacpp.local_models.<name>.same_as, identity.twin_problem: the same base model and quantisation, with a
speculative draft such as its MTP head): it is the model's llama.cpp member, in a group of its own ("<blob key>+<twin
key>"), and its proposal says that it is another file ("twin": its file, quantisation, draft, text only or not).
Strata is measured like the others when its run config reads the same GGUF. A Strata run config the owner declared
another file of the model (remote_models.strata.same_as, e.g. a Strata pack in another quantisation: registry.pack)
is the model's Strata member in a group of its own too ("<key>+<pack key>"), and its proposal carries "pack" with a
plain note (identity.pack_note): its answers differ, so a faster measure is a change of quality as well as speed.

When (tick(), the system job "Engine calibration" of engine/app/main.py every ENGINE_CALIBRATION_TICK_S):
  - the selector and engines.calibration on (off: the job returns before importing this module), or
    engines.calibration and llamacpp.draft_rule on with a local model that declares a draft, for the drafters
    alone (calibration_drafters.wanted: the default n-grams never start a measure);
  - the GPU free for engines.calibration_idle_s in a row: no benchmark (quiet mode), CarlEgid idle (no turn for the
    residency's idle time), no generation, no other background GPU job, no model request, no scheduled task, and
    then, before a run, no other program on the GPU (nvidia-smi: FOREIGN_MB, BUSY_UTILISATION) and no other
    program's model on the GPU through the same Ollama (ollama_owners.py: CarlEgid unloads only its own models);
  - something to measure: a group whose engine has no valid measure of this machine and build by the current method
    (calibration_probe.METHOD), or one older than engines.calibration_max_age_days; after a failed attempt (kept
    apart, with its reason: the last valid measure stays the one used) not before ERROR_RETRY_S.
One group per tick: today's engine first, then the others (calibration_driver.py). With no group to measure, one
llama.cpp model's drafter (calibration_drafters.py: with and without it, per kind of turn; the drafter rule).

Never in the way: the run holds a preemptible GPU lease ("engine calibration", gpu_coordinator.py), so a turn whose
model is not loaded whole and every generation ask it to stop; a watchdog stops it as soon as a turn starts, a
generation or another background job comes, quiet mode begins or another program takes the GPU (its memory, or a
model of its own on Ollama; the GPU's utilisation is the run's own then and is not read). A stopped run cleans up (the
server it started, the llama-server and the Ollama model it loaded) and keeps what it measured.

Nothing changes by itself: a clearly faster engine becomes a proposal (GET /api/engines/proposals); accepting it
writes the owner's preference (preferences.py) and lets "auto" use that engine when it still measures faster and the
switch pays (proposals.AutoTable). When an accepted engine, still the owner's choice, later measures clearly slower
than the engine it replaced (an engine updated, measured again), a proposal back to that engine says so ("replaces":
the accepted proposal); again nothing changes until the owner accepts it.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from engine.core.service_views import ModelJobs
from engine.llm.engines import LABELS, LLAMACPP, OLLAMA, STRATA, VLLM
from engine.llm.engines import identity
from engine.llm.engines.calibration_driver import GpuTaken
from engine.llm.engines.calibration_probe import METHOD
from engine.llm.engines.calibration_store import ACCEPTED, DISMISSED, OPEN, CalibrationStore, Result
from engine.llm.engines.proposals import AutoTable, best_proposal, faster

logger = logging.getLogger(__name__)

LEASE = "engine calibration"
LEASE_WAIT_S = 60.0                      # a preemption waits this long for the run to stop and clean up
WATCH_S = 0.25                           # the watchdog's look
FOREIGN_EVERY_S = 5.0                    # ... and its look at the other GPU programs
FOREIGN_MB = 256                         # another program holding this much GPU memory: the GPU is not free
BUSY_UTILISATION = 30                    # GPU busy above this % (a game, another program's work)
ERROR_RETRY_S = 24 * 3600.0              # an engine that failed is tried again after this long
PLAN_TTL_S = 1800.0                      # the groups to measure are looked for again after this long
MAX_MODELS = 12                          # the models in use looked at (the most recent first)


@dataclass
class Group:
    key: str                             # the weights (size + fingerprint; "<key>+<twin's key>" with a twin)
    model: str                           # the model users pick
    kind: str
    today: str                           # the engine today's code serves it with
    members: dict[str, str]              # engine -> the name these weights have on it
    weights: dict[str, Any] = field(default_factory=dict)
    twin: dict[str, Any] = field(default_factory=dict)   # llama.cpp's member is another file (registry.twin)
    pack: dict[str, Any] = field(default_factory=dict)   # Strata's member is another file (registry.pack)


async def foreign_gpu_use(utilisation: bool = True) -> str:
    """Why another program keeps the GPU busy ("" = it does not, or there is no NVIDIA GPU to ask). `utilisation`
    False during a run: the GPU is busy with the run's own requests then, only the other programs' memory counts."""
    from engine.core.platform.os_support import nvidia_smi
    from engine.llm.residency import contention

    smi = nvidia_smi()
    text = await contention.run_command([smi, "--query-compute-apps=pid,process_name,used_memory",
                                         "--format=csv,noheader,nounits"])
    foreign = [p for p in contention.foreign_programs(contention.parse_compute_apps(text), contention.own_pids())
               if p.used_mb >= FOREIGN_MB]
    if foreign:
        return f"another program uses the GPU ({foreign[0].name}, {foreign[0].used_mb} MB)"
    if not utilisation:
        return ""
    shares = [int(cell) for cell in (await contention.run_command(
        [smi, "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"])).split() if cell.strip().isdigit()]
    if shares and max(shares) >= BUSY_UTILISATION:
        return f"the GPU is {max(shares)}% busy"
    return ""


def weights_key(weights: identity.Weights) -> str:
    """The same key for the same bytes, whatever file holds them ("" = not readable)."""
    found = identity.fingerprint(weights)
    return f"gguf-{weights.size}-{found[:24]}" if found else ""


class Calibrator:
    def __init__(self, services: ModelJobs, selector: Any, *, driver: Any = None,
                 gpu_probe: Callable[[], Any] | None = None, clock: Callable[[], float] = time.time):
        from engine.llm.engines.calibration_driver import EngineDriver

        self._services, self._selector = services, selector
        self.store = CalibrationStore(services.settings.paths.data_dir)
        self.driver = driver if driver is not None else EngineDriver(services, selector)
        self._gpu_probe, self._clock = gpu_probe or foreign_gpu_use, clock
        self._run_probe = gpu_probe or functools.partial(foreign_gpu_use, utilisation=False)
        self._free_since: float | None = None
        self._plan: tuple[float, list[tuple[Group, list[str]]]] | None = None
        from engine.llm.engines.calibration_drafters import DrafterCalibration

        self.drafters = DrafterCalibration(services, clock)
        self._builds: dict[str, str] = {}
        self._machine = ""
        self._work: asyncio.Task | None = None
        self._installed = False
        self.state: dict[str, Any] = {"running": False, "model": "", "engine": "", "last_run_at": None,
                                      "last_outcome": "", "stopped_because": ""}

    # ------------------------------------------------------------------ settings
    @property
    def _settings(self) -> Any:
        return getattr(self._services.settings, "engines", None)

    @property
    def on(self) -> bool:
        return bool(getattr(self._settings, "selector", False)) and bool(getattr(self._settings, "calibration", True))

    # ------------------------------------------------------------------ the table of "auto"
    def install(self) -> bool:
        """routing.set_calibration from the stored proposals (None when none is accepted: "auto" = today)."""
        from engine.llm.engines import routing

        groups = self.store.groups()
        table = AutoTable(groups, {key: self.store.results(key) for key in groups}, self.store.proposals())
        routing.set_calibration(table if table else None)
        self._installed = True
        return bool(table)

    # ------------------------------------------------------------------ the GPU free?
    def _quick_busy(self, lease: Any = None) -> str:
        """Why the GPU is not free now, from what CarlEgid knows without asking anyone ("" = free)."""
        from engine.llm.residency import quiet

        if quiet.active():
            return "a benchmark runs (quiet mode)"
        if lease is not None and lease.requested:
            return lease.reason or "a turn or a generation needs the GPU"
        residency = getattr(self._services, "residency", None)
        if residency is not None and (residency.turn_active if lease is not None else not residency.is_idle()):
            return "a chat turn runs" if lease is not None else "CarlEgid is not idle (a chat turn ran recently)"
        gpu = getattr(getattr(self._services, "ollama", None), "gpu", None)
        if gpu is not None:
            if gpu.generation_busy:
                return "an image, video or music generation"
            others = [holder for holder in gpu.background_holders if holder != LEASE]
            if others:
                return f"a background GPU job ({', '.join(others)})"
            if lease is None and gpu.requests_in_progress:
                return "a model request runs"
        backend = getattr(self._services, "llamacpp", None)
        if lease is None and backend is not None and getattr(backend, "_active", 0):
            return "llama-server answers a request"
        scheduler = getattr(self._services, "scheduler", None)
        if lease is None and any(job.kind != "system" for job in getattr(scheduler, "running", {}).values()):
            return "a scheduled task runs"
        return ""

    async def busy(self) -> str:
        """Why the GPU is not free for a run now ("" = free), the other programs included."""
        return self._quick_busy() or await self._foreign_models() or await self._gpu_probe()

    async def _foreign_models(self, mine: Any = ()) -> str:
        """Why Ollama's models keep the GPU from a run: another program's model on it (ollama_owners.py; `mine`: the
        models the run measures). "" = none, or Ollama does not answer (then nothing of it is on the GPU)."""
        from engine.llm.engines.ollama_owners import held

        try:
            return (await held(getattr(self._services, "ollama", None), mine)).reason()
        except Exception as exc:
            logger.debug("Engine calibration: Ollama's models not read: %s", exc)
            return ""

    # ------------------------------------------------------------------ the job
    async def tick(self) -> str:
        """One look of the system job: what it did (logged at debug, read by the tests)."""
        engines, drafters = self.on, self.drafters.on
        if not engines and not drafters:
            self._free_since = None
            return "off"
        if engines and not self._installed:
            self.install()
        engines = engines and self.store.writable
        if not engines and not drafters:
            return "the calibration file was written by a newer CarlEgid: not calibrated here"
        if self._work is not None:
            return "running"
        reason = self._quick_busy()
        now = self._clock()
        if reason:
            self._free_since = None
            return f"busy: {reason}"
        if self._free_since is None:
            self._free_since = now
        idle_s = float(getattr(self._settings, "calibration_idle_s", 600) or 0)
        if now - self._free_since < idle_s:
            return "waiting for the GPU to stay free"
        pending = await self.pending() if engines else []
        jobs = await self.drafters.pending(await self._machine_key()) if drafters and not pending else []
        if not pending and not jobs:
            return "nothing to measure"
        reason = await self.busy()
        if reason:
            self._free_since = None
            return f"busy: {reason}"
        outcome = await (self.run(*pending[0]) if pending else self.run_drafter(jobs[0]))
        self._free_since = None if self.state["stopped_because"] else self._clock()
        return outcome

    def cancel(self, reason: str) -> bool:
        """Stops a run in progress (it cleans up and keeps what it measured); False when none runs."""
        work = self._work
        if work is None or work.done():
            return False
        self.state["stopped_because"] = reason
        work.cancel()
        return True

    async def shutdown(self) -> None:
        if self.cancel("the engine stops") and self._work is not None:
            await asyncio.wait({self._work}, timeout=LEASE_WAIT_S)

    # ------------------------------------------------------------------ what to measure
    async def _machine_key(self) -> str:
        if not self._machine:
            from engine.llm.speeds.store import machine_key

            planner = getattr(self._services, "memory_planner", None)
            try:
                total = (await planner.gpu()).total_mb if planner is not None else 0
            except Exception:
                total = 0
            self._machine = machine_key(total)
            if self.store.writable and self.store.activate(self._machine):     # its own last valid measures
                self.install()
        return self._machine

    async def measured(self, model: str) -> dict[str, dict[str, float]]:
        """The engines measured for `model` on this machine, its own file only (a twin's or a pack's group is another
        file: its proposal says so): {engine: {decode_tps, ttft_s, measured_at}}, the latest of each; {} if none."""
        machine, found = await self._machine_key(), {}
        for key, group in self.store.groups().items():
            if group.get("model") != model or group.get("twin") or group.get("pack"):
                continue
            for engine, result in self.store.results(key).items():
                if result.ok and result.machine == machine \
                        and result.measured_at >= found.get(engine, {}).get("measured_at", 0.0):
                    found[engine] = {"decode_tps": round(result.decode_tps, 1), "ttft_s": round(result.ttft_s, 2),
                                     "measured_at": result.measured_at}
        return found

    async def _candidates(self) -> list[str]:
        """The chat models in use: the default, those with a chosen engine, those measured lately."""
        names = [str(getattr(getattr(self._services.settings, "ollama", None), "default_model", "") or "")]
        for choices in (self._selector.preferences._read().get("users") or {}).values():
            names.extend(choices)
        try:
            from engine.llm.speeds.store import store_for

            names.extend(store_for(self._services).recent_models(MAX_MODELS))
        except Exception as exc:
            logger.debug("Engine calibration: the measured models not read: %s", exc)
        found = []
        for name in dict.fromkeys(name for name in names if name):
            if len(found) >= MAX_MODELS:
                break
            if await self._services.models.get(name) is not None:
                found.append(name)
        return found

    async def group_of(self, model: str) -> Group | None:
        """The group of `model` when more than one engine serves its weights (None otherwise)."""
        selector = self._selector
        kind = await selector.kind(model)
        if not kind or kind == VLLM:
            return None
        weights = await selector.weights(model, kind)
        key = await asyncio.to_thread(weights_key, weights) if weights is not None else ""
        if not key:
            return None
        options = await selector.options(model, restricted=False, probe=True)
        members = {option.engine: option.target for option in options if option.available and option.engine != VLLM}
        today = selector.today(model, kind)
        if len(members) < 2 or today not in members:
            return None
        twin: dict[str, Any] = {}
        if kind == OLLAMA and members.get(LLAMACPP, model) != model:     # llama.cpp reads another file of the model
            name, twin = await selector.twin(model, weights)
            found = identity.weights_of_file(twin.get("path")) if name == members[LLAMACPP] else None
            twin_key = await asyncio.to_thread(weights_key, found) if found is not None else ""
            if not twin_key:
                return None
            key = f"{key}+{twin_key}"                    # a group of its own: the blob's measures stay the blob's
        pack = selector.pack(model) if STRATA in members and kind != STRATA else {}
        if pack and pack["target"] == members[STRATA]:   # Strata reads another file of the model: a group of its own
            found = identity.weights_of_file(pack.get("path"))
            pack_key = await asyncio.to_thread(weights_key, found) if found is not None else ""
            if not pack_key:
                return None
            key = f"{key}+{pack_key}"
        else:
            pack = {}
        return Group(key=key, model=model, kind=kind, today=today, members=members,
                     weights={"path": weights.path, "size": weights.size}, twin=twin, pack=pack)

    def _stale(self, key: str, engine: str, machine: str, build: str, now: float, target: str = "") -> bool:
        """To be measured: no valid measure of this machine, build and name, younger than calibration_max_age_days
        and taken by the current method (an older one-sample measure is taken again, kept meanwhile), unless a
        failed attempt of the same is younger than ERROR_RETRY_S."""
        def same(result: Result | None) -> bool:     # measured under another name: not this member's measure
            return result is not None and result.machine == machine and result.build == build \
                and (not target or result.target == target)

        valid, failed = self.store.valid(key, engine, machine), self.store.attempt(key, engine)
        max_age = float(getattr(self._settings, "calibration_max_age_days", 30) or 30) * 86400
        if same(valid) and valid.method >= METHOD and now - valid.measured_at <= max_age:
            return False
        return not (same(failed) and now - failed.measured_at <= ERROR_RETRY_S)

    async def pending(self, fresh: bool = False) -> list[tuple[Group, list[str]]]:
        """The groups with an engine to measure, and those engines (cached PLAN_TTL_S)."""
        now = self._clock()
        if not fresh and self._plan is not None and now - self._plan[0] < PLAN_TTL_S:
            return self._plan[1]
        machine, self._builds = await self._machine_key(), {}
        groups: dict[str, Group] = {}
        for model in await self._candidates():
            try:
                group = await self.group_of(model)
            except Exception as exc:                     # one model not readable: the others still measured
                logger.debug("Engine calibration: %s not looked at: %s", model, exc)
                continue
            if group is not None and group.key not in groups:
                groups[group.key] = group
        plan = []
        for group in groups.values():
            stale = []
            for engine in group.members:
                if engine not in self._builds:
                    self._builds[engine] = await self.driver.build(engine)
                if self._stale(group.key, engine, machine, self._builds[engine], now, group.members[engine]):
                    stale.append(engine)
            if stale:
                plan.append((group, sorted(stale, key=lambda engine: engine != group.today)))
        self._plan = (now, plan)
        return plan

    # ------------------------------------------------------------------ a run
    async def _leased(self, model: str, engine: str, work: Any, mine: Any) -> None:
        """Runs `work` (a coroutine) under a preemptible GPU lease, watched (_watch); the state says what runs."""
        gpu = getattr(getattr(self._services, "ollama", None), "gpu", None)
        lease_scope = gpu.preemptible(LEASE, LEASE_WAIT_S) if hasattr(gpu, "preemptible") else \
            contextlib.nullcontext(None)
        self.state.update(running=True, model=model, engine=engine, stopped_because="", last_run_at=self._clock())
        async with lease_scope as lease:
            if lease is not None:
                lease.holding(True)
            self._work = asyncio.create_task(work)
            try:
                await self._watch(self._work, lease, mine)
            finally:
                if not self._work.done():
                    self._work.cancel()
                    await asyncio.wait({self._work}, timeout=LEASE_WAIT_S)
                self._work = None
                self.state.update(running=False, engine="")
                if lease is not None:
                    lease.holding(False)

    async def run(self, group: Group, engines: list[str]) -> str:
        """Measures `engines` of `group` under a preemptible GPU lease, watched; then the proposals."""
        self.store.put_group(group.key, model=group.model, kind=group.kind, today=group.today,
                             members=group.members, weights=group.weights, twin=group.twin, pack=group.pack)
        measured: list[str] = []
        await self._leased(group.model, "", self._measure(group, engines, measured), set(group.members.values()))
        self._plan = None                                # looked for again at the next tick
        self.propose(group)
        stopped = self.state["stopped_because"]
        outcome = (f"stopped ({stopped})" if stopped else "measured") + \
            f": {group.model} on {', '.join(LABELS.get(e, e) for e in measured) or 'no engine'}"
        self.state["last_outcome"] = outcome
        logger.info("Engine calibration %s", outcome)
        return outcome

    async def _watch(self, work: asyncio.Task, lease: Any, mine: Any = ()) -> None:
        """Waits for the run; stops it when the GPU is wanted (module docstring; `mine`: the models it measures)."""
        next_foreign = self._clock() + FOREIGN_EVERY_S
        while not work.done():
            done, _ = await asyncio.wait({work}, timeout=WATCH_S)
            if done:
                break
            reason = self._quick_busy(lease if lease is not None else _NO_LEASE)
            if not reason and self._clock() >= next_foreign:
                next_foreign = self._clock() + FOREIGN_EVERY_S
                reason = await self._run_probe() or await self._foreign_models(mine)
            if reason:
                self.cancel(reason)
                await asyncio.wait({work}, timeout=LEASE_WAIT_S)
                break
        if work.done() and not work.cancelled() and work.exception() is not None:
            logger.warning("Engine calibration failed: %s", work.exception())

    async def run_drafter(self, job: Any) -> str:
        """Measures one model's drafter with and without it (calibration_drafters.py) under the same lease and
        watchdog; nothing to propose: the drafter rule reads the measure at the model's next start."""
        from engine.llm.engines.calibration_drafters import LABEL

        done: list[str] = []

        async def work() -> None:
            try:
                done.append(await self.drafters.measure(job, await self._machine_key()))
            except GpuTaken as exc:                      # another program's model: no result, the run waits
                self.state["stopped_because"] = str(exc)

        await self._leased(job.model, LABEL, work(), {job.model})
        stopped = self.state["stopped_because"]
        outcome = f"stopped ({stopped}): the drafter of {job.model}" if stopped else \
            (done[0] if done else f"the drafter of {job.model}: not measured")
        self.state["last_outcome"] = outcome
        logger.info("Engine calibration %s", outcome)
        return outcome

    async def _measure(self, group: Group, engines: list[str], measured: list[str]) -> None:
        machine = await self._machine_key()
        for engine in engines:
            self.state["engine"] = engine
            build = self._builds.get(engine)
            if build is None:
                build = self._builds[engine] = await self.driver.build(engine)
            try:
                result = await self.driver.measure(engine, group.members[engine])
            except GpuTaken as exc:                      # another program's model: no result, the run waits
                self.state["stopped_because"] = str(exc)
                return
            result.machine, result.build, result.measured_at = machine, build, self._clock()
            self.store.put_result(group.key, result)
            measured.append(engine)

    # ------------------------------------------------------------------ proposals
    def _fresh(self, key: str) -> dict[str, Result]:
        """The results of this machine and of the engines' current builds (a stale one proposes nothing)."""
        return {engine: result for engine, result in self.store.results(key).items()
                if result.machine == self._machine and (engine not in self._builds
                                                        or result.build == self._builds[engine])}

    def propose(self, group: Group) -> dict[str, Any] | None:
        """The group's proposal from its fresh results: a new one is recorded, an open one no longer holding is
        withdrawn, an accepted one is marked when the latest measures no longer find it faster (and, when its engine
        is still its decider's choice and now measures clearly slower, a proposal back: _backs)."""
        stored = self.store.groups().get(group.key) or {}
        results = self._fresh(group.key)
        proposal = best_proposal(group.key, stored, results)
        mine = [p for p in self.store.proposals().values() if p.get("group") == group.key]
        found = {p["id"]: p for p in [proposal, *self._backs(group.key, stored, results, mine)] if p is not None}
        self.store.drop_proposals([p["id"] for p in mine if p.get("status") == OPEN and p["id"] not in found])
        for item in found.values():
            known = self.store.proposals().get(item["id"])
            if known is None or known.get("status") == OPEN:
                self.store.put_proposal({**item, "created_at": (known or item)["created_at"]})
                if known is None:
                    logger.info("Engine calibration: %s is faster than %s for %s on this machine (proposed%s)",
                                LABELS.get(item["engine"], item["engine"]), LABELS.get(item["today"], item["today"]),
                                group.model, ", back from the accepted one" if item.get("replaces") else "")
        for accepted in (p for p in mine if p.get("status") == ACCEPTED):
            still = faster(results.get(accepted.get("today")), results.get(accepted.get("engine"))) is not None
            if accepted.get("still_faster", True) != still:
                self.store.put_proposal({**accepted, "still_faster": still})
        self.install()
        return proposal

    def _backs(self, key: str, stored: dict[str, Any], results: dict[str, Result],
               mine: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The proposals back: for each accepted proposal whose engine its decider still uses for the model, the
        engine it replaced when that one now measures clearly faster (best_proposal with the accepted engine as
        today's). "replaces" names the accepted proposal; the owner decides, as for any proposal."""
        members, backs = stored.get("members") or {}, {}
        for accepted in mine:
            engine, before = str(accepted.get("engine") or ""), str(accepted.get("today") or "")
            if accepted.get("status") != ACCEPTED or engine not in members or before not in members:
                continue
            choices = self._selector.preferences.choices(accepted.get("decided_by"))
            if choices.get(str(accepted.get("model") or "")) != engine:
                continue                                 # chosen otherwise since (auto drops a slower engine itself)
            back = best_proposal(key, {**stored, "today": engine,
                                       "members": {before: members[before], engine: members[engine]}}, results)
            if back is not None:
                backs[back["id"]] = {**back, "replaces": accepted["id"]}
        return list(backs.values())

    def listing(self) -> list[dict[str, Any]]:
        """Every proposal, the open ones first, then the newest."""
        rows = list(self.store.proposals().values())
        return sorted(rows, key=lambda p: (p.get("status") != OPEN, -float(p.get("created_at") or 0)))

    async def decide(self, proposal_id: str, accept: bool, user_id: str | None) -> dict[str, Any]:
        """Accepts (the user's preference written) or dismisses an open proposal. KeyError: unknown; ValueError: not
        open any more, or the engine cannot serve the model now."""
        from engine.llm.engines.preferences import user_key

        proposal = self.store.proposals().get(proposal_id)
        if proposal is None:
            raise KeyError(proposal_id)
        if proposal.get("status") != OPEN:
            raise ValueError(f"the proposal was already {proposal.get('status')}")
        if not self.store.writable:
            raise ValueError("data/engine_calibration.json was written by a newer CarlEgid: not changed")
        if accept:
            option = await self._selector.option(proposal["model"], proposal["engine"], restricted=False)
            if not option.available:
                raise ValueError(f"{option.label} cannot serve {proposal['model']} now: {option.reason}")
            if proposal.get("target") and option.target != proposal["target"]:      # a twin added or taken away
                raise ValueError(f"{option.label} now serves {proposal['model']} as {option.target}, not as the "
                                 f"measured {proposal['target']}: it is measured again first")
            await asyncio.to_thread(self._selector.preferences.set, user_id, proposal["model"], proposal["engine"])
        decided = self.store.decide(proposal_id, ACCEPTED if accept else DISMISSED, user_key(user_id))
        if decided is None:
            raise ValueError("the proposal was decided meanwhile")
        self.install()
        return decided

    def status(self) -> dict[str, Any]:
        return {**self.state, "enabled": self.on, "writable": self.store.writable,
                "free_since": self._free_since, "groups": len(self.store.groups()), "drafters": self.drafters.on,
                "failed": self.store.attempts()}


class _NoLease:
    """The watchdog without a GPU coordinator: never requested."""
    requested, reason = False, ""


_NO_LEASE = _NoLease()


def calibrator_of(services: ModelJobs) -> Calibrator:
    """The selector's calibrator, made at its first use (the accepted proposals installed then, selector on)."""
    from engine.llm.engines.registry import selector_of

    selector = selector_of(services)
    if selector.calibrator is None:
        selector.calibrator = Calibrator(services, selector)
        if selector.calibrator.on:
            selector.calibrator.install()
    return selector.calibrator


__all__ = ["Calibrator", "Group", "LEASE", "calibrator_of", "foreign_gpu_use", "weights_key"]
