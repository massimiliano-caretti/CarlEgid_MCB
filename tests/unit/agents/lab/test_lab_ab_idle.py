"""
The evaluation lab's A/B loop and unattended idle runs (LAB-1, engine/agents/lab/ab.py, idle.py,
scripts/eval/lab_idle.py): the verdict (quality never worse on any dimension, cost apart), a switch set in the raw
configuration and in the settings, the arms on scripted cases; the idle runs OFF by default, their window and budget,
and the supervisor that stops a run at once when the chat is used. No model, no GPU.
"""

from __future__ import annotations

import asyncio
from datetime import datetime

import pytest
import yaml

from engine.agents.chat.runner import ChatRunner
from engine.agents.lab import ab, idle
from engine.agents.lab import scripted as sc
from engine.core.settings.config_files import PROJECT_ROOT
from tests.support.script_folders import add_script_folders
from tests.unit.agents.lab.lab_cases import TEXT_CASE, WRITE_CASE, recorded


def shot(answer="ok", status="finished", tool_errors=0, total_s=10.0):
    return {"answer": answer, "status": status, "tools": [], "files": [], "visual": [], "checks": [], "receipts": {},
            "problems": {"tool_errors": tool_errors}, "timings": {"first_token_s": 1.0, "total_s": total_s},
            "tokens": {"prompt": 100, "output": 10}}


def arm(**cases):
    return {case_id: {"status": "done", "after": snapshot, "seconds": 10, "errors": []}
            for case_id, snapshot in cases.items()}


# --------------------------------------------------------------------------- #
# A/B
# --------------------------------------------------------------------------- #

def test_the_verdict_never_trades_quality_and_reports_cost_apart():
    off = arm(a=shot(), b=shot(tool_errors=1), c=shot())
    better = asyncio.run(ab.compare_arms(off, arm(a=shot(), b=shot(), c=shot(total_s=20.0))))
    decided = ab.decide(better)
    assert decided["decision"] == ab.KEEP and decided["better_cases"] == ["b"]
    assert decided["cost"]["verdict"] == "worse"                         # slower on c: said, never decisive
    worse = asyncio.run(ab.compare_arms(off, arm(a=shot(), b=shot(), c=shot(status="stuck"))))
    assert ab.decide(worse)["decision"] == ab.REJECT and ab.decide(worse)["worse_cases"] == ["c"]
    same = asyncio.run(ab.compare_arms(off, off))
    assert ab.decide(same)["decision"] == ab.NO_GAIN
    missing = asyncio.run(ab.compare_arms(off, arm(a=shot(), b=shot())))
    assert ab.decide(missing)["decision"] == ab.INCONCLUSIVE and ab.decide(missing)["not_run"] == ["c"]


def test_the_judge_decides_only_answers_code_cannot_and_sees_both_sides():
    asked = []

    async def judge(model, request, before, after):
        asked.append((before, after))
        return {"verdict": "better", "votes": []}

    rows = asyncio.run(ab.compare_arms(arm(a=shot("short"), b=shot("same")), arm(a=shot("longer answer"), b=shot("same")),
                                       judge))
    assert asked == [("short", "longer answer")] and ab.decide(rows)["decision"] == ab.KEEP


def test_a_switch_is_an_existing_key_of_the_raw_config_or_of_the_settings(isolated_settings):
    raw = {"agent": {"max_steps": 15}}
    ab.set_dotted(raw, "agent.max_steps", ab.parse_value("30"))
    assert raw["agent"]["max_steps"] == 30
    with pytest.raises(KeyError):
        ab.set_dotted(raw, "agent.no_such_key", True)
    ab.set_dotted(isolated_settings, "lab.idle_max_minutes", 5)
    assert isolated_settings.lab.idle_max_minutes == 5
    assert ab.parse_value("true") is True and ab.parse_value("qwen3.5:9b") == "qwen3.5:9b"
    assert ab.seeded({"source": {"options": {"seed": 7}}})["options"]["seed"] == 7
    assert ab.seeded({"source": {}})["options"]["seed"] == ab.DEFAULT_SEED


def test_two_arms_on_scripted_cases_give_a_verdict_file(services):
    cases = [{**c, "kind": sc.KIND_SCRIPTED} for c in recorded(services, TEXT_CASE, WRITE_CASE)]
    runner = ChatRunner(services)
    off = asyncio.run(ab.run_arm(services, runner, cases))
    on = asyncio.run(ab.run_arm(services, runner, cases))
    rows = asyncio.run(ab.compare_arms(off, on))
    verdict = ab.verdict_record("agent.max_steps", 15, 30, rows, started_at="now", seed=42, live=False)
    assert verdict["decision"] == ab.NO_GAIN and len(verdict["cases"]) == 2 and verdict["switch"] == "agent.max_steps"
    from engine.agents.lab.lab_files import LabFiles

    files = LabFiles(services.settings.paths.data_dir, None)
    files.write_verdict(verdict)
    assert files.verdicts()[0]["id"] == verdict["id"]


# --------------------------------------------------------------------------- #
# Idle runs
# --------------------------------------------------------------------------- #

def test_idle_runs_are_off_by_default_and_nothing_starts(isolated_settings):
    versioned = yaml.safe_load((PROJECT_ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    assert versioned["lab"]["idle_runs"] is False
    policy = idle.IdlePolicy.of(isolated_settings)
    assert policy.enabled is False
    decision = idle.decide(policy, datetime(2026, 12, 18, 2, 0), [], chats=[], paused=False, load=0.0, cpus=8)
    assert decision == {"ok": False, "reason": idle.OFF, "night": None, "budget_s": 0}


def test_the_idle_window_the_budget_and_the_idle_checks():
    on = idle.IdlePolicy(enabled=True, window="23:00-05:00", max_minutes=60, max_load_per_cpu=0.5)
    night = datetime(2026, 12, 19, 2, 0)
    assert idle.in_window("23:00-05:00", night) and not idle.in_window("23:00-05:00", datetime(2026, 12, 19, 12, 0))
    assert idle.night_of("23:00-05:00", night) == "2026-12-18" == idle.night_of("23:00-05:00", datetime(2026, 12, 18, 23, 30))
    check = lambda **kw: idle.decide(on, kw.pop("now", night), kw.pop("lines", []), **{  # noqa: E731
        "chats": [], "paused": False, "load": 1.0, "cpus": 8, **kw})
    assert check()["ok"] and check()["budget_s"] == 3600
    assert check(now=datetime(2026, 12, 19, 12, 0))["reason"] == idle.OUTSIDE
    assert check(lines=[{"night": "2026-12-18", "seconds": 3500}])["reason"] == idle.SPENT
    assert check(lines=[{"night": "2026-12-17", "seconds": 3500}])["ok"]            # another night's time
    assert check(chats=["c1"])["reason"] == idle.CHAT
    assert check(paused=True)["reason"] == idle.PAUSED
    assert check(load=6.0)["reason"] == idle.BUSY


class FakeRun:
    """A child process that runs until stopped (or ends after `ends_after` polls)."""

    def __init__(self, ends_after=None):
        self.polls, self.stopped, self.ends_after = 0, False, ends_after

    def poll(self):
        self.polls += 1
        return 0 if self.ends_after is not None and self.polls > self.ends_after else None

    def stop(self):
        self.stopped = True


def test_the_supervisor_stops_the_run_at_once_when_the_chat_is_used():
    run, looks = FakeRun(), iter(["", "", idle.CHAT])
    clock = iter(range(100)).__next__
    outcome = idle.supervise(run.poll, run.stop, lambda: next(looks), 3600, clock=clock, sleep=lambda s: None)
    assert run.stopped and outcome["outcome"] == idle.STOPPED_CHAT and run.polls == 3
    paused = FakeRun()
    assert idle.supervise(paused.poll, paused.stop, lambda: idle.PAUSED, 3600, clock=clock,
                          sleep=lambda s: None)["outcome"] == idle.STOPPED_PAUSE
    budget = FakeRun()
    ticks = iter([0, 10, 70, 70]).__next__
    assert idle.supervise(budget.poll, budget.stop, lambda: "", 60, clock=ticks, sleep=lambda s: None)["outcome"] == \
        idle.STOPPED_BUDGET and budget.stopped
    done = FakeRun(ends_after=2)
    result = idle.supervise(done.poll, done.stop, lambda: "", 3600, clock=clock, sleep=lambda s: None)
    assert result["outcome"] == idle.DONE and result["exit_code"] == 0 and not done.stopped


def test_the_idle_script_starts_nothing_while_the_switch_is_off(isolated_settings, monkeypatch, capsys):
    add_script_folders("eval")
    import lab_idle as script

    def refused(*args, **kwargs):
        raise AssertionError("an idle run started with the switch off")

    monkeypatch.setattr(script.subprocess, "Popen", refused)
    monkeypatch.setattr(script.guard, "live_chats", refused)              # off: the live engine is not even asked
    assert script.main([]) == 0
    assert "not started: off" in capsys.readouterr().out
