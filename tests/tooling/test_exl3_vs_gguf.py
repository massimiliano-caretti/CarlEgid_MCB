"""
RT-11's measure offline (scripts/bench/exl3_vs_gguf.py: no server, no model, no GPU): the quality set's checks, the
pre-registered verdicts, the refusal below 6.5 GB free (after the wait), the order G1 E1 E2 G2 with TabbyAPI always
stopped (also when a request fails), the wait while the owner pauses, and the report and facts files.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench", "trials", "launch")
import exl3_vs_gguf as bench  # noqa: E402


def test_the_quality_checks_accept_the_right_answer_and_refuse_a_wrong_one():
    rules = {key: rule for key, _question, rule in bench.QUALITY}
    assert len(rules) == len(bench.QUALITY) == 16
    good = {"mul": "391", "expr": "35", "compare": "9.9", "reverse": "maerts", "py-sort": "[3, 2, 1]", "py-dict": "8",
            "json": '```json\n{"city": "Turin", "country": "Italy"}\n```', "capital": "Canberra.", "letters": "3",
            "minutes": "150", "count": "10", "is-even": "def is_even(n):\n    return n % 2 == 0", "italian": "Buongiorno",
            "symbol": "Na", "alpha": "apple, fig, pear", "series": "42"}
    bad = {"mul": "381", "compare": "9.11", "json": '{"city": "Rome", "country": "Italy"}', "capital": "Sydney",
           "symbol": "So", "alpha": "pear, fig, apple", "letters": "2", "is-even": "def is_even(n): return True"}
    assert set(good) == set(rules)
    for key, answer in good.items():
        assert bench.correct(rules[key], answer), key
        assert bench.correct(rules[key], f"<think>\nhmm\n</think>\n{answer}"), key        # a thinking block is cut
    for key, answer in bad.items():
        assert not bench.correct(rules[key], answer), key


def test_the_verdicts_are_the_pre_registered_ones():
    gguf = {"decode_tps": 40.0, "prefill_tps": 1000.0}
    assert bench.speed_verdict(gguf, {"decode_tps": 44.0, "prefill_tps": 980.0})[0] == "exl3_faster"
    assert bench.speed_verdict(gguf, {"decode_tps": 44.0, "prefill_tps": 900.0})[0] == "same_speed"   # prefill -10%
    assert bench.speed_verdict(gguf, {"decode_tps": 41.0, "prefill_tps": 2000.0})[0] == "same_speed"
    assert bench.speed_verdict(gguf, {"decode_tps": 30.0, "prefill_tps": 2000.0})[0] == "gguf_faster"
    assert bench.speed_verdict(gguf, {})[0] == "not_measured"
    rows = lambda n: [{"ok": index < n} for index in range(16)]                          # noqa: E731
    assert bench.quality_verdict(rows(14), rows(13))[0] == "equal"
    assert bench.quality_verdict(rows(14), rows(12))[0] == "worse"
    assert bench.quality_verdict(rows(14), [])[0] == "not_measured"
    assert bench.answer("exl3_faster", "equal").startswith("yes")
    assert bench.answer("exl3_faster", "worse").startswith("no")


def _args(tmp_path: Path, **fields) -> SimpleNamespace:
    return SimpleNamespace(out=tmp_path / "out", repeats=2, max_tokens=16, vram_wait_min=1.0, **fields)


class Servers:
    """Fake Ollama, TabbyAPI and nvidia-smi: what was called, in order."""

    def __init__(self, free=(7000,), held=0, exl3_fails=False):
        self.calls, self.free, self.held, self.exl3_fails, self.running = [], list(free), held, exl3_fails, False

    def free_mb(self):
        return self.free.pop(0) if len(self.free) > 1 else self.free[0]

    def start(self):
        self.calls.append("start")
        self.running = True
        return 0

    def stop(self):
        self.calls.append("stop")
        self.running = False
        return 0

    def gguf(self, messages, max_tokens):
        self.calls.append("gguf")
        return {"text": "391", "wall_s": 1.0, "decode_tps": 40.0, "prefill_tps": 1000.0}

    def exl3(self, messages, max_tokens):
        assert self.running
        self.calls.append("exl3")
        if self.exl3_fails:
            raise KeyboardInterrupt                         # a stop in the middle: TabbyAPI must still be stopped
        return {"text": "391", "wall_s": 0.8, "decode_tps": 50.0, "prefill_tps": 1100.0}

    def kwargs(self, **more):
        return {"free_mb": self.free_mb, "held_mb": lambda: self.held, "start": self.start, "stop": self.stop,
                "healthy": lambda: False, "gguf": self.gguf, "exl3": self.exl3,
                "unload": lambda: self.calls.append("unload"), "busy": lambda: "", "cool_down": lambda: {},
                "sleep": lambda _s: None, **more}


def test_below_6_5_gb_free_it_refuses_before_loading_anything(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "gpu_used_mb", lambda: 0)
    servers = Servers(free=(5000,), held=0)
    slept = []
    report = bench.measure(_args(tmp_path), log=lambda _m: None, **servers.kwargs(sleep=slept.append))
    assert report["status"] == "refused" and "5000 MB free" in report["reason"]
    assert servers.calls == [] and sum(slept) == 60.0                       # waited its minute, then refused
    held = Servers(free=(2000, 7800), held=5800)                           # the GGUF model itself holds memory: ok
    assert bench.measure(_args(tmp_path), log=lambda _m: None, **held.kwargs())["status"] == "measured"
    stays = Servers(free=(2000,), held=5800)                               # still short once the GGUF is unloaded
    report = bench.measure(_args(tmp_path), log=lambda _m: None, **stays.kwargs())
    assert "start" not in stays.calls and report["status"] == "not_measured"
    assert any(note.startswith("EXL3 not measured") for note in report["notes"])


def test_a_short_card_is_waited_for_then_measured(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "gpu_used_mb", lambda: 0)
    servers = Servers(free=(4000, 4000, 7000))
    report = bench.measure(_args(tmp_path), log=lambda _m: None, **servers.kwargs())
    assert report["status"] == "measured" and "after 1 min of waiting" in report["vram_check"]


def test_the_order_is_gguf_exl3_exl3_gguf_and_tabby_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "gpu_used_mb", lambda: 0)
    servers = Servers()
    report = bench.measure(_args(tmp_path), log=lambda _m: None, **servers.kwargs())
    assert [block["name"] for block in report["blocks"]] == ["G1", "E1", "E2", "G2"]
    first_exl3, last_exl3 = servers.calls.index("exl3"), len(servers.calls) - 1 - servers.calls[::-1].index("exl3")
    assert servers.calls.index("unload") < servers.calls.index("start") < first_exl3
    assert servers.calls.index("stop") == last_exl3 + 1 and servers.calls[-1] == "unload"
    per_block = 1 + 2 * 2                                                   # warm-up + repeats x (decode, prefill)
    assert servers.calls.count("gguf") == 2 * per_block + len(bench.QUALITY)
    assert report["speed"] == "exl3_faster" and report["quality_verdict"] == "equal"
    assert report["answer"].startswith("yes")


def test_tabby_is_stopped_even_when_the_run_is_stopped_in_its_middle(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "gpu_used_mb", lambda: 0)
    servers = Servers(exl3_fails=True)
    with pytest.raises(KeyboardInterrupt):
        bench.measure(_args(tmp_path), log=lambda _m: None, **servers.kwargs())
    assert servers.calls[-1] == "stop" and not servers.running


def test_each_request_waits_while_the_owner_pauses(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "gpu_used_mb", lambda: 0)
    answers = iter(["paused by the owner"] * 3)
    slept = []
    busy = lambda: next(answers, "")                                        # noqa: E731
    servers = Servers()
    report = bench.measure(_args(tmp_path), log=lambda _m: None, **servers.kwargs(busy=busy, sleep=slept.append))
    assert slept[:3] == [bench.PAUSE_POLL_S] * 3 and report["status"] == "measured"


def test_the_pause_is_read_from_the_run_folder(tmp_path, monkeypatch):
    import owner_pause as op

    run = tmp_path / "data" / "trials" / "2026-12-21-exl3"
    monkeypatch.setenv(op.RUN_ENV, str(run))
    assert bench.run_folder(None) == run
    op.request_pause(run)
    assert bench.busy_reason(run) == op.OWNER_REASON


def test_the_report_and_the_facts_are_written(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "gpu_used_mb", lambda: 0)
    report = bench.measure(_args(tmp_path), log=lambda _m: None, **Servers().kwargs())
    facts = tmp_path / "exl3-vs-gguf.facts.json"
    bench.write(report, tmp_path / "out", facts)
    saved = json.loads((tmp_path / "out" / "exl3-vs-gguf.json").read_text(encoding="utf-8"))
    assert saved["speed"] == "exl3_faster"
    assert "answer: yes" in (tmp_path / "out" / "exl3-vs-gguf.txt").read_text(encoding="utf-8")
    found = json.loads(facts.read_text(encoding="utf-8"))
    assert found["status"] == "passed" and found["numbers"]["quality"] == "equal"
    refused = {"status": "refused", "reason": "5000 MB free"}
    bench.write(refused, tmp_path / "out2", facts)
    assert json.loads(facts.read_text(encoding="utf-8"))["status"] == "skipped"


def test_the_plan_never_touches_the_gpu(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bench.tabby, "free_vram_mb", lambda: 7000)
    monkeypatch.setattr(bench, "ollama_model_mb", lambda: 0)
    monkeypatch.setattr(bench, "measure", lambda *a, **k: pytest.fail("measured in a dry run"))
    assert bench.main(["--dry-run", "--out", str(tmp_path / "out")]) == 0
    shown = capsys.readouterr().out
    assert "Nothing ran" in shown and "6500 MB" in shown
    assert bench.TABBY_URL.endswith(":8798") and bench.tabby.PORT not in range(8770, 8780)
