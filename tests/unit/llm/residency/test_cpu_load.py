"""The programs that keep the processor busy, named in the slow-mode note (cpu_load.py)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.llm.residency import contention, cpu_load, slow_mode

BEFORE = {1: ("engine", 5.0), 2: ("ollama", 5.0), 3: ("julia", 10.0), 4: ("julia", 0.0), 5: ("editor", 1.0)}
AFTER = {1: ("engine", 9.0), 2: ("ollama", 9.0), 3: ("julia", 13.0), 4: ("julia", 2.0), 5: ("editor", 1.1),
         6: ("new", 50.0)}


def test_only_the_others_count_and_programs_of_one_name_together():
    load = cpu_load.between(BEFORE, AFTER, 1.0, own={1}, cores=8)
    assert round(load.busy, 1) == 5.1 and [name for name, _ in load.programs] == ["julia"]
    assert load.contended and not cpu_load.between(BEFORE, AFTER, 1.0, own={1, 3}, cores=8).contended


def test_the_reading_here_never_counts_this_process():
    load = cpu_load.read(0.05)
    assert load is None or 0 <= load.busy <= load.cores


def _handled(monkeypatch, load):
    async def diagnose(*_args, **_kwargs):
        return SimpleNamespace(vram_percent=100, programs=[])
    monkeypatch.setattr(contention, "diagnose", diagnose)
    monkeypatch.setattr(cpu_load, "read", lambda: load)
    return asyncio.run(slow_mode.handle(SimpleNamespace(ollama=None), slow_mode.SlowCall("m", 5, 30, 0.4)))


def test_the_note_names_them_only_when_they_hold_half_of_the_cores(monkeypatch):
    note, data = _handled(monkeypatch, cpu_load.CpuLoad(20, 18.8, [("julia", 12.0), ("ffmpeg", 6.0)]))
    assert "julia, ffmpeg" in str(note) and "19" in str(note) and data["cpu"]["cores"] == 20
    for quiet in (None, cpu_load.CpuLoad(20, 3.0, [("julia", 3.0)])):
        note, data = _handled(monkeypatch, quiet)
        assert "processor" not in str(note) and "cpu" not in data
