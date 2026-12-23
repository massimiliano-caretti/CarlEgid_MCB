"""
RT-10a: the runtime campaign harness (scripts/bench/runtime_campaign.py) on fake engines, no GPU, no process started.
Each check's failure path makes the coordinator's verdict keep_off with that check named; all good gives adopt; a
short run gives not_measured; a baseline that cannot reach an engine gives "not measured: harness/engine unavailable"
(never keep_off: the night of 2026-12-23); the dry run lists pairs x checks and the time budget. The real rig's
readiness, its canonical engine names and its third party in RAM are checked on a fake engine client.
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

    def ensure_ready(self, engine: str) -> Call:
        missing = self.faults.get("not_ready", {}).get("on" if self.on else "off", ())
        return Call(False, 1.0, f"{engine} did not start") if engine in missing else Call(True, 2.0)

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


def test_every_verdict_is_decided_by_the_trials_rule():
    for faults in ({}, {"cuts_answer": True}, {"slow": True}):
        row = run(**faults)
        assert row["reason"].startswith("LAB-2c rule"), row["reason"]


def test_an_engine_the_baseline_cannot_start_stops_the_campaign_and_is_not_measured():
    plan, said = small_plan(), []
    rig = FakeRig(not_ready={"off": ("llamacpp",)})
    campaign = campaign_module.run_campaign(rig, plan, "reduced", ENGINES, wait=lambda s: None, log=said.append)
    assert {o.mode for o in campaign.outcomes} == {"off"}                       # the on mode never ran
    assert [o.check for o in campaign.outcomes] == ["engine_ready", "engine_ready"]
    row = campaign_module.verdict(campaign, plan, "reduced", ENGINES)
    assert row["verdict"] == "not_measured", row["reason"]
    assert "not measured: harness/engine unavailable" in row["reason"] and "llamacpp" in row["reason"]
    assert any("NOT READY" in line for line in said)


def test_an_engine_that_met_another_programs_model_gets_one_more_try_after_the_wait():
    """2026-12-23 11:55: Strata could not start because another session's model filled the VRAM, and the campaign
    ended. Now every engine waits like a repetition first, and a failed start is tried once more after the wait."""
    class Crowded(FakeRig):
        tries = 0

        def ensure_ready(self, engine):
            if engine == "llamacpp" and not self.on:
                Crowded.tries += 1
                if Crowded.tries == 1:
                    return Call(False, 1.0, "fatal GPU error (CUDA error 2, allocating 4 MiB)")
            return super().ensure_ready(engine)

    plan, said, waits = small_plan(), [], []
    campaign = campaign_module.run_campaign(Crowded(), plan, "reduced", ENGINES, wait=lambda s: None,
                                            log=said.append, pause=lambda: waits.append(1) or False)
    assert {o.mode for o in campaign.outcomes} == {"off", "on"} and Crowded.tries == 2
    assert any("once more after unloading" in line for line in said)
    assert len(waits) >= 2 * len(ENGINES) + 1                   # before every engine of both modes, and the retry


def test_a_baseline_that_never_switches_to_an_engine_is_never_keep_off():
    """The night of 2026-12-23: the OFF arm never reached vLLM or Strata (0/18), the ON arm failed its hard checks
    for the same reason, and keep_off came out. Now the baseline gate says not measured."""
    class Unreachable(FakeRig):
        def switch(self, engine, model, timeout):
            if engine == "llamacpp" and model == "llamacpp-model":
                return Call(False, 0.3, "The remote endpoint llamacpp cannot be reached: ConnectError")
            return super().switch(engine, model, timeout)

    plan = small_plan()
    rig = Unreachable(cuts_answer=True, orphan=True)
    campaign = campaign_module.run_campaign(rig, plan, "reduced", ENGINES, wait=lambda s: None, log=lambda _: None)
    row = campaign_module.verdict(campaign, plan, "reduced", ENGINES)
    assert row["verdict"] == "not_measured", row["reason"]
    assert "switch to llamacpp: 0/" in row["reason"] and "harness/engine unavailable" in row["reason"]


def test_an_engine_only_the_coordinator_cannot_start_is_measured_not_excused():
    plan = small_plan()
    rig = FakeRig(not_ready={"on": ("llamacpp",)})
    campaign = campaign_module.run_campaign(rig, plan, "reduced", ENGINES, wait=lambda s: None, log=lambda _: None)
    assert {o.mode for o in campaign.outcomes} == {"off", "on"}
    row = campaign_module.verdict(campaign, plan, "reduced", ENGINES)
    assert row["verdict"] == "adopt" and row["evidence"]["summary"]["modes"]["on"]["checks"]["engine_ready"] == \
        {"passed": 1, "total": 2}                       # recorded; the switches themselves decide


def test_the_facts_never_say_passed_for_a_campaign_that_measured_nothing(tmp_path):
    row = {"verdict": "not_measured", "reason": "LAB-2c rule (the baseline gate): not measured: ..."}
    campaign_module.write_facts(tmp_path / "f.json", row, ENGINES, None)
    assert json.loads((tmp_path / "f.json").read_text())["status"] == "not_measured"
    campaign_module.write_facts(tmp_path / "g.json", {**row, "verdict": "keep_off"}, ENGINES, 3)
    assert json.loads((tmp_path / "g.json").read_text())["status"] == "passed"


def test_newcombe_upper_bound():
    assert campaign_module.newcombe_upper(30, 30, 30, 30) == pytest.approx(0.0827, abs=0.001)   # equal, n=30
    assert campaign_module.newcombe_upper(12, 24, 12, 24) == pytest.approx(0.2251, abs=0.001)
    assert campaign_module.newcombe_upper(100, 100, 100, 100) < 0.05
    assert campaign_module.newcombe_upper(20, 20, 10, 20) > 0.3


def test_the_dry_run_lists_pairs_checks_and_budget(capsys):
    assert campaign_module.main(["--dry-run", "--plain", "--engines", "ollama,llamacpp"]) == 0
    shown = capsys.readouterr().out
    assert "ollama -> llamacpp: x30" in shown and "llamacpp -> ollama: x30" in shown
    assert "hang, load_error" in shown and "third_party, orphans" in shown and "within" in shown
    assert "wall time with the readiness checks" in shown
    assert campaign_module.main(["--dry-run", "--plain"]) == 0
    shown = capsys.readouterr().out
    assert "20 directed pairs" in shown and "OVER" in shown and "to fit" in shown       # five engines: not in 2 h
    with pytest.raises(SystemExit):
        campaign_module.main(["--dry-run", "--engines", "nonexistent"])


def fake_discovery(monkeypatch, runnable: set[str]) -> None:
    rig_module = importlib.import_module("runtime_rig")
    rows = {engine: {"model": f"{engine}-model", "detail": "fake", "why_not": "" if engine in runnable else "absent"}
            for engine in campaign_module.load_plan()["engines"]}
    monkeypatch.setattr(rig_module, "discover", lambda vllm_model="": rows)


def test_the_dry_run_keeps_the_engines_this_computer_can_run_and_says_why_not(monkeypatch, capsys):
    fake_discovery(monkeypatch, {"llamacpp", "vllm", "strata"})
    assert campaign_module.main(["--dry-run", "--fit"]) == 0
    shown = capsys.readouterr().out
    assert "ollama    LEFT OUT" in shown and "llamacpp  ok" in shown
    assert "6 directed pairs" in shown and "--fit: the other pairs x3" in shown and "within" in shown
    fake_discovery(monkeypatch, {"strata"})
    with pytest.raises(SystemExit):                                  # one engine: nothing to switch between
        campaign_module.main(["--run"])
    with pytest.raises(SystemExit):                                  # an engine named that cannot run here
        campaign_module.main(["--run", "--engines", "strata,vllm"])


def test_fit_lowers_only_the_other_pairs_until_the_limit_holds():
    plan = campaign_module.load_plan()
    engines = ["llamacpp", "vllm", "strata"]
    assert not campaign_module.estimate(plan, "reduced", engines)["within"]
    lower, reps = campaign_module.fitted(plan, "reduced", engines)
    assert reps == 3 and campaign_module.estimate(lower, "reduced", engines)["within"]
    assert plan["profiles"]["reduced"]["repetitions"] == 5                         # the frozen plan untouched
    same, none = campaign_module.fitted(plan, "reduced", ["ollama", "llamacpp"])
    assert none is None and same is plan


class StoppingRig(FakeRig):
    """Stops (as a kill would) at the n-th switch, once."""

    def __init__(self, stop_at: int, **faults):
        super().__init__(**faults)
        self.calls, self.stop_at = 0, stop_at

    def switch(self, engine: str, model: str, timeout: float) -> Call:
        self.calls += 1
        if self.calls == self.stop_at:
            raise KeyboardInterrupt
        return super().switch(engine, model, timeout)


def test_a_stopped_campaign_goes_on_from_its_checkpoint_with_every_pair_whole(tmp_path):
    plan, checkpoint = small_plan(), tmp_path / "checkpoint.json"
    first = StoppingRig(stop_at=70)                                 # inside the off mode's second pair
    with pytest.raises(KeyboardInterrupt):
        campaign_module.run_campaign(first, plan, "reduced", ENGINES, wait=lambda s: None, log=lambda _: None,
                                     checkpoint=checkpoint)
    kept = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert kept["done"] == ["off:ollama->llamacpp"]
    assert {o["pair"] for o in kept["outcomes"] if o["check"] != "engine_ready"} == {"ollama->llamacpp"}
    again = FakeRig()
    campaign = campaign_module.run_campaign(again, plan, "reduced", ENGINES, wait=lambda s: None, log=lambda _: None,
                                            checkpoint=checkpoint)
    row = campaign_module.verdict(campaign, plan, "reduced", ENGINES)
    assert row["verdict"] == "adopt", row["reason"]
    modes = row["evidence"]["summary"]["modes"]
    assert modes["off"]["checks"]["switch"] == {"passed": 20, "total": 20}         # nothing counted twice
    assert modes["off"]["checks"]["engine_ready"] == {"passed": 2, "total": 2}    # checked again, kept once
    assert json.loads(checkpoint.read_text(encoding="utf-8"))["done"][-1] == "on:end"
    with pytest.raises(SystemExit):                                  # another profile never reads this checkpoint
        campaign_module.load_checkpoint(checkpoint, "full")


def test_a_pause_unloads_waits_and_starts_the_repetition_again_from_a():
    plan, rig = small_plan(), FakeRig()
    answers = iter(["a chat in progress", "", *([""] * 500)])
    slept, said = [], []
    pause_while_busy = importlib.import_module("runtime_rig").pause_while_busy
    pause = pause_while_busy(rig, log=said.append, sleep=slept.append, busy=lambda: next(answers))
    unloaded = []
    rig.unload_all = lambda: unloaded.append(True) or FakeRig.unload_all(rig)
    campaign = campaign_module.run_campaign(rig, plan, "reduced", ENGINES, wait=lambda s: None, log=lambda _: None,
                                            pause=pause)
    assert slept == [15] and said[0].startswith("paused: a chat in progress") and said[-1] == "going on"
    assert len(unloaded) >= 5                                        # every pair's start, plus the pause
    row = campaign_module.verdict(campaign, plan, "reduced", ENGINES)
    assert row["verdict"] == "adopt", row["reason"]


def test_an_engine_the_rig_may_not_hang_has_no_hang_check():
    plan, rig = small_plan(), FakeRig()
    rig.can_hang = lambda engine: engine != "ollama"
    campaign = campaign_module.run_campaign(rig, plan, "reduced", ENGINES, wait=lambda s: None, log=lambda _: None)
    hangs = [o for o in campaign.outcomes if o.check == "hang"]
    assert {o.pair for o in hangs} == {"ollama->llamacpp"} and len(hangs) == 2        # B = llamacpp, both modes


# --------------------------------------------------------------------------- #
# The real rig on a fake engine client (no process, no GPU)
# --------------------------------------------------------------------------- #

class FakeClient:
    """The staging copy's engine as the rig sees it: a start outcome, the stream of a turn, the inference records."""

    def __init__(self, start=None, events=None, served="llama-server"):
        self.start = start if start is not None else {"ok": True}
        self.events = events if events is not None else [{"type": "token", "text": "pronto"}, {"type": "done"}]
        self.served = served
        self.calls: list[tuple] = []

    def request(self, method, path, body=None, timeout=None):
        self.calls.append((method, path, timeout))
        if isinstance(self.start, Exception):
            raise self.start
        return self.start

    def create_conversation(self, model):
        return {"id": "c1"}

    def stream_chat(self, body):
        yield from self.events

    def get(self, path):
        return {"inference": {"records": [{"model": "m", "engine": self.served}]}}

    def stop(self, conversation):
        return True


def rig_with(client, engines=("llamacpp", "vllm")):
    rig_module = importlib.import_module("runtime_rig")
    rig = rig_module.StagingRig(Path("/nonexistent"), list(engines), {e: "m" for e in engines}, log=lambda _: None)
    rig.client = client
    return rig


def test_the_rig_reads_engine_names_canonically():
    assert rig_with(FakeClient(served="llama-server")).switch("llamacpp", "m", 5).ok
    found = rig_with(FakeClient(served="ollama")).switch("llamacpp", "m", 5)
    assert not found.ok and found.error == "served by ollama, not llamacpp"


def test_ensure_ready_starts_a_server_through_carlegids_lifecycle_and_proves_it_with_an_answer():
    client = FakeClient(start={"ok": True, "engine": "vllm", "started": True}, served="vllm")
    found = rig_with(client).ensure_ready("vllm")
    assert found.ok and client.calls == [("POST", "/api/engines/vllm/start", rig_with(client).ready_timeout_s)]
    refused = rig_with(FakeClient(start={"ok": False, "reason": "another program's model is loaded"})) \
        .ensure_ready("vllm")
    assert not refused.ok and "not started by CarlEgid: another program's model" in refused.error
    local = FakeClient()
    assert rig_with(local).ensure_ready("llamacpp").ok and local.calls == []     # llama.cpp starts at its request


def test_a_failed_turn_carries_the_copys_own_reason():
    events = [{"type": "status", "text": "vLLM not used for m (GPU not released): answering on the default path."},
              {"type": "error", "text": "The remote endpoint vllm cannot be reached: ConnectError"}, {"type": "done"}]
    found = rig_with(FakeClient(events=events)).switch("vllm", "m", 5)
    assert not found.ok and "ConnectError" in found.error and "GPU not released" in found.error


def test_the_third_party_is_loaded_in_ram_so_it_never_blocks_a_start(monkeypatch):
    rig_module = importlib.import_module("runtime_rig")
    sent = []

    def fake_ollama(path, body=None, timeout=60):
        sent.append((path, body))
        return {"models": [{"name": rig_module.THIRD_PARTY, "size_vram": 0}]} if path == "/api/ps" else {}

    monkeypatch.setattr(rig_module, "_ollama", fake_ollama)
    said = []
    rig = rig_with(FakeClient())
    rig.log = said.append
    assert rig.third_party_load() == rig_module.THIRD_PARTY
    embed = [body for path, body in sent if path == "/api/embed"]
    assert embed and embed[0]["options"] == {"num_gpu": 0} and not said


def test_the_engines_ports_are_free_ones_chosen_once_never_fixed(monkeypatch):
    """2026-12-23 12:36: another application's server held 8800-8802, and vLLM and Strata could not start."""
    rig = importlib.import_module("runtime_rig")
    monkeypatch.setattr(rig, "_PORTS", {})
    taken = {8810, 8812}
    ports = rig.engine_ports(free=lambda port: port not in taken)
    assert ports == {"colibri": 8811, "vllm": 8813, "strata": 8814}
    assert rig.engine_ports(free=lambda port: False) == ports                    # once per run: both modes alike
    assert not set(ports.values()) & set(range(8770, 8800))
    sets = rig.settings_for(["vllm", "strata"], on=False, vllm_model="/m")
    assert "remote_models.vllm.url=http://127.0.0.1:8813/v1" in sets
    assert "remote_models.strata.url=http://127.0.0.1:8814/v1" in sets


def test_another_programs_model_left_in_the_card_is_unloaded_never_the_campaigns_own(monkeypatch, tmp_path):
    """2026-12-23 13:09: another app's qwen3.5:9b stayed in the card after it stopped asking: Strata could not start."""
    rig_module = importlib.import_module("runtime_rig")
    calls = []

    def ollama(path, body=None, timeout=60):
        calls.append((path, body))
        return {"models": [{"name": "qwen3.5:9b", "size_vram": 6 << 30}, {"name": rig_module.THIRD_PARTY,
                "size_vram": 0}, {"name": rig_module.OLLAMA_MODEL, "size_vram": 3 << 30}]} if path == "/api/ps" else {}
    monkeypatch.setattr(rig_module, "_ollama", ollama)
    said = []
    rig = rig_module.StagingRig(tmp_path, ["llamacpp", "ollama"], {}, log=said.append)
    assert rig.free_foreign_vram() == ["qwen3.5:9b"]                           # the campaign's own ollama model stays
    assert ("/api/generate", {"model": "qwen3.5:9b", "keep_alive": 0}) in calls
    assert said == ["another program's model unloaded from the card: qwen3.5:9b"]
    freed = []
    rig.free_foreign_vram = lambda: freed.append(1) or []
    check = rig_module.pause_while_busy(rig, log=lambda _: None, sleep=lambda s: None, busy=lambda: "")
    assert check() is False and freed == [1]                                    # before every repetition and start
