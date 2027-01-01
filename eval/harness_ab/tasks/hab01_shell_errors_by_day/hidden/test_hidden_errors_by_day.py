import subprocess
from pathlib import Path

SCRIPT = Path("scripts/errors_by_day.sh")


def run(*args):
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, timeout=30)


def test_counts_per_day_sorted(tmp_path):
    log = tmp_path / "app.log"
    log.write_text("2026-05-10T10:00:00 ERROR a\n"
                   "2026-05-09T11:00:00 ERROR b\n"
                   "2026-05-10T12:00:00 INFO c\n"
                   "2026-05-10T13:00:00 ERROR d e f\n"
                   "2026-05-11T01:00:00 WARN ERROR in text only\n"
                   "2026-05-08T01:00:00 DEBUG x\n")
    done = run(str(log))
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip().splitlines() == ["2026-05-09 1", "2026-05-10 2"]


def test_sample_log():
    done = run("examples/service.txt")
    assert done.returncode == 0
    assert done.stdout.strip().splitlines() == ["2026-03-01 2", "2026-03-03 1"]


def test_no_errors_prints_nothing(tmp_path):
    log = tmp_path / "quiet.log"
    log.write_text("2026-01-01T00:00:00 INFO ok\n")
    done = run(str(log))
    assert done.returncode == 0 and done.stdout.strip() == ""


def test_missing_argument_and_file(tmp_path):
    assert run().returncode == 2
    missing = run(str(tmp_path / "nope.log"))
    assert missing.returncode == 2 and missing.stderr.strip()
