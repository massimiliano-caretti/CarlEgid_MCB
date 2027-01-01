"""
Warm test runner (engine/sandbox/core/warm_tests.py, helpers/pytest_warm.py): on a scratch project, a warm run gives
the same exit code and the same outcome of every test as a cold `python -m pytest`: passing and failing tests, an
import error, an edited module, a changed conftest.py, a timeout. The server never imports the project's modules, and
whatever it cannot answer exactly (shadowing file, unsafe start, other commands or plans) is left to the cold run.
Real forks of the test interpreter, no sandbox prefix, nothing outside tmp_path.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.sandbox.core import warm_tests
from engine.sandbox.core.process import process_env

pytestmark = pytest.mark.skipif(not hasattr(os, "fork"), reason="the warm runner needs fork")

PYTHON = sys.executable
OUTCOME = re.compile(r"^(\S+::\S+) (PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\b", re.M)
ARGS = ["-v", "-p", "no:cacheprovider", "test_calc.py"]


def plan(**extra):
    values = dict(prefix=[], refusal="", container_engine="", session=None, unit=None)
    values.update(extra)
    return SimpleNamespace(environment=lambda base=None: dict(os.environ if base is None else base),
                           key=lambda: ("test-plan",), **values)


def project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (root / "test_calc.py").write_text(
        "from calc import add\n\n"
        "def test_add():\n    assert add(2, 3) == 5\n\n"
        "def test_wrong():\n    assert add(2, 2) == 5\n")
    return root


def cold(root: Path, args=ARGS, env=None) -> tuple[int, str]:
    environment = process_env(dict(os.environ), env)
    done = subprocess.run([PYTHON, "-m", "pytest", *args], cwd=root, env=environment, capture_output=True, text=True,
                          timeout=120)
    return done.returncode, done.stdout + done.stderr


def outcomes(output: str) -> dict[str, str]:
    return dict(OUTCOME.findall(output))


def same_as_cold(answer, root: Path, args=ARGS) -> None:
    assert answer is not None, "the warm runner declined a run it should answer"
    code, output = answer
    cold_code, cold_output = cold(root, args)
    assert code == cold_code, (output, cold_output)
    assert outcomes(output) == outcomes(cold_output), (output, cold_output)


def scenario(body):
    """Runs body(pool) in one event loop and closes the servers it started."""
    async def main():
        pool = warm_tests.WarmPool()
        try:
            return await body(pool)
        finally:
            await pool.close_all()
    return asyncio.run(main())


def run(pool, root, args=ARGS, timeout=60, the_plan=None):
    return pool.run(the_plan or plan(), [PYTHON, "-m", "pytest", *args], root, timeout)


def test_pass_and_fail_match_the_cold_run(tmp_path):
    root = project(tmp_path)

    async def body(pool):
        first = await run(pool, root)
        second = await run(pool, root)
        return first, second, pool.stats
    first, second, stats = scenario(body)
    same_as_cold(first, root)
    same_as_cold(second, root)
    assert outcomes(first[1]) == {"test_calc.py::test_add": "PASSED", "test_calc.py::test_wrong": "FAILED"}
    assert first[0] == 1 and stats.starts == 1 and stats.warm == 2


def test_the_server_never_imports_the_project(tmp_path):
    root = project(tmp_path)

    async def body(pool):
        await run(pool, root)
        return next(iter(pool.servers.values()))
    server = scenario(body)
    assert "calc" not in server.top_level and "test_calc" not in server.top_level
    assert not [path for path in server.files if path.startswith(str(root))]
    assert "pytest" in server.top_level and "_pytest" in server.top_level


def test_an_edited_module_is_read_fresh(tmp_path):
    # (an edit of the same size in the same second keeps a stale __pycache__ entry: cold runs read it too)
    root = project(tmp_path)

    async def body(pool):
        before = await run(pool, root)
        (root / "calc.py").write_text("def add(a, b):\n    return a + b + 1  # edited\n")
        after = await run(pool, root)
        return before, after
    before, after = scenario(body)
    assert outcomes(before[1])["test_calc.py::test_add"] == "PASSED"
    assert outcomes(after[1]) == {"test_calc.py::test_add": "FAILED", "test_calc.py::test_wrong": "PASSED"}
    same_as_cold(after, root)


def test_an_import_error_is_a_collection_error_as_cold(tmp_path):
    root = project(tmp_path)
    (root / "test_calc.py").write_text("import not_installed_anywhere\n\ndef test_x():\n    pass\n")

    async def body(pool):
        return await run(pool, root)
    answer = scenario(body)
    same_as_cold(answer, root)
    assert answer[0] == 2 and "not_installed_anywhere" in answer[1]


def test_a_conftest_change_restarts_the_server_and_is_honoured(tmp_path):
    root = project(tmp_path)
    (root / "test_calc.py").write_text("def test_value(value):\n    assert value == 2\n")
    (root / "conftest.py").write_text("import pytest\n\n@pytest.fixture\ndef value():\n    return 1\n")

    async def body(pool):
        before = await run(pool, root)
        (root / "conftest.py").write_text("import pytest\n\n@pytest.fixture\ndef value():\n    return 2  # changed\n")
        after = await run(pool, root)
        return before, after, pool.stats.starts
    before, after, starts = scenario(body)
    assert before[0] == 1 and after[0] == 0 and starts == 2
    same_as_cold(after, root)


def test_new_dependencies_restart_the_server(tmp_path):
    root = project(tmp_path)

    async def body(pool):
        await run(pool, root)
        pool.discard_folder(root)                                   # run_sandboxed: the run changed the dependencies
        await run(pool, root)
        return pool.stats.starts
    assert scenario(body) == 2


def test_dependency_and_config_stamps_follow_the_files(tmp_path):
    package = tmp_path / "site" / "pkg.py"
    package.parent.mkdir()
    package.write_text("x = 1\n")
    stamp = warm_tests.dependency_stamp([str(package.parent)], [str(package)])
    package.write_text("x = 22\n")
    assert warm_tests.dependency_stamp([str(package.parent)], [str(package)]) != stamp
    root = project(tmp_path / "project")
    (root / "tests").mkdir()
    config = warm_tests.config_stamp(root)
    (root / "tests" / "conftest.py").write_text("")
    assert warm_tests.config_stamp(root) != config


def test_a_shadowing_file_runs_cold(tmp_path):
    root = project(tmp_path)
    assert warm_tests.shadowed(root, {}, {"calc", "json"}) == {"calc"}

    async def body(pool):
        await run(pool, root)
        next(iter(pool.servers.values())).top_level.add("calc")    # as if the server had preloaded a module "calc"
        return await run(pool, root), pool.stats.cold
    answer, cold_reasons = scenario(body)
    assert answer is None and cold_reasons == {"shadowing file": 1}


def test_a_timeout_is_reported_as_run_process_does_and_the_server_goes_on(tmp_path):
    root = project(tmp_path)
    (root / "test_slow.py").write_text("import time\n\ndef test_slow():\n    print('started', flush=True)\n"
                                       "    time.sleep(60)\n")

    async def body(pool):
        started = time.monotonic()
        slow = await run(pool, root, ["-s", "test_slow.py"], timeout=3)
        elapsed = time.monotonic() - started
        after = await run(pool, root)
        return slow, elapsed, after
    slow, elapsed, after = scenario(body)
    assert slow[0] == -1 and slow[1].startswith("Timed out after 3 seconds: process terminated.")
    assert "started" in slow[1] and elapsed < 15
    same_as_cold(after, root)


def test_an_unsafe_server_leaves_every_run_cold(tmp_path):
    root = project(tmp_path)
    script = tmp_path / "fake_server.py"
    script.write_text("import json, sys\nprint(json.dumps({'ready': True, 'unsafe': 'a thread'}), flush=True)\n"
                      "sys.stdin.read()\n")

    async def body(pool):
        pool.script = script
        return await run(pool, root), await run(pool, root), dict(pool.stats.cold)
    first, second, reasons = scenario(body)
    assert first is None and second is None and reasons.get("unsafe") == 2


def test_other_commands_and_plans_are_left_to_the_cold_run(tmp_path):
    assert warm_tests.pytest_args([PYTHON, "-m", "pytest", "-q"]) == ["-q"]
    assert warm_tests.pytest_args([PYTHON, "-m", "coverage", "run"]) is None
    assert warm_tests.pytest_args("python -m pytest") is None
    assert warm_tests.pytest_args(["pytest", "-q"]) is None
    assert not warm_tests.plan_allows(plan(container_engine="/usr/bin/podman"))
    assert not warm_tests.plan_allows(plan(refusal="no"))
    assert not warm_tests.plan_allows(plan(session=object()))
    assert warm_tests.enabled(SimpleNamespace(warm_test_runner=True)) == hasattr(os, "fork")
    assert not warm_tests.enabled(SimpleNamespace(warm_test_runner=False)) and not warm_tests.enabled(None)


def test_run_sandboxed_uses_the_warm_runner_and_logs_it(tmp_path, monkeypatch):
    from engine.sandbox.core import runner
    from engine.sandbox.core.plan import SandboxPlan

    root = project(tmp_path / "project")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    pool = warm_tests.WarmPool()
    monkeypatch.setattr(warm_tests, "POOL", pool)
    sandbox = SandboxPlan("off", "tests", True, False, False, None)
    command = [PYTHON, "-m", "pytest", *ARGS]

    async def body():
        try:
            warm = await runner.run_sandboxed(sandbox, command, root, 60, workspace=workspace, warm=True)
            plain = await runner.run_sandboxed(sandbox, command, root, 60, workspace=workspace)
            return warm, plain
        finally:
            await pool.close_all()
    warm, plain = asyncio.run(body())
    assert warm.code == plain.code == 1
    assert outcomes(warm.output) == outcomes(plain.output)
    entries = [json.loads(line) for line in (workspace / "logs" / runner.RUN_LOG_NAME).read_text().splitlines()]
    assert [entry.get("warm") for entry in entries] == [True, None] and pool.stats.warm == 1
