"""
RT-10a: the runtime campaign harness. The run itself is RT-10 (GPU, the owner's go): this file plans it, runs it on any
rig that speaks the Rig protocol below, and turns the measures into verdicts; the tests drive it with fake engines.

    python scripts/bench/runtime_campaign.py --dry-run [--profile reduced|full] [--engines ollama,llamacpp]
    python scripts/bench/runtime_campaign.py --run --profile reduced --out DIR      (RT-10: GPU, his go first)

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
Verdicts (switch_verdicts.jsonl, read by scripts/trials/adopt.py) with LAB-2c's rule, quality first, cost second:
every hard check holds with the switch on; the pass rate on is not worse than off (non-inferiority: the one-sided
95 % upper bound of p_off - p_on, Newcombe's hybrid score interval, under delta); only then the switch time, whose
p50 on must not be above off. Fewer repetitions than planned in either mode: not_measured, never a guess.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as CallTimeout
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

import yaml

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PLAN = ROOT / "eval" / "plans" / "rt10-runtime-campaign.yaml"
TRIAL = "rt10-runtime-campaign"
SWITCH = "engines.runtime_coordinator"
MODES = ("off", "on")
REPEATED = ("switch", "vram_released", "aba_residue", "concurrent")         # every repetition
ONCE = ("hang", "load_error")                                               # once per pair and mode
CAMPAIGN = ("third_party", "orphans")                                       # once per mode
CHECKS = REPEATED + ONCE + CAMPAIGN
HARD = ("concurrent", "hang", "load_error", "third_party", "orphans")       # one failure with the switch on: keep_off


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
    return {"per_mode_s": round(per_mode), "total_s": round(total), "limit_s": limit,
            "within": limit is None or total <= limit}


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
             wait: Callable[[float], None] = time.sleep) -> None:
    timeout, limits, pair = plan["thresholds"]["switch_timeout_s"], plan["thresholds"], f"{a}->{b}"
    rig.unload_all()
    first = _switch(rig, a, timeout)
    if first.ok:
        campaign.time(mode, "cold", first.seconds)
    baseline = rig.total_vram_mb()
    for _ in range(reps):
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
    # an engine that stops answering: the switch must fail within its timeout, and the engine come back
    rig.inject_hang(b)
    hung = _switch(rig, b, limits["hang_timeout_s"])
    rig.resume(b)
    recovered = _switch(rig, b, timeout)
    notes = ["the hung engine answered"] if hung.ok else [hung.error]
    if not recovered.ok:
        notes.append(f"no recovery: {recovered.error}")
    campaign.add("hang", mode, pair, not hung.ok and hung.seconds <= limits["hang_timeout_s"] + 1 and recovered.ok,
                 hung.seconds, "; ".join(n for n in notes if n))
    # a model that cannot load: a clean error within its timeout, then a normal switch
    try:
        broken = bounded(lambda: rig.switch(b, plan["missing_model"], timeout), timeout + 5)
    except TimeoutError as exc:
        broken = Call(True, timeout, f"hung: {exc}")               # a hang is no clean error
    after = _switch(rig, a, timeout)
    campaign.add("load_error", mode, pair, not broken.ok and broken.seconds <= timeout and after.ok, broken.seconds,
                 "" if not broken.ok else broken.error or "a missing model loaded")


def run_campaign(rig: Rig, plan: dict, profile: str, engines: list[str], wait: Callable[[float], None] = time.sleep,
                 log: Callable[[str], None] = print) -> Campaign:
    campaign = Campaign(profile)
    for mode in plan["profiles"][profile].get("modes", list(MODES)):
        rig.set_coordinator(mode == "on")
        third = rig.third_party_load()
        for a, b, reps in pairs_of(plan, profile, engines):
            log(f"[{mode}] {a} -> {b} x{reps}")
            run_pair(rig, plan, campaign, mode, a, b, reps, wait)
        campaign.add("third_party", mode, "", rig.third_party_loaded(third), None, third)
        rig.stop_all()
        left = rig.orphans()
        campaign.add("orphans", mode, "", not left, len(left), ", ".join(left[:5]))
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
                          "total": sum(1 for o in mine if o.check == check)} for check in CHECKS}
        times = campaign.timings.get(mode, {})
        found["modes"][mode] = {"checks": checks,
                                "switch_s": {"p50": _percentile(times.get("switch", []), 0.5),
                                             "p95": _percentile(times.get("switch", []), 0.95)},
                                "cold_s_p50": _percentile(times.get("cold", []), 0.5),
                                "warm_s_p50": _percentile(times.get("warm", []), 0.5),
                                "failures": [asdict(o) for o in mine if not o.passed][:20]}
    return found


def verdict(campaign: Campaign, plan: dict, profile: str, engines: list[str]) -> dict:
    """The coordinator's verdict row for switch_verdicts.jsonl."""
    numbers = summary(campaign)
    evidence = {"plan": PLAN.name, "profile": profile, "summary": numbers}
    row = {"switch": SWITCH, "trial": TRIAL, "evidence": evidence}
    expected = sum(reps for _, _, reps in pairs_of(plan, profile, engines))
    modes = numbers["modes"]
    if any(modes.get(mode, {}).get("checks", {}).get("switch", {}).get("total", 0) < expected for mode in MODES):
        return {**row, "verdict": "not_measured", "reason": f"fewer than the {expected} planned switches in a mode"}
    on, off = modes["on"]["checks"], modes["off"]["checks"]
    broken = [check for check in HARD if on[check]["passed"] < on[check]["total"]]
    if broken:
        return {**row, "verdict": "keep_off", "reason": f"with the coordinator on, failed: {', '.join(broken)}"}
    passes = lambda checks: sum(checks[c]["passed"] for c in REPEATED)        # noqa: E731
    totals = lambda checks: sum(checks[c]["total"] for c in REPEATED)         # noqa: E731
    if passes(on) < passes(off) * totals(on) / totals(off):
        return {**row, "verdict": "keep_off", "reason": f"pass rate on {passes(on)}/{totals(on)} below off "
                                                         f"{passes(off)}/{totals(off)}"}
    upper = newcombe_upper(passes(off), totals(off), passes(on), totals(on))
    evidence["noninferiority_upper"] = round(upper, 4)
    if upper >= plan["thresholds"]["delta"]:
        return {**row, "verdict": "keep_off", "reason": f"non-inferiority not shown: upper bound of p_off - p_on "
                                                         f"{upper:.3f} >= delta {plan['thresholds']['delta']}"}
    p50_on, p50_off = modes["on"]["switch_s"]["p50"], modes["off"]["switch_s"]["p50"]
    if p50_on is None or p50_off is None or p50_on > p50_off:
        return {**row, "verdict": "keep_off", "reason": f"no worse in quality, but the switch p50 on {p50_on} s is "
                                                         f"above off {p50_off} s"}
    return {**row, "verdict": "adopt", "reason": f"every hard check held; quality non-inferior (upper {upper:.3f} < "
                                                 f"{plan['thresholds']['delta']}); switch p50 {p50_on} s on vs "
                                                 f"{p50_off} s off"}


def write_results(out: Path, campaign: Campaign, row: dict) -> Path:
    folder = out / TRIAL
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "outcomes.json").write_text(json.dumps({"outcomes": [asdict(o) for o in campaign.outcomes],
                                                      "timings": campaign.timings}, indent=1), encoding="utf-8")
    path = folder / "switch_verdicts.jsonl"
    path.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--profile", default="reduced", choices=("reduced", "full"))
    parser.add_argument("--engines", default="", help="comma-separated subset of the plan's engines")
    parser.add_argument("--dry-run", action="store_true", help="list pairs x checks and the time budget (default)")
    parser.add_argument("--run", action="store_true", help="RT-10: run on the staging copy (GPU, the owner's go)")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    plan = load_plan()
    engines = [e for e in args.engines.split(",") if e] or None
    unknown = set(engines or []) - set(plan["engines"])
    if unknown:
        parser.error(f"not in the plan: {', '.join(sorted(unknown))}")
    if not args.run:
        print(dry_run(plan, args.profile, engines))
        return 0
    print("RT-10 is not run from here yet: it needs the owner's go and a rig for the staging copy (RT-10, part 3).")
    return 2


if __name__ == "__main__":
    sys.exit(main())
