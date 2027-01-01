"""
scripts/ci/verify.py (the local verification pipeline, AR-26) and the shard option of
scripts/dev/restructure/run_suite.py, on fabricated runs in a temporary folder: no pytest process is started except
one real fast-gate step on a tiny test file.

  - shards: disjoint, complete, stable; a bad K/N refused;
  - stage 1: every step recorded (code, time, output tail on failure), one failing step fails the stage;
  - stage 2: shard results merged, compared case by case with the last full run (same environment first): a
    regression or a new timeout fails, a removed file is only reported, a partial run is never a baseline;
  - main: the record data/ci/<commit>-<env-hash>.json keeps earlier stages; stage 1 failing skips stage 2; the
    benchmark never runs unless named;
  - the wrappers call verify.py; no hosted CI configuration exists (the owner's decision).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from scripts.ci import verify

ROOT = Path(__file__).resolve().parents[2]
run_suite = verify._suite_module()


def files_run(**cases_per_file):
    return {name.replace("__", "/") + ".py": {"code": 0, "seconds": 0.1, "cases": cases}
            for name, cases in cases_per_file.items()}


# --------------------------------------------------------------------------- #
# Shards
# --------------------------------------------------------------------------- #

def test_shards_are_disjoint_complete_and_refuse_a_bad_spec(tmp_path):
    for index in range(7):
        (tmp_path / "tests" / f"d{index % 3}").mkdir(parents=True, exist_ok=True)
        (tmp_path / "tests" / f"d{index % 3}" / f"test_{index}.py").write_text("")
    every = run_suite.test_files(tmp_path)
    parts = [run_suite.test_files(tmp_path, shard=f"{k}/3") for k in (1, 2, 3)]
    assert sorted(sum(parts, [])) == every and len(set(sum(parts, []))) == len(every) == 7
    assert parts == [run_suite.test_files(tmp_path, shard=f"{k}/3") for k in (1, 2, 3)]       # stable
    assert run_suite.test_files(tmp_path, shard="1/1") == every
    assert run_suite.test_files(tmp_path, only="d1", shard="1/2") == run_suite.test_files(tmp_path, only="d1")[::2]
    for bad in ("0/3", "4/3", "x", "1/0"):
        with pytest.raises(ValueError):
            run_suite.parse_shard(bad)


def test_diff_and_totals():
    before = files_run(tests__test_a={"t1": "passed", "t2": "passed", "t3": "failed"},
                       tests__test_gone={"t": "passed"})
    after = files_run(tests__test_a={"t1": "passed", "t2": "failed", "t3": "passed"},
                      tests__test_new={"t": "passed"})
    after["tests/test_new.py"]["code"] = "timeout"
    found = run_suite.diff(before, after)
    assert found["regressions"] == ["tests/test_a.py::t2: passed -> failed"]
    assert found["fixed"] == ["tests/test_a.py::t3"] and found["missing"] == ["tests/test_gone.py -> tests/test_gone.py"]
    assert run_suite.totals_of(after) == {"passed": 3, "failed": 1, "timeout_files": 1}


# --------------------------------------------------------------------------- #
# Stage 1
# --------------------------------------------------------------------------- #

def test_fast_gate_records_every_step_and_fails_on_one(monkeypatch):
    calls = []

    def runner(name, command, cwd, *rest):
        calls.append(command)
        failing = name == "test_schema_tokens"
        return {"name": name, "code": 1 if failing else 0, "seconds": 0.5, **({"tail": "above baseline"} if failing else {})}

    result = verify.stage_fast("python", runner=runner)
    assert [step["name"] for step in result["steps"]] == [name for name, _ in verify.FAST_STEPS]
    assert calls[0] == ["python", "-m", "ruff", "check", "."]
    assert ["python", "-m", "pytest", "tests/test_structure.py", "-q", "-p", "no:cacheprovider"] in calls
    assert result["passed"] is False and result["seconds"] == 0.5 * len(verify.FAST_STEPS)
    assert next(step for step in result["steps"] if step["code"])["tail"] == "above baseline"
    assert verify.stage_fast("python", runner=lambda name, *a: {"name": name, "code": 0, "seconds": 0})["passed"]


def test_fast_gate_names_the_ratchets_and_every_file_exists():
    for test in verify.FAST_TESTS:
        assert (ROOT / test).is_file(), test
    names = {Path(test).name for test in verify.FAST_TESTS}
    assert {"test_structure.py", "test_tool_descriptions.py", "test_schema_tokens.py"} <= names


def test_a_real_step_records_code_time_and_tail(tmp_path):
    (tmp_path / "test_tiny.py").write_text("def test_ok():\n    assert True\n\ndef test_ko():\n    assert 1 == 2\n")
    step = verify.run_step("tiny", [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_tiny.py"],
                           tmp_path)
    assert step["code"] == 1 and step["seconds"] >= 0 and "1 failed, 1 passed" in step["tail"]


# --------------------------------------------------------------------------- #
# Stage 2
# --------------------------------------------------------------------------- #

def fake_shards(files: dict):
    """A runner that writes each shard's JSON as run_suite would (the files of that shard only)."""
    def runner(name, command, cwd, timeout, env):
        out = Path(command[command.index("--out") + 1])
        index, count = run_suite.parse_shard(command[command.index("--shard") + 1])
        names = sorted(files)
        mine = {n: files[n] for number, n in enumerate(names) if number % count == index - 1}
        if mine:
            out.write_text(json.dumps({"files": mine}))
        assert env["CARLEGID_PY"] == "python" and timeout is None
        return {"name": name, "code": 0, "seconds": 1.0}
    return runner


def suite_record(path: Path, files: dict, finished: str, partial: bool = False, passed: bool = True) -> Path:
    path.write_text(json.dumps({"stages": {"suite": {"files": files, "finished": finished, "partial": partial,
                                                     "passed": passed}}}))
    return path


def test_suite_merges_shards_and_compares_with_the_baseline(tmp_path):
    now = files_run(tests__test_a={"t1": "passed", "t2": "failed"}, tests__test_b={"t": "passed"},
                    tests__test_c={"t": "passed"})
    first = verify.stage_suite("python", tmp_path / "s1", 3, 2, "", 900, None, runner=fake_shards(now))
    assert first["files"] == now and first["comparison"] is None and not first["passed"]   # no baseline: t2 fails
    assert first["totals"] == {"passed": 3, "failed": 1} and first["seconds"] == 3.0

    baseline = suite_record(tmp_path / "base.json", files_run(tests__test_a={"t1": "passed", "t2": "passed"},
                                                              tests__test_b={"t": "passed"}), "2026-10-19T10:00:00")
    second = verify.stage_suite("python", tmp_path / "s2", 3, 1, "", 900, baseline, runner=fake_shards(now))
    assert second["passed"] is False
    assert second["comparison"]["regressions"] == ["tests/test_a.py::t2: passed -> failed"]

    same = verify.stage_suite("python", tmp_path / "s3", 2, 1, "", 900, baseline,
                              runner=fake_shards(files_run(tests__test_a={"t1": "passed", "t2": "passed"})))
    assert same["passed"] and same["comparison"]["missing"] == ["tests/test_b.py -> tests/test_b.py"]   # reported

    partial = verify.stage_suite("python", tmp_path / "s4", 2, 1, "test_a", 900, baseline,
                                 runner=fake_shards(files_run(tests__test_a={"t1": "passed", "t2": "passed"})))
    assert partial["partial"] and partial["comparison"]["missing"] == [] and partial["passed"]


def test_skip_reasons_are_recorded_and_a_core_skip_fails_the_stage(tmp_path):
    """TEST-PORT-1: run_suite reads the reason and the "core" property of every skip; verify fails on a core skip."""
    report = tmp_path / "report.xml"
    report.write_text(
        '<testsuites><testsuite><testcase classname="tests.test_x" name="test_core">'
        '<properties><property name="core" value="1"/></properties>'
        '<skipped type="pytest.skip" message="import-linter is not installed">x</skipped></testcase>'
        '<testcase classname="tests.test_x" name="test_plain"><skipped message="no GPU">y</skipped></testcase>'
        '<testcase classname="tests.test_x" name="test_ok"/></testsuite></testsuites>')
    skips: dict = {}
    assert run_suite._outcomes(report, skips) == {"test_core": "skipped", "test_plain": "skipped", "test_ok": "passed"}
    assert skips == {"test_core": {"reason": "import-linter is not installed", "core": True},
                     "test_plain": {"reason": "no GPU", "core": False}}
    files = files_run(tests__test_x={"test_core": "skipped", "test_plain": "skipped", "test_ok": "passed"})
    files["tests/test_x.py"]["skips"] = skips
    found = run_suite.skips_of(files)
    assert found["reasons"] == {"import-linter is not installed": 1, "no GPU": 1}
    assert found["core"] == ["tests/test_x.py::test_core: import-linter is not installed"]
    result = verify.stage_suite("python", tmp_path / "s", 1, 1, "", 900, None, runner=fake_shards(files))
    assert result["passed"] is False and result["core_skips"] == found["core"]
    baseline = suite_record(tmp_path / "base.json", files, "2026-12-19T10:00:00")
    again = verify.stage_suite("python", tmp_path / "s2", 1, 1, "", 900, baseline, runner=fake_shards(files))
    assert again["comparison"]["regressions"] == [] and again["passed"] is False      # same as before, still fails
    del files["tests/test_x.py"]["skips"]["test_core"]
    files["tests/test_x.py"]["cases"]["test_core"] = "passed"
    plain = verify.stage_suite("python", tmp_path / "s3", 1, 1, "", 900, None, runner=fake_shards(files))
    assert plain["passed"] is True and plain["skip_reasons"] == {"no GPU": 1}


def test_the_core_marker_is_registered_and_used():
    ini = (ROOT / ".pytest.ini").read_text(encoding="utf-8")
    assert "\n    core:" in ini
    for name in ("tests/test_structure.py", "tests/tooling/test_config_isolation.py",
                 "tests/tooling/test_profile_budget.py", "tests/tooling/test_network_guard.py"):
        assert "pytestmark = pytest.mark.core" in (ROOT / name).read_text(encoding="utf-8"), name


def test_last_suite_record_prefers_the_same_environment_and_skips_partial_runs(tmp_path):
    files = files_run(tests__test_a={"t": "passed"})
    suite_record(tmp_path / "aaa-envX.json", files, "2026-10-19T12:00:00")
    suite_record(tmp_path / "bbb-envY.json", files, "2026-10-19T11:00:00")
    suite_record(tmp_path / "ccc-envY.json", files, "2026-10-19T13:00:00", partial=True)
    suite_record(tmp_path / "eee-envY.json", files, "2026-10-19T14:00:00", passed=False)    # never a failing run
    current = tmp_path / "ddd-envY.json"
    assert verify.last_suite_record(tmp_path, current, "envY") == tmp_path / "bbb-envY.json"
    assert verify.last_suite_record(tmp_path, current, "envZ") == tmp_path / "aaa-envX.json"     # the latest
    assert verify.last_suite_record(tmp_path / "none", current, "envY") is None


# --------------------------------------------------------------------------- #
# The command line
# --------------------------------------------------------------------------- #

@pytest.fixture()
def staged(monkeypatch):
    ran = []
    monkeypatch.setattr(verify, "git_commit", lambda: "abc123")
    monkeypatch.setattr(verify, "environment", lambda: {"python": "3.12", "system": "Linux"})

    def fast(python):
        ran.append("fast")
        return {"passed": ran.count("fast") == 1, "steps": [], "seconds": 1}

    def suite(python, shard_dir, shards, jobs, only, timeout, baseline):
        ran.append(("suite", shards, jobs, baseline))
        return {"passed": True, "files": {}, "totals": {"passed": 5}, "comparison": None, "partial": False}

    monkeypatch.setattr(verify, "stage_fast", fast)
    monkeypatch.setattr(verify, "stage_suite", suite)
    monkeypatch.setattr(verify, "stage_measure", lambda python: ran.append("measure") or {"passed": True, "steps": []})
    monkeypatch.setattr(verify, "stage_bench", lambda arguments: ran.append(("bench", arguments)) or {"passed": True})
    return ran


def test_main_writes_one_record_per_commit_and_environment(tmp_path, staged):
    assert verify.main(["--out-dir", str(tmp_path), "--shards", "4", "--jobs", "2"]) == 0
    env_id = verify.env_hash({"python": "3.12", "system": "Linux"})
    (path,) = tmp_path.glob("*.json")
    assert path.name == f"abc123-{env_id}.json" and staged == ["fast", "measure", ("suite", 4, 2, None)]
    record = json.loads(path.read_text())
    assert record["commit"] == "abc123" and set(record["stages"]) == {"fast", "measure", "suite"}
    assert verify.main(["--out-dir", str(tmp_path), "--stage", "fast"]) == 1      # this fast run fails...
    record = json.loads(path.read_text())
    assert record["stages"]["fast"]["passed"] is False and "suite" in record["stages"]   # ...the suite stage kept
    assert not any(isinstance(item, tuple) and item[0] == "bench" for item in staged)


def test_main_stops_after_a_failing_fast_gate_and_bench_only_when_named(tmp_path, staged):
    staged.append("fast")                                         # the next fast run fails
    assert verify.main(["--out-dir", str(tmp_path)]) == 1
    assert not any(isinstance(item, tuple) for item in staged)    # no suite after a failed gate
    assert verify.main(["--out-dir", str(tmp_path), "--stage", "bench", "--", "--baseline", "b", "--label", "c"]) == 0
    assert staged[-1] == ("bench", ["--baseline", "b", "--label", "c"])


def test_environment_hash_depends_on_what_the_result_depends_on():
    env = verify.environment()
    assert env["python"] and env["distributions"] > 10 and "engine.lock.txt" in env["locks"]
    assert verify.env_hash(env) == verify.env_hash(dict(env))
    assert verify.env_hash({**env, "python": "0.0"}) != verify.env_hash(env)
    assert verify.env_hash({**env, "release": "another kernel"}) == verify.env_hash(env)   # not a result input


# --------------------------------------------------------------------------- #
# Wrappers, and no hosted CI
# --------------------------------------------------------------------------- #

def test_wrappers_call_verify_py_and_no_hosted_ci_exists():
    shell = (ROOT / "scripts" / "ci" / "verify.sh").read_text(encoding="utf-8")
    powershell = (ROOT / "scripts" / "ci" / "verify.ps1").read_text(encoding="utf-8")
    assert 'scripts/ci/verify.py "$@"' in shell and os.access(ROOT / "scripts" / "ci" / "verify.sh", os.X_OK)
    assert "scripts\\ci\\verify.py" in powershell and "@args" in powershell
    hosted = [ROOT / ".github" / "workflows", ROOT / ".gitlab-ci.yml", ROOT / ".travis.yml", ROOT / "azure-pipelines.yml",
              ROOT / ".circleci", ROOT / "Jenkinsfile"]
    assert not [str(path) for path in hosted if path.exists()]      # online CI rejected by the owner (I141 phase 7)


def test_the_measure_stage_fails_only_on_a_size_regression():
    calls = []

    def runner(name, command, root):
        calls.append(command)
        return {"name": name, "code": calls.__len__() - 1, "seconds": 1.0, "tail": ""}

    assert verify.stage_measure("py", runner=runner)["passed"] is True
    assert verify.stage_measure("py", runner=runner)["passed"] is False
    assert calls[0][-3:] == ["--repeat", "3", "--gate-resources"] and calls[0][1].endswith("structural_measure.py")
