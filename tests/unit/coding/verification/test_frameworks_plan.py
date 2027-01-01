"""
engine/coding/verification/frameworks/plan.py (L5.3c): the command line of a test run for every built-in framework
(pytest, unittest, node, jest, vitest, go, cargo, npm, a configured command), with selections by file, package and
test id, the coverage wrappers (coverage.py, c8, jest / vitest, go) and the selections that are not possible (None).
Nothing is run: only the planned argv, environment and report / coverage files are checked.
"""

from __future__ import annotations

from pathlib import Path

from engine.coding.verification.frameworks.common import NO_COLOR_ENV, Framework
from engine.coding.verification.frameworks.plan import plan_run


def _plan(tmp_path, framework, **selection):
    return plan_run(framework, tmp_path / "project", tmp_path / "artifacts", **selection)


def test_pytest_whole_suite_and_selected_ids(tmp_path):
    (tmp_path / "project" / "src").mkdir(parents=True)
    stale = tmp_path / "artifacts" / "junit.xml"
    stale.parent.mkdir()
    stale.write_text("old")
    framework = Framework("pytest", tmp_path / "project", python="/usr/bin/python3")
    run = _plan(tmp_path, framework, files=["tests/test_a.py"])
    assert run.command[:3] == ["/usr/bin/python3", "-m", "pytest"] and run.command[-1] == "tests/test_a.py"
    assert f"--junitxml={stale}" in run.command and run.report_file == stale and not stale.exists()
    assert run.env["PYTHONPATH"].split(":") == [str(tmp_path / "project"), str(tmp_path / "project" / "src")]
    assert all(run.env[key] == value for key, value in NO_COLOR_ENV.items())
    ids = _plan(tmp_path, framework, files=["tests/test_a.py"], test_ids=["tests/test_a.py::test_x"])
    assert ids.command[-1] == "tests/test_a.py::test_x" and "tests/test_a.py" not in ids.command[:-1]


def test_pytest_under_coverage_py(tmp_path):
    framework = Framework("pytest", tmp_path, python="py")
    run = _plan(tmp_path, framework, coverage="coverage.py")
    artifacts = tmp_path / "artifacts"
    assert run.command[:5] == ["py", "-m", "coverage", "run", "-m"] and "pytest" in run.command
    assert run.env["COVERAGE_FILE"] == str(artifacts / ".coverage")
    assert run.post_commands == [["py", "-m", "coverage", "json", "-q", "-o", str(artifacts / "coverage.json")]]
    assert run.coverage_file == artifacts / "coverage.json"


def test_unittest_discover_files_and_ids(tmp_path):
    framework = Framework("unittest", tmp_path, python="py")
    assert _plan(tmp_path, framework).command == ["py", "-m", "unittest", "discover", "-v"]
    by_file = _plan(tmp_path, framework, files=["tests/test_a.py", "README.md"])
    assert by_file.command == ["py", "-m", "unittest", "-v", "tests.test_a"]
    by_id = _plan(tmp_path, framework, files=["tests/test_a.py"], test_ids=["tests.test_a.T.test_x"])
    assert by_id.command[-1] == "tests.test_a.T.test_x" and "PYTHONPATH" in by_id.env


def test_node_test_runner_names_files_and_c8(tmp_path):
    project = tmp_path / "project"
    (project / "lib").mkdir(parents=True)
    (project / "lib" / "sum.test.js").write_text("")
    (project / "lib" / "sum.js").write_text("")
    framework = Framework("node", project)
    whole = _plan(tmp_path, framework)
    assert whole.command == ["node", "--test", "--test-reporter=tap", "lib/sum.test.js"]
    ids = _plan(tmp_path, framework, test_ids=["lib/sum.test.js::suite > adds 1+1", "plain"])
    assert "--test-name-pattern=^adds\\ 1\\+1$|^plain$" in ids.command and ids.command[-1] == "lib/sum.test.js"
    c8 = project / "node_modules" / ".bin" / "c8"
    c8.parent.mkdir(parents=True)
    c8.write_text("")
    (tmp_path / "artifacts" / "c8").mkdir(parents=True)
    covered = _plan(tmp_path, framework, files=["lib/sum.test.js"], coverage="c8")
    assert covered.command[0] == str(c8) and covered.command[1:3] == ["--reporter=json",
                                                                     f"--report-dir={tmp_path / 'artifacts' / 'c8'}"]
    assert covered.coverage_file == tmp_path / "artifacts" / "c8" / "coverage-final.json"
    assert not (tmp_path / "artifacts" / "c8").exists()                  # the old report is removed first


def test_jest_and_vitest_with_ids_and_coverage(tmp_path):
    jest = Framework("jest", tmp_path, binary="/nm/.bin/jest")
    run = _plan(tmp_path, jest, test_ids=["a.test.js::sums (big)"], coverage="jest")
    report = tmp_path / "artifacts" / "jest.json"
    assert run.command[:4] == ["/nm/.bin/jest", "--ci", "--json", f"--outputFile={report}"]
    assert "a.test.js" in run.command and run.command[run.command.index("-t") + 1] == r"sums\ \(big\)"
    assert "--coverage" in run.command and run.coverage_file == tmp_path / "artifacts" / "coverage" / "coverage-final.json"
    vitest = Framework("vitest", tmp_path, binary="vitest")
    plain = _plan(tmp_path, vitest, files=["b.spec.ts"])
    assert plain.command == ["vitest", "run", "--reporter=json",
                             f"--outputFile={tmp_path / 'artifacts' / 'vitest.json'}", "b.spec.ts"]
    assert plain.coverage_file is None
    covered = _plan(tmp_path, vitest, coverage="vitest")
    assert "--coverage.enabled" in covered.command and covered.coverage_file is not None


def test_go_packages_ids_modules_and_coverage(tmp_path):
    go = Framework("go", tmp_path)
    assert _plan(tmp_path, go).command == ["go", "test", "-json", "-count=1", "./..."]
    ids = _plan(tmp_path, go, test_ids=["./calc::TestSum/small", "./calc::TestDiv", "./io::TestRead"],
                coverage="go")
    assert ids.command[-2:] == ["./calc", "./io"]
    assert ids.command[ids.command.index("-run") + 1] == "^(TestDiv|TestRead|TestSum)$"
    assert ids.coverage_file == tmp_path / "artifacts" / "cover.out" and f"-coverprofile={ids.coverage_file}" in ids.command
    modules = Framework("go", tmp_path, extra={"go_modules": {"a": "svc", "b": ".", "c": "svc"}})
    assert _plan(tmp_path, modules).command[-2:] == ["./...", "./svc/..."]
    assert _plan(tmp_path, modules, packages=["./svc/x"]).command[-1] == "./svc/x"


def test_cargo_whole_workspace_and_exact_ids(tmp_path):
    project = tmp_path / "project"
    (project / "src").mkdir(parents=True)
    (project / "Cargo.toml").write_text('[package]\nname = "calc"\nversion = "0.1.0"\n')
    (project / "src" / "lib.rs").write_text("")
    cargo = Framework("cargo", project)
    assert _plan(tmp_path, cargo).command == ["cargo", "test", "--no-fail-fast"]
    ids = _plan(tmp_path, cargo, test_ids=["calc::tests::adds", "calc::tests::subtracts"])
    assert ids.command[:3] == ["cargo", "test", "--no-fail-fast"] and ids.command[-4:] == ["--", "--exact", "tests::adds",
                                                                         "tests::subtracts"]
    assert "--lib" in ids.command


def test_npm_and_command_cannot_select(tmp_path):
    npm = Framework("npm", tmp_path)
    assert _plan(tmp_path, npm).command == ["npm", "test", "--silent"]
    assert _plan(tmp_path, npm, files=["a.js"]) is None
    command = Framework("command", tmp_path, command="make check")
    run = _plan(tmp_path, command)
    assert run.command[-2:] == ["-c", "make check"]
    assert _plan(tmp_path, command, test_ids=["x"]) is None and _plan(tmp_path, command, packages=["p"]) is None


def test_unknown_framework_plans_nothing_and_artifacts_exist(tmp_path):
    assert _plan(tmp_path, Framework("mystery", tmp_path)) is None
    assert Path(tmp_path / "artifacts").is_dir()


def test_adapter_frameworks_go_to_their_adapter(tmp_path):
    (tmp_path / "project").mkdir()
    make = Framework("make", tmp_path / "project", tool="make", command="make check")   # as detection declares it
    run = _plan(tmp_path, make)
    assert run.command[-1] == "check" and "make" in run.command[0]
    assert _plan(tmp_path, make, files=["x.c"]) is None
