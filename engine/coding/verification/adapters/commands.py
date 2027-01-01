"""
Commands of the build/test adapters (build_adapters.py): plan_adapter builds the PlannedRun of every
adapter framework (selection, report locations) and workspace_package_command the per-package one.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING

from engine.coding.verification.adapters.common import PACKAGE_MARK, _read
from engine.core.platform.os_support import bash_argv
from engine.coding.verification.adapters.discovery import _local_or_path, package_of
from engine.coding.verification.adapters.detection import ctest_supports_junit

if TYPE_CHECKING:
    from engine.coding.verification.frameworks import Framework, PlannedRun


def _tool_command(tool: str) -> list[str]:
    return shlex.split(tool) if " " in tool and not Path(tool).exists() else [tool]


def _manifest(artifacts: Path, globs: list[str], extra: dict | None = None) -> Path:
    """Report location of a run whose tool writes the reports where it wants (read back by parse)."""
    path = artifacts / "reports.json"
    path.write_text(json.dumps({"globs": globs, "since": time.time() - 1, **(extra or {})}), encoding="utf-8")
    return path


def _manifest_files(report: Path | None, cwd: Path) -> tuple[list[Path], dict]:
    if report is None or not report.is_file():
        return [], {}
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], {}
    since = float(data.get("since", 0))
    files: list[Path] = []
    for pattern in data.get("globs", []):
        base = Path(pattern)
        matches = (list(Path(base.anchor).glob(str(base.relative_to(base.anchor)))) if base.is_absolute()
                   else list(cwd.glob(pattern)))
        for match in matches:
            try:
                if match.is_file() and match.stat().st_mtime >= since and match not in files:
                    files.append(match)
            except OSError:
                continue
    return sorted(files), data


def class_of_test_file(relative: str) -> str:
    return Path(relative).stem


def _alternation(names: list[str]) -> str:
    return "^(" + "|".join(re.escape(n) for n in names) + ")$"


def _id_name(test_id: str) -> str:
    return test_id.split("::", 1)[-1]


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

def plan_adapter(framework: "Framework", cwd: Path, artifacts: Path, files: list[str], packages: list[str],
                 test_ids: list[str], env: dict[str, str]) -> "PlannedRun | None":
    """Command of an adapter framework for a selection (nothing selected = the whole suite)."""
    from engine.coding.verification.frameworks import PlannedRun
    name = framework.name
    tool = _tool_command(framework.tool) if framework.tool else []

    if name == "container":
        return None
    if name == "make":
        if files or packages or test_ids:
            return None
        return PlannedRun([*(tool or ["make"]), framework.command.split()[-1] or "test"], env,
                          description=framework.command)

    if name == "maven":
        report = _manifest(artifacts, ["target/surefire-reports/TEST-*.xml", "*/target/surefire-reports/TEST-*.xml",
                                       "*/*/target/surefire-reports/TEST-*.xml", "target/failsafe-reports/TEST-*.xml",
                                       "*/target/failsafe-reports/TEST-*.xml"])
        goal = "verify" if framework.include_slow and not (files or test_ids) else "test"
        command = [*tool, "-B", "--no-transfer-progress", goal, "-DtrimStackTrace=true", "-Dsurefire.useFile=false"]
        selectors = [i.split("::", 1)[0] + "#" + _id_name(i) if "::" in i else i for i in test_ids]
        selectors += [class_of_test_file(f) for f in files if not test_ids]
        if selectors:
            command += [f"-Dtest={','.join(selectors)}", "-Dsurefire.failIfNoSpecifiedTests=false", "-DfailIfNoTests=false",
                        "-Dit.test=" + ",".join(selectors)]
        if packages and not test_ids:
            command += ["-pl", ",".join(packages), "-am"]
            if not selectors:
                command += ["-Dsurefire.failIfNoSpecifiedTests=false"]
        return PlannedRun(command, env, report)

    if name == "gradle":
        report = _manifest(artifacts, ["build/test-results/*/TEST-*.xml", "*/build/test-results/*/TEST-*.xml",
                                       "*/*/build/test-results/*/TEST-*.xml"])
        tasks = [f":{p.replace('/', ':')}:test" for p in packages] if packages and not test_ids else ["test"]
        if framework.include_slow and not (files or test_ids or packages) and re.search(
                r"integrationTest", _read(cwd / "build.gradle") + _read(cwd / "build.gradle.kts")):
            tasks.append("integrationTest")
        command = [*tool, *tasks, "--console=plain", "--continue"]
        for test_id in test_ids:
            command += ["--tests", f"{test_id.split('::', 1)[0]}.{_id_name(test_id)}" if "::" in test_id else test_id]
        for relative in files if not test_ids else []:
            command += ["--tests", f"*{class_of_test_file(relative)}"]
        return PlannedRun(command, env, report)

    if name == "dotnet":
        results = artifacts / "trx"
        shutil.rmtree(results, ignore_errors=True)
        command = [*tool, "test", "--nologo", "--logger", "trx", "--results-directory", str(results)]
        projects = [p for p in packages if p.endswith(("proj", ".sln"))]
        if len(projects) == 1 and not test_ids:
            command.insert(2, projects[0])
        filters = [f"FullyQualifiedName~{i.split('::', 1)[0]}.{_id_name(i).split('(')[0]}" if "::" in i
                   else f"FullyQualifiedName~{i}" for i in test_ids]
        filters += [f"FullyQualifiedName~{class_of_test_file(f)}" for f in files if not test_ids]
        if filters:
            command += ["--filter", "|".join(filters)]
        env = {**env, "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1", "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1"}
        return PlannedRun(command, env, _manifest(artifacts, [str(results / "*.trx"), str(results / "*" / "*.trx")]))

    if name == "ctest":
        configured = framework.extra.get("build_dir") or ""
        build = (cwd / configured) if configured and (cwd / configured / "CMakeCache.txt").is_file() else (
            artifacts.parent / "cmake-build" / re.sub(r"\W", "_", str(cwd))[-60:])
        report = artifacts / "ctest-junit.xml"
        report.unlink(missing_ok=True)
        ctest = framework.tool or "ctest"
        selection = ""
        if test_ids:
            selection = " -R " + shlex.quote(_alternation([_id_name(i) for i in test_ids]))
        junit = f" --output-junit {shlex.quote(str(report))}" if ctest_supports_junit(ctest) else ""
        jobs = max(1, (os.cpu_count() or 2) // 2)
        script = (f"set -e; if [ ! -f {shlex.quote(str(build / 'CMakeCache.txt'))} ]; then "
                  f"cmake -S {shlex.quote(str(cwd))} -B {shlex.quote(str(build))} -DCMAKE_BUILD_TYPE=Debug; fi; "
                  f"cmake --build {shlex.quote(str(build))} -j {jobs}; "
                  f"cd {shlex.quote(str(build))} && {shlex.quote(ctest)} --output-on-failure{junit}{selection}")
        return PlannedRun(bash_argv(script), env, report)              # Linux: ["/bin/bash", "-c", script]

    if name == "phpunit":
        report = artifacts / "phpunit-junit.xml"
        report.unlink(missing_ok=True)
        command = [*tool, "--log-junit", str(report)]
        names = [_id_name(i).split(" with data set")[0] for i in test_ids]
        id_files = sorted({i.split("::", 1)[0] for i in test_ids if "::" in i})
        targets = id_files or files
        if len(targets) == 1:
            command.append(targets[0])
        elif len(targets) > 1:
            names = names or [class_of_test_file(t) for t in targets]
        if names:
            command += ["--filter", "/" + "|".join(re.escape(n) for n in names) + "/"]
        return PlannedRun(command, env, report)

    if name == "rspec":
        report = artifacts / "rspec.json"
        report.unlink(missing_ok=True)
        command = [*tool, "--format", "progress", "--format", "json", "--out", str(report), "--no-color"]
        if test_ids:
            command += sorted({i.split("::", 1)[0] for i in test_ids if "::" in i})
            for test_id in test_ids:
                command += ["-e", _id_name(test_id)]
        else:
            command += files
        return PlannedRun(command, env, report)

    if name == "minitest":
        command = [*tool, "test"]
        targets = sorted({f for f in files}) if not test_ids else []
        if len(targets) == 1:
            command.append(f"TEST={targets[0]}")
        elif targets:
            command.append("TEST={" + ",".join(targets) + "}")
        if test_ids:
            names = [i.split("#", 1)[-1] for i in test_ids]
            command.append("TESTOPTS=--name=/" + "|".join(f"^{re.escape(n)}$" for n in names) + "/")
        return PlannedRun(command, env)

    if name == "mix":
        command = [*tool, "test", "--no-color"]
        if test_ids:
            command += sorted({i.split("::", 1)[0] for i in test_ids if "::" in i})
            for test_id in test_ids:
                command += ["--only", f"test:{_id_name(test_id)}"]
        else:
            command += files
        return PlannedRun(command, {**env, "MIX_ENV": "test"})

    if name == "julia":
        # the whole suite (Pkg.test runs test/runtests.jl in the package's test environment); the prelude gives a
        # sandboxed run a private depot for its compiled caches (the user's ~/.julia stays read-only)
        from engine.domains.computing.julia.scripts import with_prelude
        program = "using Pkg; Pkg.test()" if framework.extra.get("package") else \
            'include(joinpath("test", "runtests.jl"))'
        return PlannedRun([*tool, "--startup-file=no", "--history-file=no", "--color=no", f"--project={cwd}", "-e",
                           with_prelude(program)], env)

    if name == "swift":
        report = artifacts / "swift-xunit.xml"
        report.unlink(missing_ok=True)
        command = [*tool, "test", "--parallel", "--xunit-output", str(report)]
        patterns = [re.escape(i) for i in test_ids] or [re.escape(class_of_test_file(f)) for f in files]
        if patterns:
            command += ["--filter", "|".join(patterns)]
        return PlannedRun(command, env, report)

    if name in ("dart", "flutter"):
        command = [*tool, "test", "--machine"] if name == "flutter" else [*tool, "test", "--reporter", "json"]
        command += sorted({i.split("::", 1)[0] for i in test_ids if "::" in i}) or files
        if test_ids:
            command += ["--name", _alternation([_id_name(i) for i in test_ids])]
        return PlannedRun(command, env)

    if name == "deno":
        report = artifacts / "deno-junit.xml"
        report.unlink(missing_ok=True)
        command = [*tool, "test", "-A", "--no-prompt", f"--junit-path={report}"]
        command += sorted({i.split("::", 1)[0] for i in test_ids if "::" in i}) or files
        if test_ids:
            command += ["--filter", "/" + _alternation([_id_name(i) for i in test_ids]) + "/"]
        return PlannedRun(command, env, report)

    if name == "bun":
        report = artifacts / "bun-junit.xml"
        report.unlink(missing_ok=True)
        command = [*tool, "test", "--reporter=junit", f"--reporter-outfile={report}"]
        command += [f"./{f}" for f in (sorted({i.split("::", 1)[0] for i in test_ids if "::" in i}) or files)]
        if test_ids:
            command += ["-t", _alternation([_id_name(i).split(" > ")[-1] for i in test_ids])]
        return PlannedRun(command, env, report)

    if name == "bazel":
        targets = sorted({i.split("::", 1)[0] for i in test_ids}) if test_ids else list(packages)
        for relative in files if not test_ids else []:
            folder = Path(relative).parent.as_posix()
            targets.append("//:all" if folder == "." else f"//{folder}:all")
        command = [*tool, "test", "--test_output=errors", "--color=no", "--curses=no", "--",
                   *(sorted(set(targets)) or ["//..."])]
        return PlannedRun(command, env, _manifest(artifacts, ["bazel-testlogs/**/test.xml"]))

    if name == "jsworkspace":
        directories = sorted(set(packages) | {d for d in (package_of(f, framework.packages) for f in files) if d})
        if test_ids:
            by_name = {package_name: d for d, package_name in framework.packages.items()}
            directories = sorted({by_name.get(i.split("::", 1)[0], i.split("::", 1)[0]) for i in test_ids}
                                 & set(framework.packages))
        if files and not directories:
            return None
        directories = directories or sorted(framework.packages)
        lines = ["status=0"]
        for directory in directories:
            command = workspace_package_command(framework, directory)
            lines.append(f"echo {PACKAGE_MARK} begin {shlex.quote(directory)}; {shlex.join(command)}; code=$?; "
                         f"echo {PACKAGE_MARK} end {shlex.quote(directory)} $code; "
                         f"[ $code -ne 0 ] && status=1")
        lines.append("exit $status")
        return PlannedRun(bash_argv("\n".join(lines)), env)                # Linux: ["/bin/bash", "-c", script]
    return None


def workspace_package_command(framework: "Framework", directory: str) -> list[str]:
    package = framework.packages.get(directory, directory)
    runner = framework.tool
    root = framework.root
    if runner == "turbo":
        return [_local_or_path(root, "turbo"), "run", "test", f"--filter={package}"]
    if runner == "nx":
        return [_local_or_path(root, "nx"), "run", f"{package}:test"]
    if runner == "pnpm":
        return ["pnpm", "--filter", package, "test"]
    if runner == "yarn":
        return ["yarn", "workspace", package, "test"]
    if runner == "bun":
        return ["bun", "run", "--cwd", directory, "test"]
    return ["npm", "test", "-w", directory, "--if-present"]
