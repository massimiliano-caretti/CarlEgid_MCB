import pytest

from jobrun.cli import main
from jobrun.config import ConfigError, parse
from jobrun.planner import plan
from jobrun.runner import run


def test_config_errors():
    with pytest.raises(ConfigError):
        parse({"jobs": {"a": {"needs": []}}})
    with pytest.raises(ConfigError):
        parse({"jobs": {"a": {"cmd": "x", "needs": "b"}}})
    assert parse({}) == {}


def test_independent_jobs_keep_file_order():
    jobs = parse({"jobs": {name: {"cmd": "true"} for name in ["z", "m", "a"]}})
    assert plan(jobs) == ["z", "m", "a"]
    assert plan(jobs, only=["a", "z"]) == ["z", "a"]


def test_run_reports_every_job():
    jobs = parse({"jobs": {"x": {"cmd": "true"}, "y": {"cmd": "false"}}})
    assert run(jobs, ["x", "y"], lambda job: 0 if job.name == "x" else 3) == {"x": "ok", "y": "failed"}


def test_cli_real_run(tmp_path, capsys):
    path = tmp_path / "jobs.toml"
    path.write_text('[jobs.ok]\ncmd = "true"\n[jobs.bad]\ncmd = "false"\n')
    assert main([str(path)]) == 1
    assert capsys.readouterr().out == "      ok  ok\n  failed  bad\n"
    path.write_text('[jobs.a]\ncmd = "true"\nneeds = ["ghost"]\n')
    assert main([str(path), "--dry-run"]) == 2
