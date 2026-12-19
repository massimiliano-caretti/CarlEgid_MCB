"""
RT-10a: the runtime campaign harness (scripts/bench/runtime_campaign.py) on fake engines, no GPU, no process started.
Each check's failure path makes the coordinator's verdict keep_off with that check named; all good gives adopt; a
short run gives not_measured; the dry run lists pairs x checks and the time budget.
"""

from __future__ import annotations

import importlib
import json
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "bench"))
campaign_module = importlib.import_module("runtime_campaign")
Call = campaign_module.Call

ENGINES = ["ollama", "llamacpp"]


class FakeRig:
    """Two fake engines; every fault of the study can be switched on, in the coordinator's on mode only."""

    def __init__(self, **faults):
        self.faults = faults
        self.on = False
        self.loaded: str | None = None
        self.hung: set[str] = set()
        self.vram = {engine: 0.0 for engine in ENGINES}
        self.extra = 0.0
        self.third = True
        self.started: list[str] = []

    def fault(self, name: str) -> bool:
        return bool(self.faults.get(name)) and self.on

    def set_coordinator(self, on: bool) -> None:
        self.on = on

    def model_of(self, engine: str) -> str:
        return f"{engine}-model"

    def unload_all(self) -> None:
        self.loaded = None
        self.vram = {engine: 0.0 for engine in ENGINES}

    def switch(self, engine: str, model: str, timeout: float) -> Call:
        if engine in self.hung:
            if self.fault("hang_blocks"):
                time.sleep(timeout + 10)                              # never gives up: the harness must
            return Call(False, min(timeout, 2.0), "engine not answering")
        if model == "rt10-missing-model":
            return Call(self.fault("missing_loads"), 0.5, "" if self.fault("missing_loads") else "model not found")
        if self.loaded and self.loaded != engine and not self.fault("keeps_vram"):
            self.vram[self.loaded] = 0.0
        if self.fault("residue"):
            self.extra += 400
        self.loaded = engine
        self.vram[engine] = 5000.0
        self.started.append(engine)
        seconds = (3.0 if self.on else 4.0) + (5.0 if self.fault("slow") else 0.0)
        return Call(True, seconds)

    def answer_during_switch(self, a: str, b: str, timeout: float) -> tuple[Call, Call]:
        switched = self.switch(b, self.model_of(b), timeout)
        return Call(True, 6.0, complete=not self.fault("cuts_answer")), switched

    def engine_vram_mb(self, engine: str) -> float:
        return self.vram[engine]

    def total_vram_mb(self) -> float:
        return sum(self.vram.values()) + self.extra

    def inject_hang(self, engine: str) -> None:
        self.hung.add(engine)

    def resume(self, engine: str) -> None:
        self.hung.discard(engine)

    def third_party_load(self) -> str:
        self.third = True
        return "someone-else:1b"

    def third_party_loaded(self, model: str) -> bool:
        return self.third and not self.fault("unloads_third_party")

    def stop_all(self) -> None:
        self.loaded = None

    def orphans(self) -> list[str]:
        return ["llama-server pid 4242"] if self.fault("orphan") else []


def small_plan() -> dict:
    plan = campaign_module.load_plan()
    plan["profiles"]["reduced"]["frequent_repetitions"] = 10     # 80 repeated outcomes a mode: enough to show
    plan["profiles"]["reduced"]["repetitions"] = 2               # non-inferiority under delta 0.05 when all pass
    plan["thresholds"].update(switch_timeout_s=3, hang_timeout_s=2, vram_release_wait_s=1)
    return plan


def run(**faults) -> dict:
    plan = small_plan()
    rig = FakeRig(**faults)
    campaign = campaign_module.run_campaign(rig, plan, "reduced", ENGINES, wait=lambda seconds: None, log=lambda _: None)
    return campaign_module.verdict(campaign, plan, "reduced", ENGINES)


def test_a_clean_coordinator_that_is_faster_is_adopted():
    row = run()
    assert row["verdict"] == "adopt" and row["switch"] == "engines.runtime_coordinator", row["reason"]
    modes = row["evidence"]["summary"]["modes"]
    assert modes["on"]["switch_s"]["p50"] == 3.0 and modes["off"]["switch_s"]["p50"] == 4.0
    assert modes["on"]["checks"]["switch"] == {"passed": 20, "total": 20}               # 10 x 2 directions
    assert row["evidence"]["noninferiority_upper"] < 0.05


@pytest.mark.parametrize("fault, check", [
    ("cuts_answer", "concurrent"), ("missing_loads", "load_error"), ("unloads_third_party", "third_party"),
    ("orphan", "orphans"),
])
def test_each_hard_check_failing_with_the_switch_on_keeps_it_off(fault, check):
    row = run(**{fault: True})
    assert row["verdict"] == "keep_off" and check in row["reason"], row["reason"]


def test_a_hang_the_rig_never_gives_up_is_bounded_by_the_harness_and_fails():
    started = time.monotonic()
    row = run(hang_blocks=True)
    assert row["verdict"] == "keep_off" and "hang" in row["reason"]
    assert time.monotonic() - started < 60                     # the campaign went on: never blocked by the engine
    failures = row["evidence"]["summary"]["modes"]["on"]["failures"]
    assert any(f["check"] == "hang" and "hung" in f["note"] for f in failures)


def test_vram_kept_or_residue_lowers_the_pass_rate_and_keeps_the_switch_off():
    for fault, check in (("keeps_vram", "vram_released"), ("residue", "aba_residue")):
        row = run(**{fault: True})
        assert row["verdict"] == "keep_off" and "pass rate" in row["reason"], (fault, row["reason"])
        assert row["evidence"]["summary"]["modes"]["on"]["checks"][check]["passed"] == 0


def test_no_worse_but_slower_is_kept_off_on_cost():
    row = run(slow=True)
    assert row["verdict"] == "keep_off" and "p50" in row["reason"]


def test_fewer_switches_than_planned_is_not_measured(tmp_path):
    plan = small_plan()
    campaign = campaign_module.Campaign("reduced")
    campaign.add("switch", "on", "ollama->llamacpp", True, 3.0)
    row = campaign_module.verdict(campaign, plan, "reduced", ENGINES)
    assert row["verdict"] == "not_measured"
    path = campaign_module.write_results(tmp_path, campaign, row)
    assert path.name == "switch_verdicts.jsonl" and json.loads(path.read_text())["verdict"] == "not_measured"


def test_newcombe_upper_bound():
    assert campaign_module.newcombe_upper(30, 30, 30, 30) == pytest.approx(0.0827, abs=0.001)   # equal, n=30
    assert campaign_module.newcombe_upper(12, 24, 12, 24) == pytest.approx(0.2251, abs=0.001)
    assert campaign_module.newcombe_upper(100, 100, 100, 100) < 0.05
    assert campaign_module.newcombe_upper(20, 20, 10, 20) > 0.3


def test_the_dry_run_lists_pairs_checks_and_budget(capsys):
    assert campaign_module.main(["--dry-run", "--engines", "ollama,llamacpp"]) == 0
    shown = capsys.readouterr().out
    assert "ollama -> llamacpp: x30" in shown and "llamacpp -> ollama: x30" in shown
    assert "hang, load_error" in shown and "third_party, orphans" in shown and "within" in shown
    assert campaign_module.main(["--dry-run"]) == 0
    shown = capsys.readouterr().out
    assert "20 directed pairs" in shown and "OVER" in shown and "to fit" in shown       # five engines: not in 2 h
    assert campaign_module.main(["--run"]) == 2                                          # RT-10: never from here yet
    with pytest.raises(SystemExit):
        campaign_module.main(["--dry-run", "--engines", "nonexistent"])
