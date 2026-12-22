import os
import subprocess
import sys
from pathlib import Path

from worklog.cli import main

ROOT = Path(__file__).resolve().parents[1]


def test_table_output_unchanged(tmp_path, capsys):
    log = tmp_path / "log.txt"
    log.write_text("2026-03-02,website,90\n2026-03-03,backend-api,45\n2026-03-04,website,20\n", encoding="utf-8")
    assert main(["report", str(log), "--since", "2026-03-03", "--until", "2026-03-31"]) == 0
    assert capsys.readouterr().out == (
        "project        hours  entries\n"
        "backend-api     0.75        1\n"
        "website         0.33        1\n"
        "total           1.08\n")


def test_empty_report_and_add(tmp_path, capsys):
    log = tmp_path / "log.txt"
    log.write_text("# nothing yet\n", encoding="utf-8")
    assert main(["report", str(log)]) == 0
    assert capsys.readouterr().out == "no entries\n"
    assert main(["add", str(log), "2026-04-01", "x", "5", "note"]) == 0
    assert log.read_text(encoding="utf-8").endswith("2026-04-01,x,5,note\n")


def test_bad_date_still_usage_error(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    result = subprocess.run([sys.executable, "-m", "worklog", "report", "x.txt", "--since", "yesterday"],
                            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 2
