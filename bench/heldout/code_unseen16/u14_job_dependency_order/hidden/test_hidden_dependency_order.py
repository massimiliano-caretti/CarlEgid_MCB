import pytest

from jobrun.cli import main
from jobrun.config import ConfigError, parse
from jobrun.planner import CycleError, plan
from jobrun.runner import run


def jobs(spec):
    return parse({"jobs": {name: {"cmd": f"echo {name}", "needs": needs} for name, needs in spec}})


PROJECT = jobs([("package", ["build", "docs"]), ("test", ["build"]), ("lint", []), ("build", ["deps"]),
                ("docs", ["deps"]), ("deps", []), ("deploy", ["package", "test"])])


def test_order_respects_needs_and_file_order():
    assert plan(PROJECT) == ["lint", "deps", "build", "test", "docs", "package", "deploy"]


def test_needs_listed_later_in_file():
    assert plan(jobs([("c", ["a"]), ("b", []), ("a", [])])) == ["b", "a", "c"]


def test_only_pulls_in_everything_needed():
    assert plan(PROJECT, only=["test"]) == ["deps", "build", "test"]
    assert plan(PROJECT, only=["package", "lint"]) == ["lint", "deps", "build", "docs", "package"]
    with pytest.raises(ConfigError):
        plan(PROJECT, only=["nope"])


def test_cycle_is_reported():
    looped = jobs([("setup", []), ("alpha", ["gamma"]), ("beta", ["alpha"]), ("gamma", ["beta", "setup"])])
    with pytest.raises(CycleError) as error:
        plan(looped)
    assert isinstance(error.value, ConfigError)
    assert all(name in str(error.value) for name in ("alpha", "beta", "gamma"))
    assert "setup" not in str(error.value)
    with pytest.raises(CycleError):
        plan(jobs([("self", ["self"])]))


def test_failure_skips_only_dependents():
    ran = []

    def execute(job):
        ran.append(job.name)
        return 1 if job.name == "build" else 0

    results = run(PROJECT, plan(PROJECT), execute)
    assert results == {"lint": "ok", "deps": "ok", "build": "failed", "test": "skipped", "docs": "ok",
                       "package": "skipped", "deploy": "skipped"}
    assert ran == ["lint", "deps", "build", "docs"]


def test_cli_dry_run_and_only(tmp_path, capsys):
    path = tmp_path / "jobs.toml"
    path.write_text('[jobs.test]\ncmd = "true"\nneeds = ["build"]\n[jobs.build]\ncmd = "true"\n'
                    '[jobs.lint]\ncmd = "true"\n')
    assert main([str(path), "--dry-run"]) == 0
    assert capsys.readouterr().out == "build\ntest\nlint\n"
    assert main([str(path), "--dry-run", "--only", "test"]) == 0
    assert capsys.readouterr().out == "build\ntest\n"
    path.write_text('[jobs.a]\ncmd = "true"\nneeds = ["b"]\n[jobs.b]\ncmd = "true"\nneeds = ["a"]\n')
    assert main([str(path), "--dry-run"]) == 2
