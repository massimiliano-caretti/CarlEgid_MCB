"""The command line of a test run for a framework."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from engine.core.platform.os_support import shell_argv
from engine.coding.strategies.test_targets import KEEP_COLLECTING
from engine.coding.strategies.test_projects import python_files_option
from engine.coding.strategies.test_runner import _built, has_pytest_tests
from engine.coding.verification import build_adapters as adapters

from engine.coding.verification.frameworks.cargo import cargo_selection
from engine.coding.verification.frameworks.common import NO_COLOR_ENV, PlannedRun
from engine.coding.verification.frameworks.detection import _node_bin, js_test_files, python_env
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.verification.frameworks.common import Framework


def plan_run(framework: Framework, cwd: Path, artifacts: Path, files: list[str] | None = None,
             packages: list[str] | None = None, test_ids: list[str] | None = None, coverage: str = "") -> PlannedRun | None:
    """
    Command for a selection (nothing selected = the whole suite). cwd: the project or an isolated copy of it.
    coverage: "" or the coverage tool to wrap the run with (see coverage.py). None = selection not possible.
    """
    files, packages, test_ids = list(files or []), list(packages or []), list(test_ids or [])
    artifacts.mkdir(parents=True, exist_ok=True)
    name = framework.name
    env = dict(NO_COLOR_ENV)
    if name in adapters.ADAPTER_FRAMEWORKS:
        return adapters.plan_adapter(framework, cwd, artifacts, files, packages, test_ids, env)
    if name == "pytest":
        report = artifacts / "junit.xml"
        report.unlink(missing_ok=True)
        env.update(python_env(cwd))
        pytest = ["-m", "pytest", "-q", "--tb=short", "--no-header", "-p", "no:cacheprovider", "-o", "junit_family=xunit1",
                  KEEP_COLLECTING, f"--junitxml={report}", *(test_ids or files or ([] if has_pytest_tests(cwd) else python_files_option(cwd)))]
        if coverage == "coverage.py":
            data = artifacts / ".coverage"
            env["COVERAGE_FILE"] = str(data)
            output = artifacts / "coverage.json"
            output.unlink(missing_ok=True)
            return PlannedRun([framework.python, "-m", "coverage", "run", *pytest], env, report,
                              [[framework.python, "-m", "coverage", "json", "-q", "-o", str(output)]], output)
        return PlannedRun([framework.python, *pytest], env, report)
    if name == "unittest":
        env.update(python_env(cwd))
        if test_ids:
            targets = test_ids
        elif files:
            targets = [f[:-3].replace("/", ".") for f in files if f.endswith(".py")]
        else:
            return PlannedRun([framework.python, "-m", "unittest", "discover", "-v"], env)
        return PlannedRun([framework.python, "-m", "unittest", "-v", *targets], env)
    if name == "node":
        command = ["node", "--test", "--test-reporter=tap"]
        names = [i.split("::", 1)[-1].split(" > ")[-1] for i in test_ids]
        id_files = sorted({i.split("::", 1)[0] for i in test_ids if "::" in i})
        if names and not set(names) & {Path(f).name for f in id_files}:   # a file that did not load is named after itself
            command.append("--test-name-pattern=" + "|".join(f"^{re.escape(n)}$" for n in names))
        command += id_files or files or js_test_files(cwd)
        if coverage == "c8":
            output = artifacts / "c8"
            shutil.rmtree(output, ignore_errors=True)
            command = [_node_bin(cwd, "c8") or _node_bin(framework.root, "c8"), "--reporter=json",
                       f"--report-dir={output}", *command]
            return PlannedRun(_built(command, cwd), env, None, [], output / "coverage-final.json")
        return PlannedRun(_built(command, cwd), env)
    if name in ("jest", "vitest"):
        report = artifacts / f"{name}.json"
        report.unlink(missing_ok=True)
        binary = framework.binary
        if name == "jest":
            command = [binary, "--ci", "--json", f"--outputFile={report}"]
        else:
            command = [binary, "run", "--reporter=json", f"--outputFile={report}"]
        names = [i.split("::", 1)[-1] for i in test_ids]
        id_files = sorted({i.split("::", 1)[0] for i in test_ids if "::" in i})
        command += id_files or files
        if names:
            command += ["-t", "|".join(re.escape(n) for n in names)]
        coverage_file = None
        if coverage == name:
            output = artifacts / "coverage"
            shutil.rmtree(output, ignore_errors=True)
            if name == "jest":
                command += ["--coverage", "--coverageReporters=json", f"--coverageDirectory={output}"]
            else:
                command += ["--coverage.enabled", "--coverage.reporter=json", f"--coverage.reportsDirectory={output}"]
            coverage_file = output / "coverage-final.json"
        return PlannedRun(command, env, report, [], coverage_file)
    if name == "go":
        command = ["go", "test", "-json", "-count=1"]
        coverage_file = None
        if coverage == "go":
            coverage_file = artifacts / "cover.out"
            coverage_file.unlink(missing_ok=True)
            command.append(f"-coverprofile={coverage_file}")
        if test_ids:
            packages = sorted({i.split("::", 1)[0] for i in test_ids})
            names = sorted({i.split("::", 1)[1].split("/")[0] for i in test_ids if "::" in i})
            command += ["-run", "^(" + "|".join(re.escape(n) for n in names) + ")$"]
        modules = framework.extra.get("go_modules") or {}
        default = [f"./{d}/..." if d != "." else "./..." for d in sorted(set(modules.values()))] if modules else ["./..."]
        command += packages or default
        return PlannedRun(command, env, None, [], coverage_file)
    if name == "cargo":
        command = ["cargo", "test", "--no-fail-fast", *cargo_selection(cwd, packages, test_ids)]
        if test_ids:
            command += ["--", "--exact", *[i.split("::", 1)[1] for i in test_ids if "::" in i]]
        return PlannedRun(command, env)
    if name == "npm":
        if files or test_ids or packages:
            return None
        return PlannedRun(_built(["npm", "test", "--silent"], cwd, npm=True), env)
    if name == "command":
        if files or test_ids or packages:
            return None
        return PlannedRun(shell_argv(framework.command), env)          # Linux: ["/bin/bash", "-c", ...]
    return None
