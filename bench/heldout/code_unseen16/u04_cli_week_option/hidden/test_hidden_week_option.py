import os
import subprocess
import sys
from pathlib import Path

import pytest

from worklog.cli import main

ROOT = Path(__file__).resolve().parents[1]
LOG = """# weeks around March 2026
2026-03-01,old,600
2026-03-02,website,90
2026-03-04,api,45
2026-03-08,website,30
2026-03-09,next,15
2025-12-29,turn,60
2026-01-04,turn,30
"""


def write_log(tmp_path):
    log = tmp_path / "log.txt"
    log.write_text(LOG, encoding="utf-8")
    return log


def test_week_monday_to_sunday(tmp_path, capsys):
    assert main(["report", str(write_log(tmp_path)), "--week", "2026-W10"]) == 0
    assert capsys.readouterr().out == (
        "project    hours  entries\n"
        "website     2.00        2\n"
        "api         0.75        1\n"
        "total       2.75\n")


def test_week_across_new_year(tmp_path, capsys):
    assert main(["report", str(write_log(tmp_path)), "--week", "2026-W01"]) == 0
    assert capsys.readouterr().out == "project    hours  entries\nturn        1.50        2\ntotal       1.50\n"


def run(tmp_path, *extra):
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    return subprocess.run([sys.executable, "-m", "worklog", "report", str(write_log(tmp_path)), *extra], cwd=tmp_path,
                          env=env, capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("extra", [["--week", "2026-10"], ["--week", "W10"], ["--week", "2026-W54"],
                                   ["--week", "2026-W00"], ["--week", "2026-W10", "--since", "2026-03-01"],
                                   ["--until", "2026-03-31", "--week", "2026-W10"]])
def test_usage_errors(tmp_path, extra):
    result = run(tmp_path, *extra)
    assert result.returncode == 2, (result.stdout, result.stderr)
    assert result.stdout == ""
