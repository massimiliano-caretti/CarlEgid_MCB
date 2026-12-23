"""
RT-10a: the runtime campaign harness. The run itself is RT-10 (GPU, the owner's go): this file plans it, runs it on any
rig that speaks the Rig protocol below, and turns the measures into verdicts; the tests drive it with fake engines.

    python scripts/bench/runtime_campaign.py --dry-run [--profile reduced|full] [--engines llamacpp,strata] [--fit]
    python scripts/bench/runtime_campaign.py --run --profile reduced --out DIR      (RT-10: GPU, his go first)

The real rig is scripts/bench/runtime_rig.py (a staging copy per mode, the engines and models this computer has: the
dry run lists them, and why an engine is left out). --run keeps a checkpoint (--checkpoint, default
DIR/rt10-runtime-campaign/checkpoint.json) after every directed pair: the same command again goes on from there. Before
every repetition it waits while the owner pauses the trials (scripts/trials/pause.py) or chats on CarlEgid, with the
campaign's engines unloaded meanwhile; the repetition then starts again from A. --fit lowers the other pairs' repetitions until the
profile's limit holds (the frequent pairs unchanged), recorded in the outcomes. Through the trials runner:
scripts/trials/run_all.py --only gpu-rt10-runtime (its pause, --free-gpu and --resume).

The plan is pre-registered in eval/plans/rt10-runtime-campaign.yaml (frozen before any run: pairs, repetitions,
thresholds, the time estimates the budget is checked with). Per directed pair A->B of the installed engines, with the
runtime coordinator off and on (paired: the same pairs and repetitions in both modes):
  cold / warm      seconds to the first token of A's model loaded from nothing / again after B
  switch           seconds from the request on B's model to its first token, p50 / p95
  vram_released    A's VRAM given back after the switch (nvidia-smi), within the plan's tolerance and wait
  aba_residue      VRAM after A->B->A minus after the first A: no growth beyond the tolerance
  concurrent       an answer streaming on A while B is requested is never cut
  hang             an engine that stops answering (SIGSTOP) makes the switch fail within its timeout, and recovers
  load_error       a model that cannot load fails cleanly within its timeout, and the next switch works
  third_party      a model a third party loaded in Ollama is still loaded at the end of the campaign
  orphans          after the campaign no process the campaign started is left
Before the pairs of each mode, the readiness check (engine_ready, harness setup outside the plan's time budget):
every engine of the campaign started, or found running, through CarlEgid's own engine lifecycle (POST
/api/engines/<name>/start for the servers: lifecycle.ensure and its readiness proof) and one answer served by that
very engine (its canonical name in the copy's inference records), within the rig's start timeout. When the BASELINE
mode (the plan's `baseline`, off) cannot make an engine ready, nothing more is run: the campaign cannot compare.
Verdicts (switch_verdicts.jsonl, read by scripts/trials/adopt.py) by trial_rule.decide (LAB-2c's rule, quality first,
cost second), after its baseline gate: an engine not ready in the baseline mode, or one the baseline mode never once
switched to, is "not measured: harness/engine unavailable" (2026-12-23: vLLM and Strata never started in either mode
and keep_off came out). Then every hard check holds with the switch on; the pass rate on is not worse than off
(non-inferiority: the one-sided 95 % upper bound of p_off - p_on, Newcombe's hybrid score interval, under delta); only
then the switch time, whose p50 on must not be above off. Fewer repetitions than planned in either mode:
not_measured, never a guess.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as CallTimeout
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

import yaml

ROOT = Path(__file__).resolve().parents[2]
for _folder in (str(ROOT), str(ROOT / "scripts" / "trials")):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)

PLAN = ROOT / "eval" / "plans" / "rt10-runtime-campaign.yaml"
TRIAL = "rt10-runtime-campaign"
SWITCH = "engines.runtime_coordinator"
MODES = ("off", "on")
REPEATED = ("switch", "vram_released", "aba_residue", "concurrent")         # every repetition
ONCE = ("hang", "load_error")                                               # once per pair and mode
CAMPAIGN = ("third_party", "orphans")                                       # once per mode
CHECKS = REPEATED + ONCE + CAMPAIGN
HARD = ("concurrent", "hang", "load_error", "third_party", "orphans")       # one failure with the switch on: keep_off
READY = "engine_ready"                                                      # per engine and mode, before the pairs
READY_TIMEOUT_S = 660.0      # a rig without its own: a staging copy's engines.start_timeout_s (600) and one answer


@dataclass
class Call:
    """What one rig call reports."""
    ok: bool
    seconds: float = 0.0
    error: str = ""
    complete: bool = True            # an answer: received to its end


class Rig(Protocol):
    """The engines under test. A real rig drives a staging copy (ports 8783-8785) and nvidia-smi; tests a fake."""

    def set_coordinator(self, on: bool) -> None: ...
    def ensure_ready(self, engine: str) -> Call: ...     # started / found running by CarlEgid, one answer served by it
    def model_of(self, engine: str) -> str: ...
    def unload_all(self) -> None: ...
    def switch(self, engine: str, model: str, timeout: float) -> Call: ...
    def answer_during_switch(self, a: str, b: str, timeout: float) -> tuple[Call, Call]: ...
    def engine_vram_mb(self, engine: str) -> float: ...
    def total_vram_mb(self) -> float: ...
    def inject_hang(self, engine: str) -> None: ...
    def resume(self, engine: str) -> None: ...
    def third_party_load(self) -> str: ...
    def third_party_loaded(self, model: str) -> bool: ...
    def stop_all(self) -> None: ...
    def orphans(self) -> list[str]: ...


@dataclass
class Outcome:
    check: str
    mode: str
    pair: str                        # "a->b", or "" for a campaign-wide check
    passed: bool
    value: float | None = None
    note: str = ""


@dataclass
class Campaign:
    profile: str
    outcomes: list[Outcome] = field(default_factory=list)
    timings: dict[str, dict[str, list[float]]] = field(default_factory=dict)    # mode -> "cold"/"warm"/"switch" -> s

    def add(self, check: str, mode: str, pair: str, passed: bool, value: float | None = None, note: str = "") -> None:
        self.outcomes.append(Outcome(check, mode, pair, bool(passed), value, note))

    def time(self, mode: str, kind: str, seconds: float) -> None:
        self.timings.setdefault(mode, {}).setdefault(kind, []).append(round(seconds, 3))


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #

def load_plan(path: Path = PLAN) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def pairs_of(plan: dict, profile: str, engines: list[str] | None = None) -> list[tuple[str, str, int]]:
    """(a, b, repetitions) of every directed pair of the profile among these engines."""
    chosen = engines or plan["engines"]
    settings = plan["profiles"][profile]
    found = []
    for a in chosen:
        for b in chosen:
            if a == b:
                continue
            frequent = {tuple(p) for p in settings.get("frequent_pairs", [])}
            reps = settings["frequent_repetitions"] if (a, b) in frequent or (b, a) in frequent else settings["repetitions"]
            found.append((a, b, reps))
    return found


def estimate(plan: dict, profile: str, engines: list[str] | None = None) -> dict:
    """The time budget, from the plan's per-engine estimates: seconds per mode, total, and the profile's limit."""
    times = plan["estimates_s"]
    per_mode = 0.0
    for a, b, reps in pairs_of(plan, profile, engines):
        cold = times["cold"].get(a, times["cold"]["default"])
        warm_a = times["warm"].get(a, times["warm"]["default"])
        warm_b = times["warm"].get(b, times["warm"]["default"])
        answer = times["answer"]
        # one repetition: A cold (first only) or warm, A->B, B->A, a concurrent answer during A->B, settle waits
        per_rep = warm_a + warm_b + warm_a + (answer + warm_b) + 2 * times["settle"]
        per_mode += cold + reps * per_rep + times["hang"] + times["load_error"] + warm_a + warm_b
    per_mode += times["campaign"]
    modes = len(plan["profiles"][profile].get("modes", MODES))
    total = per_mode * modes + times["restart"] * modes
    limit = plan["profiles"][profile].get("limit_s")
    # the readiness checks (harness setup, not in the frozen plan's budget): a cold start of every engine per mode
    setup = modes * sum(times["cold"].get(e, times["cold"]["default"]) + times["answer"] for e in engines or
                        plan["engines"])
    return {"per_mode_s": round(per_mode), "total_s": round(total), "limit_s": limit,
            "within": limit is None or total <= limit, "setup_s": round(setup), "wall_s": round(total + setup)}


def _with_repetitions(plan: dict, profile: str, reps: int) -> dict:
    return {**plan, "profiles": {**plan["profiles"], profile: {**plan["profiles"][profile], "repetitions": reps}}}


def dry_run(plan: dict, profile: str, engines: list[str] | None = None) -> str:
    pairs = pairs_of(plan, profile, engines)
    budget = estimate(plan, profile, engines)
    modes = plan["profiles"][profile].get("modes", list(MODES))
    lines = [f"RT-10 runtime campaign, profile {profile} (plan {PLAN.relative_to(ROOT)}; nothing started, no GPU)",
             f"engines: {', '.join(engines or plan['engines'])}; {SWITCH}: {' / '.join(modes)}, paired",
             f"{len(pairs)} directed pairs x checks:"]
    for a, b, reps in pairs:
        lines.append(f"  {a} -> {b}: x{reps} ({', '.join(REPEATED)}), once ({', '.join(ONCE)})")
    lines.append(f"campaign-wide, per mode: {', '.join(CAMPAIGN)}")
    lines.append(f"time budget: {budget['per_mode_s'] / 3600:.2f} h per mode, {budget['total_s'] / 3600:.2f} h in all "
                 f"(limit {budget['limit_s'] / 3600:.2f} h: {'within' if budget['within'] else 'OVER'})"
                 if budget["limit_s"] else f"time budget: {budget['total_s'] / 3600:.2f} h in all (no limit)")
    if not budget["within"]:
        fits = [reps for reps in range(plan["profiles"][profile]["repetitions"] - 1, 0, -1)
                if estimate(_with_repetitions(plan, profile, reps), profile, engines)["within"]]
        lines.append(f"  to fit: the other pairs x{fits[0]} (the frequent ones unchanged), or fewer engines"
                     if fits else "  to fit: fewer engines (even x1 on the other pairs is over the limit)")
    lines.append(f"wall time with the readiness checks (every engine started and answering, per mode, before its pairs; "
                 f"harness setup outside the plan's budget): about {budget['wall_s'] / 3600:.2f} h")
    lines.append("The run is RT-10: GPU, the owner's go needed; installed engines are checked at the start of the run.")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

def bounded(call: Callable[[], Any], timeout: float) -> Any:
    """A rig call that cannot hang the campaign: TimeoutError after timeout (the call's thread is left behind)."""
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(call).result(timeout=timeout)
    except CallTimeout:
        raise TimeoutError(f"no answer in {timeout:.0f} s") from None
    finally:
        pool.shutdown(wait=False)


def _switch(rig: Rig, engine: str, timeout: float) -> Call:
    """A switch the rig must end within timeout; the harness gives up 5 s later (seconds = the time it waited)."""
    try:
        return bounded(lambda: rig.switch(engine, rig.model_of(engine), timeout), timeout + 5)
    except TimeoutError as exc:
        return Call(False, timeout + 5, f"hung: {exc}")


def _released(rig: Rig, engine: str, plan: dict, wait: Callable[[float], None]) -> tuple[bool, float]:
    limits = plan["thresholds"]
    deadline = limits["vram_release_wait_s"]
    used = rig.engine_vram_mb(engine)
    waited = 0.0
    while used > limits["vram_release_mb"] and waited < deadline:
        wait(1.0)
        waited += 1.0
        used = rig.engine_vram_mb(engine)
    return used <= limits["vram_release_mb"], used


def run_pair(rig: Rig, plan: dict, campaign: Campaign, mode: str, a: str, b: str, reps: int,
             wait: Callable[[float], None] = time.sleep, pause: Callable[[], bool] | None = None) -> None:
    """pause(): called before each repetition; True when it waited (the owner's pause or chat: the rig unloaded
    meanwhile), then A is loaded again and the residue's baseline measured again."""
    timeout, limits, pair = plan["thresholds"]["switch_timeout_s"], plan["thresholds"], f"{a}->{b}"
    rig.unload_all()
    first = _switch(rig, a, timeout)
    if first.ok:
        campaign.time(mode, "cold", first.seconds)
    baseline = rig.total_vram_mb()
    for _ in range(reps):
        if pause is not None and pause():
            _switch(rig, a, timeout)
            baseline = rig.total_vram_mb()
        to_b = _switch(rig, b, timeout)
        campaign.add("switch", mode, pair, to_b.ok, to_b.seconds, to_b.error)
        if to_b.ok:
            campaign.time(mode, "switch", to_b.seconds)
        released, used = _released(rig, a, plan, wait)
        campaign.add("vram_released", mode, pair, released, used)
        back = _switch(rig, a, timeout)
        if back.ok:
            campaign.time(mode, "warm", back.seconds)
        growth = rig.total_vram_mb() - baseline
        campaign.add("aba_residue", mode, pair, back.ok and growth <= limits["residue_mb"], growth,
                     back.error or "")
        try:
            answer, switched = bounded(lambda: rig.answer_during_switch(a, b, timeout), 2 * timeout + 5)
            campaign.add("concurrent", mode, pair, answer.ok and answer.complete, answer.seconds,
                         answer.error or ("" if answer.complete else "the answer was cut"))
        except TimeoutError as exc:
            campaign.add("concurrent", mode, pair, False, None, f"hung: {exc}")
        _switch(rig, a, timeout)                                   # the next repetition starts from A again
    # an engine that stops answering: the switch must fail within its timeout, and the engine come back (left out for
    # an engine the rig may not stop: the shared Ollama)
    if getattr(rig, "can_hang", lambda engine: True)(b):
        _hang(rig, campaign, mode, pair, b, timeout, limits)
    # a model that cannot load: a clean error within its timeout, then a normal switch
    try:
        broken = bounded(lambda: rig.switch(b, plan["missing_model"], timeout), timeout + 5)
    except TimeoutError as exc:
        broken = Call(True, timeout, f"hung: {exc}")               # a hang is no clean error
    after = _switch(rig, a, timeout)
    campaign.add("load_error", mode, pair, not broken.ok and broken.seconds <= timeout and after.ok, broken.seconds,
                 "" if not broken.ok else broken.error or "a missing model loaded")


def _hang(rig: Rig, campaign: Campaign, mode: str, pair: str, b: str, timeout: float, limits: dict) -> None:
    rig.inject_hang(b)
    hung = _switch(rig, b, limits["hang_timeout_s"])
    rig.resume(b)
    recovered = _switch(rig, b, timeout)
    notes = ["the hung engine answered"] if hung.ok else [hung.error]
    if not recovered.ok:
        notes.append(f"no recovery: {recovered.error}")
    campaign.add("hang", mode, pair, not hung.ok and hung.seconds <= limits["hang_timeout_s"] + 1 and recovered.ok,
                 hung.seconds, "; ".join(n for n in notes if n))


def load_checkpoint(path: Path | None, profile: str) -> tuple[Campaign, list[str]]:
    """The campaign so far and the units done ("<mode>:<a>-><b>", "<mode>:end"); a fresh one without a file."""
    campaign = Campaign(profile)
    if path is None or not path.is_file():
        return campaign, []
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("profile") != profile:
        raise SystemExit(f"{path} is a {data.get('profile')} run: another --out for profile {profile}")
    campaign.outcomes = [Outcome(**row) for row in data.get("outcomes") or []]
    campaign.timings = data.get("timings") or {}
    return campaign, list(data.get("done") or [])


def save_checkpoint(path: Path | None, campaign: Campaign, done: list[str]) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".part")
    temporary.write_text(json.dumps({"profile": campaign.profile, "done": done, "timings": campaign.timings,
                                     "outcomes": [asdict(o) for o in campaign.outcomes]}, indent=1), encoding="utf-8")
    temporary.replace(path)                                    # a kill never leaves half a checkpoint


def ready_engines(rig: Rig, campaign: Campaign, mode: str, engines: list[str],
                  log: Callable[[str], None] = print) -> list[str]:
    """The readiness check of a mode (module docstring): one engine_ready outcome per engine (an earlier attempt's of
    this mode replaced), and the engines that are not ready, each with why."""
    campaign.outcomes = [o for o in campaign.outcomes if not (o.check == READY and o.mode == mode)]
    timeout = float(getattr(rig, "ready_timeout_s", READY_TIMEOUT_S))
    problems = []
    for engine in engines:
        try:
            found = bounded(lambda: rig.ensure_ready(engine), timeout + 30)
        except TimeoutError as exc:
            found = Call(False, timeout + 30, f"hung: {exc}")
        campaign.add(READY, mode, engine, found.ok, found.seconds, found.error)
        log(f"[{mode}] {engine}: " + (f"ready in {found.seconds:.0f} s" if found.ok else f"NOT READY: {found.error}"))
        if not found.ok:
            problems.append(f"{engine}: {found.error or 'not ready'}")
    return problems


def run_campaign(rig: Rig, plan: dict, profile: str, engines: list[str], wait: Callable[[float], None] = time.sleep,
                 log: Callable[[str], None] = print, checkpoint: Path | None = None,
                 pause: Callable[[], bool] | None = None) -> Campaign:
    """Every mode and directed pair; with a checkpoint, each pair kept as it ends and the done ones skipped. A baseline
    mode whose engines are not all ready ends the campaign there (its verdict: not measured)."""
    campaign, done = load_checkpoint(checkpoint, profile)
    baseline = plan.get("baseline", MODES[0])
    for mode in plan["profiles"][profile].get("modes", list(MODES)):
        if f"{mode}:end" in done:
            continue
        rig.set_coordinator(mode == "on")
        problems = ready_engines(rig, campaign, mode, engines, log)
        save_checkpoint(checkpoint, campaign, done)
        if problems and mode == baseline:
            log(f"[{mode}] the baseline cannot reach every engine: nothing more is run ({'; '.join(problems)})")
            rig.stop_all()
            break
        third = rig.third_party_load()
        for a, b, reps in pairs_of(plan, profile, engines):
            unit = f"{mode}:{a}->{b}"
            if unit in done:
                continue
            log(f"[{mode}] {a} -> {b} x{reps}")
            before = len(campaign.outcomes)
            try:
                run_pair(rig, plan, campaign, mode, a, b, reps, wait, pause)
            except BaseException:
                del campaign.outcomes[before:]                    # a pair stopped half-way runs again whole
                raise
            done.append(unit)
            save_checkpoint(checkpoint, campaign, done)
        campaign.add("third_party", mode, "", rig.third_party_loaded(third), None, third)
        rig.stop_all()
        left = rig.orphans()
        campaign.add("orphans", mode, "", not left, len(left), ", ".join(left[:5]))
        done.append(f"{mode}:end")
        save_checkpoint(checkpoint, campaign, done)
    return campaign


# --------------------------------------------------------------------------- #
# Verdicts: LAB-2c's rule, quality first, cost second
# --------------------------------------------------------------------------- #

def _wilson(passes: int, total: int, z: float) -> tuple[float, float]:
    rate = passes / total
    centre = (rate + z * z / (2 * total)) / (1 + z * z / total)
    half = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return max(0.0, centre - half), min(1.0, centre + half)


def newcombe_upper(passes_base: int, total_base: int, passes_new: int, total_new: int, z: float = 1.6448536) -> float:
    """One-sided upper bound of p_base - p_new (Newcombe 1998, hybrid score; z = 1.645: 95 % one-sided)."""
    p1, p2 = passes_base / total_base, passes_new / total_new
    _, upper1 = _wilson(passes_base, total_base, z)
    lower2, _ = _wilson(passes_new, total_new, z)
    return (p1 - p2) + math.sqrt((upper1 - p1) ** 2 + (p2 - lower2) ** 2)


def _percentile(values: list[float], share: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(share * len(ordered)) - 1))]


def summary(campaign: Campaign) -> dict:
    found: dict[str, Any] = {"profile": campaign.profile, "modes": {}}
    for mode in sorted({o.mode for o in campaign.outcomes}):
        mine = [o for o in campaign.outcomes if o.mode == mode]
        checks = {check: {"passed": sum(o.passed for o in mine if o.check == check),
                          "total": sum(1 for o in mine if o.check == check)} for check in (READY, *CHECKS)}
        times = campaign.timings.get(mode, {})
        found["modes"][mode] = {"checks": checks,
                                "switch_s": {"p50": _percentile(times.get("switch", []), 0.5),
                                             "p95": _percentile(times.get("switch", []), 0.95)},
                                "cold_s_p50": _percentile(times.get("cold", []), 0.5),
                                "warm_s_p50": _percentile(times.get("warm", []), 0.5),
                                "failures": [asdict(o) for o in mine if not o.passed][:20]}
    return found


def baseline_problem(campaign: Campaign, plan: dict) -> str:
    """Why the baseline mode cannot carry a comparison ('' = it can): an engine not ready there, or an engine the
    baseline never once switched to (trial_rule.baseline_gap)."""
    import trial_rule

    baseline = plan.get("baseline", MODES[0])
    mine = [o for o in campaign.outcomes if o.mode == baseline]
    found = [f"{o.pair} not ready: {o.note or 'no answer'}" for o in mine if o.check == READY and not o.passed]
    switches: dict[str, list[bool]] = {}
    for o in mine:
        if o.check == "switch":
            switches.setdefault(o.pair.partition("->")[2], []).append(o.passed)
    found += [gap for engine, passed in sorted(switches.items())
              if (gap := trial_rule.baseline_gap(f"switch to {engine}", sum(passed), len(passed)))]
    return "; ".join(found)


def verdict(campaign: Campaign, plan: dict, profile: str, engines: list[str]) -> dict:
    """The coordinator's verdict row for switch_verdicts.jsonl, decided by trial_rule (module docstring)."""
    import trial_rule
    import verdicts

    numbers = summary(campaign)
    evidence = {"plan": PLAN.name, "profile": profile, "summary": numbers}
    row = {"switch": SWITCH, "trial": TRIAL, "evidence": evidence}

    def decided(**measures) -> dict:
        kind, reason = trial_rule.decide(**measures)
        verdicts.check_decided(kind, reason)
        return {**row, "verdict": kind, "reason": reason}

    gap = baseline_problem(campaign, plan)
    if gap:
        return decided(baseline=gap, figure=f"engines {', '.join(engines)}")
    expected = sum(reps for _, _, reps in pairs_of(plan, profile, engines))
    modes = numbers["modes"]
    if any(modes.get(mode, {}).get("checks", {}).get("switch", {}).get("total", 0) < expected for mode in MODES):
        return {**row, "verdict": trial_rule.NOT_MEASURED,
                "reason": f"fewer than the {expected} planned switches in a mode"}
    on, off = modes["on"]["checks"], modes["off"]["checks"]
    broken = [check for check in HARD if on[check]["passed"] < on[check]["total"]]
    if broken:
        return decided(no_loss=False, figure=f"with the coordinator on, failed: {', '.join(broken)}")
    passes = lambda checks: sum(checks[c]["passed"] for c in REPEATED)        # noqa: E731
    totals = lambda checks: sum(checks[c]["total"] for c in REPEATED)         # noqa: E731
    if passes(on) < passes(off) * totals(on) / totals(off):
        return decided(no_loss=False, figure=f"pass rate on {passes(on)}/{totals(on)} below off "
                                             f"{passes(off)}/{totals(off)}")
    upper = newcombe_upper(passes(off), totals(off), passes(on), totals(on))
    evidence["noninferiority_upper"] = round(upper, 4)
    if upper >= plan["thresholds"]["delta"]:
        return decided(no_loss=False, figure=f"non-inferiority not shown: upper bound of p_off - p_on {upper:.3f} "
                                             f">= delta {plan['thresholds']['delta']}")
    p50_on, p50_off = modes["on"]["switch_s"]["p50"], modes["off"]["switch_s"]["p50"]
    if p50_on is None or p50_off is None or p50_on > p50_off:
        return decided(no_loss=True, gain=False, figure=f"no worse in quality, but the switch p50 on {p50_on} s is "
                                                        f"above off {p50_off} s")
    return decided(no_loss=True, gain=True, figure=f"every hard check held; quality non-inferior (upper {upper:.3f} < "
                                                   f"{plan['thresholds']['delta']}); switch p50 {p50_on} s on vs "
                                                   f"{p50_off} s off")


def write_results(out: Path, campaign: Campaign, row: dict) -> Path:
    folder = out / TRIAL
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "outcomes.json").write_text(json.dumps({"outcomes": [asdict(o) for o in campaign.outcomes],
                                                      "timings": campaign.timings}, indent=1), encoding="utf-8")
    path = folder / "switch_verdicts.jsonl"
    path.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def fitted(plan: dict, profile: str, engines: list[str] | None) -> tuple[dict, int | None]:
    """The plan with the other pairs' repetitions lowered until the profile's limit holds (None: unchanged)."""
    if estimate(plan, profile, engines)["within"]:
        return plan, None
    for reps in range(plan["profiles"][profile]["repetitions"] - 1, 0, -1):
        lower = _with_repetitions(plan, profile, reps)
        if estimate(lower, profile, engines)["within"]:
            return lower, reps
    return plan, None


def available_engines(plan: dict, vllm_model: str) -> tuple[list[str], dict[str, dict], list[str]]:
    """(the plan's engines this computer can run, every engine's model / detail / why not, the lines saying so)."""
    import runtime_rig

    found = runtime_rig.discover(vllm_model)
    lines = [f"  {engine:<9} {'ok' if not row['why_not'] else 'LEFT OUT'}: {row['model'] or '-'} ({row['detail']})"
             + (f": {row['why_not']}" if row["why_not"] else "") for engine, row in found.items()]
    return [e for e in plan["engines"] if not found.get(e, {}).get("why_not")], found, lines


def pause_while_busy(rig: Any, log: Callable[[str], None] = print, sleep: Callable[[float], None] = time.sleep,
                     busy: Callable[[], str] | None = None) -> Callable[[], bool]:
    """Before a repetition: while the owner pauses the trials or chats on CarlEgid, the engines are unloaded and the
    campaign waits (no time limit). True when it waited."""
    if busy is None:
        sys.path.insert(0, str(ROOT / "scripts" / "trials"))
        from supervise import gpu_busy_reason as busy

    def check() -> bool:
        reason, waited = busy(), False
        while reason:
            if not waited:
                log(f"paused: {reason} (the campaign's engines unloaded meanwhile)")
                rig.unload_all()
                waited = True
            sleep(15)
            reason = busy()
        if waited:
            log("going on")
        return waited
    return check


def write_facts(path: Path, row: dict, engines: list[str], reps: int | None) -> None:
    text = (f"{SWITCH}: {row['verdict']} ({row['reason'][:200]}); engines {', '.join(engines)}"
            + (f"; the other pairs x{reps} to fit the limit" if reps else ""))
    path.parent.mkdir(parents=True, exist_ok=True)
    status = "not_measured" if row["verdict"] == "not_measured" else "passed"     # trial_summary's statuses
    path.write_text(json.dumps({"status": status, "numbers": {"verdict": row["verdict"], "engines": engines},
                                "text": text}, indent=1), encoding="utf-8")


def run_live(args, plan: dict, engines: list[str], models: dict[str, str], reps: int | None) -> int:
    """RT-10 on the real rig (GPU: the owner's go): checkpointed, pausable, the rig closed whatever happens."""
    import signal

    import owner_pause as op
    import runtime_rig

    out = args.out or ROOT / "data" / "trials" / f"{time.strftime('%Y-%m-%d')}-rt10"
    os.environ.setdefault(op.RUN_ENV, str(out))          # the marker every process of the run carries
    os.environ.setdefault(op.LANE_ENV, "gpu")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    rig = runtime_rig.StagingRig(out, engines, models, args.vllm_model)
    log_path = out / TRIAL / "campaign.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    def log(text: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} {text}"
        print(line, flush=True)
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    log(f"RT-10 {args.profile}: engines {', '.join(engines)}" + (f", the other pairs x{reps}" if reps else ""))
    try:
        campaign = run_campaign(rig, plan, args.profile, engines, log=log,
                                checkpoint=args.checkpoint or out / TRIAL / "checkpoint.json",
                                pause=pause_while_busy(rig, log))
    finally:
        rig.close()
    row = verdict(campaign, plan, args.profile, engines)
    if reps:
        row["evidence"]["fitted_repetitions"] = reps
    write_results(out, campaign, row)
    (out / TRIAL / "summary.json").write_text(json.dumps(summary(campaign), indent=1), encoding="utf-8")
    if args.facts:
        write_facts(args.facts, row, engines, reps)
    log(f"{SWITCH}: {row['verdict']}: {row['reason']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--profile", default="reduced", choices=("reduced", "full"))
    parser.add_argument("--engines", default="", help="comma-separated subset of the plan's engines (default: the "
                                                      "ones this computer can run)")
    parser.add_argument("--dry-run", action="store_true", help="list pairs x checks and the time budget (default)")
    parser.add_argument("--run", action="store_true", help="RT-10: run on the staging copy (GPU, the owner's go)")
    parser.add_argument("--fit", action="store_true", help="lower the other pairs' repetitions to fit the limit")
    parser.add_argument("--vllm-model", default="", help="vLLM's Hugging Face folder (none in ~/00_MODELLI_LLM fits)")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--facts", type=Path, default=None, help="the trials runner's facts file")
    parser.add_argument("--checkpoint", type=Path, default=None,
                        help="default OUT/rt10-runtime-campaign/checkpoint.json")
    parser.add_argument("--plain", action="store_true", help="the dry run without looking at this computer")
    args = parser.parse_args(argv)
    plan = load_plan()
    engines = [e for e in args.engines.split(",") if e] or None
    unknown = set(engines or []) - set(plan["engines"])
    if unknown:
        parser.error(f"not in the plan: {', '.join(sorted(unknown))}")
    found, lines = {}, []
    if not args.plain or args.run:
        here, found, lines = available_engines(plan, args.vllm_model)
        missing = [e for e in engines or [] if e not in here]
        if missing and args.run:
            parser.error(f"not runnable here: {', '.join(missing)} (the dry run says why)")
        engines = engines or here
    if len(engines or plan["engines"]) < 2:
        parser.error("fewer than two engines: nothing to switch between")
    reps = None
    if args.fit:
        plan, reps = fitted(plan, args.profile, engines)
    if not args.run:
        if lines:
            print("Engines and models on this computer (nothing downloaded):\n" + "\n".join(lines))
        print(dry_run(plan, args.profile, engines) + (f"\n--fit: the other pairs x{reps}" if reps else ""))
        return 0
    return run_live(args, plan, engines, {e: found[e]["model"] for e in engines}, reps)


if __name__ == "__main__":
    sys.exit(main())
