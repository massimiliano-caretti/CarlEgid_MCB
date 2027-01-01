"""
FEAT-1: the history of a run for the live charts (engine/domains/science/mlresearch/training/run_history.py): read
incrementally from a byte offset, a half-written line left for the next read, a damaged line skipped, a long first
read thinned with every evaluation kept.
"""

from __future__ import annotations

import json
import time

from engine.domains.science.mlresearch.training import run_history


def _write(folder, rows, tail=""):
    path = folder / "metrics" / "history.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("".join(json.dumps(row) + "\n" for row in rows) + tail)
    return path


def test_incremental_reads_and_a_line_still_being_written(tmp_path):
    assert run_history.read(tmp_path) == {"points": [], "next": 0}
    _write(tmp_path, [{"step": 1, "train/loss": 2.0}, {"step": 2, "train/loss": 1.5}], tail='{"step": 3, "tr')
    first = run_history.read(tmp_path)
    assert [p["step"] for p in first["points"]] == [1, 2]
    assert run_history.read(tmp_path, first["next"]) == {"points": [], "next": first["next"]}
    _write(tmp_path, [], tail='ain/loss": 1.2}\nnot json\n{"step": 4, "eval/loss": 1.4}\n')
    second = run_history.read(tmp_path, first["next"])
    assert [p["step"] for p in second["points"]] == [3, 4] and second["points"][1]["eval/loss"] == 1.4


def test_a_long_run_is_thinned_keeping_every_evaluation(tmp_path):
    rows = [{"step": step, "train/loss": 1.0 / step} for step in range(1, 10001)]
    rows += [{"step": step, "eval/loss": 0.5} for step in range(500, 10001, 500)]
    _write(tmp_path, rows)
    started = time.perf_counter()
    result = run_history.read(tmp_path)
    elapsed = time.perf_counter() - started
    points = result["points"]
    assert len(points) <= run_history.MAX_POINTS
    assert sum(1 for p in points if "eval/loss" in p) == 20
    assert points[-1]["step"] == 10000 or any(p["step"] == 10000 and "train/loss" in p for p in points)
    assert elapsed < 0.5, elapsed                              # 10,000 points read and thinned quickly
