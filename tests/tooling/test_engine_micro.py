"""bench/engine_micro (I217 M0 c): every case runs offline on the real functions and returns a positive median."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from bench.engine_micro.cases import CASES, run_all

ROOT = Path(__file__).resolve().parents[2]


def test_every_case_runs_and_is_timed():
    results = run_all(repeat=1)
    assert set(results) == set(CASES) and all(seconds > 0 for seconds in results.values())


def test_the_command_line_prints_json_and_refuses_an_unknown_case():
    done = subprocess.run([sys.executable, "-m", "bench.engine_micro", "--repeat", "1", "echo_guard_1500"], cwd=ROOT,
                          capture_output=True, text=True, check=True)
    assert list(json.loads(done.stdout.strip().splitlines()[-1])) == ["echo_guard_1500"]
    refused = subprocess.run([sys.executable, "-m", "bench.engine_micro", "nope"], cwd=ROOT, capture_output=True,
                             text=True)
    assert refused.returncode == 2 and "unknown case" in refused.stderr
