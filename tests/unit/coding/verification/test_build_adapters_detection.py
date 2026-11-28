"""
Build/test adapters (engine/coding/verification/build_adapters.py): detection on synthetic project trees (fake
tools on PATH, the only_fake_path fixture of conftest.py: nothing real is run for them), commands for a selection,
missing-tool reporting, container-only setups (never started), monorepo package mapping (JS workspaces with
dependants, uv / cargo / go workspaces), test categories, and probing plans that never write into the project.
"""

from __future__ import annotations

import asyncio
import json
import sys


from engine.coding.verification import build_adapters as ba
from engine.coding.verification import frameworks as fw
from engine.coding.verification.frameworks import Framework

from tests.support.fake_build_tools import fake_tool, write


# --------------------------------------------------------------------------- #
# Detection and commands (fake tools on PATH)
# --------------------------------------------------------------------------- #

def test_detection_of_each_ecosystem(tmp_path, only_fake_path):
    bin_dir = only_fake_path
    for tool in ("mvn", "gradle", "dotnet", "swift", "dart", "flutter", "mix", "php", "rspec", "rake", "bazel",
                 "deno", "bun", "pnpm", "cmake", "ctest", "make", "go", "node", "npm"):
        fake_tool(bin_dir, tool)
    cases = {
        "maven": {"pom.xml": "<project><modules><module>core</module></modules></project>", "core/pom.xml": "<project/>"},
        "gradle": {"settings.gradle": "include ':app', ':lib'\n", "build.gradle": "", "app/build.gradle": "", "lib/x": ""},
        "dotnet": {"Calc.sln": "", "Calc.Tests/Calc.Tests.csproj":
                   '<Project Sdk="Microsoft.NET.Sdk"><ItemGroup><PackageReference Include="Microsoft.NET.Test.Sdk" '
                   'Version="17.9.0" /></ItemGroup></Project>', "Calc/Calc.csproj": '<Project Sdk="Microsoft.NET.Sdk"/>'},
        "swift": {"Package.swift": "// swift-tools-version:5.9\n"},
        "dart": {"pubspec.yaml": "name: calc\n", "test/calc_test.dart": ""},
        "flutter": {"pubspec.yaml": "name: app\ndependencies:\n  flutter:\n    sdk: flutter\n"},
        "mix": {"mix.exs": "defmodule Calc.MixProject do\nend\n"},
        "phpunit": {"phpunit.xml.dist": "<phpunit/>", "composer.json": "{}", "vendor/bin/phpunit": "#!/usr/bin/env php"},
        "rspec": {".rspec": "--require spec_helper\n", "spec/calc_spec.rb": ""},
        "minitest": {"Rakefile": "require 'rake/testtask'\n", "test/calc_test.rb": ""},
        "bazel": {"MODULE.bazel": "", "calc/BUILD": "", "calc/calc_test.py": ""},
        "deno": {"deno.json": "{}", "main_test.ts": ""},
        "bun": {"bun.lock": "", "package.json": '{"name": "x"}', "math.test.ts": ""},
        "ctest": {"CMakeLists.txt": "project(calc C)\nenable_testing()\nadd_test(NAME adds COMMAND calc_test)\n"},
        "make": {"Makefile": "all:\n\techo hi\n\ncheck: all\n\t./run_checks.sh\n"},
        "jsworkspace": {"package.json": '{"name": "mono", "private": true, "scripts": {"test": "pnpm -r test"}}',
                        "pnpm-workspace.yaml": "packages:\n  - 'packages/*'\n",
                        "packages/a/package.json": '{"name": "@m/a"}',
                        "packages/b/package.json": '{"name": "@m/b", "scripts": {"test": "node --test"}, '
                                                   '"dependencies": {"@m/a": "workspace:*"}}'},
        "go": {"go.work": "go 1.22\n\nuse (\n\t./api\n\t./lib\n)\n", "api/go.mod": "module example.com/api\n",
               "lib/go.mod": "module example.com/lib\n"},
    }
    for expected, files in cases.items():
        root = write(tmp_path / expected, files)
        detection = fw.detect(root, sys.executable)
        assert detection.framework is not None, (expected, detection.missing)
        assert detection.framework.name == expected, (expected, detection.framework.name)
    assert fw.detect(tmp_path / "maven", sys.executable).framework.extra["modules"] == ["core"]
    assert fw.detect(tmp_path / "gradle", sys.executable).framework.extra["subprojects"] == ["app", "lib"]
    assert fw.detect(tmp_path / "dotnet", sys.executable).framework.extra["projects"] == ["Calc.Tests/Calc.Tests.csproj"]
    assert fw.detect(tmp_path / "jsworkspace", sys.executable).framework.packages == {"packages/b": "@m/b"}
    assert fw.detect(tmp_path / "go", sys.executable).framework.extra["go_modules"] == {
        "example.com/api": "api", "example.com/lib": "lib"}
    # existing frameworks keep their behaviour
    plain = write(tmp_path / "plain", {"package.json": '{"scripts": {"test": "mocha"}}'})
    assert fw.detect_framework(plain, sys.executable).name == "npm"


def test_commands_for_selections(tmp_path, only_fake_path):
    art = tmp_path / "art"
    root = write(tmp_path / "p", {"x": ""})

    def plan(framework, **kw):
        return fw.plan_run(framework, root, art, **kw).command

    assert plan(Framework("maven", root, tool="mvn"), files=["src/test/java/com/x/CalcTest.java"]) == [
        "mvn", "-B", "--no-transfer-progress", "test", "-DtrimStackTrace=true", "-Dsurefire.useFile=false",
        "-Dtest=CalcTest", "-Dsurefire.failIfNoSpecifiedTests=false", "-DfailIfNoTests=false", "-Dit.test=CalcTest"]
    assert "-Dtest=com.x.CalcTest#adds" in plan(Framework("maven", root, tool="mvn"), test_ids=["com.x.CalcTest::adds"])
    assert "verify" in plan(Framework("maven", root, tool="mvn", include_slow=True))
    assert ["-pl", "core", "-am"] == plan(Framework("maven", root, tool="mvn"), packages=["core"])[-4:-1]
    gradle = plan(Framework("gradle", root, tool="gradle"), test_ids=["com.x.CalcTest::adds"])
    assert gradle[:2] == ["gradle", "test"] and gradle[-2:] == ["--tests", "com.x.CalcTest.adds"]
    assert plan(Framework("gradle", root, tool="gradle"), packages=["app"])[1] == ":app:test"
    dotnet = plan(Framework("dotnet", root, tool="dotnet"), test_ids=["Calc.Tests.CalcTests::Subtracts(a: 3, b: 2)"])
    assert dotnet[-2:] == ["--filter", "FullyQualifiedName~Calc.Tests.CalcTests.Subtracts"] and "trx" in dotnet
    php = plan(Framework("phpunit", root, tool="phpunit"), test_ids=["tests/CalcTest.php::testSub with data set #1"])
    assert "tests/CalcTest.php" in php and php[-2:] == ["--filter", "/testSub/"]
    rspec = plan(Framework("rspec", root, tool="bundle exec rspec"), test_ids=["spec/calc_spec.rb::Calc subtracts"])
    assert rspec[:3] == ["bundle", "exec", "rspec"] and rspec[-3:] == ["spec/calc_spec.rb", "-e", "Calc subtracts"]
    assert plan(Framework("minitest", root, tool="rake"), files=["test/calc_test.rb"])[-1] == "TEST=test/calc_test.rb"
    mix = plan(Framework("mix", root, tool="mix"), test_ids=["test/calc_test.exs::test subtracts numbers"])
    assert mix[-3:] == ["test/calc_test.exs", "--only", "test:test subtracts numbers"]
    assert plan(Framework("swift", root, tool="swift"), test_ids=["CalcTests/testSub"])[-2:] == ["--filter", "CalcTests/testSub"]
    dart = plan(Framework("dart", root, tool="dart"), test_ids=["test/calc_test.dart::calc subtracts"])
    assert dart == ["dart", "test", "--reporter", "json", "test/calc_test.dart", "--name", "^(calc\\ subtracts)$"]
    assert plan(Framework("flutter", root, tool="flutter"))[:3] == ["flutter", "test", "--machine"]
    deno = plan(Framework("deno", root, tool="deno"), files=["main_test.ts"])
    assert deno[:2] == ["deno", "test"] and deno[-1] == "main_test.ts" and any(a.startswith("--junit-path=") for a in deno)
    bun = plan(Framework("bun", root, tool="bun"), test_ids=["math.test.ts::math > subtracts"])
    assert bun[-3:] == ["./math.test.ts", "-t", "^(subtracts)$"]
    assert plan(Framework("bazel", root, tool="bazel"), files=["calc/calc_test.py"])[-1] == "//calc:all"
    assert plan(Framework("bazel", root, tool="bazel"))[-1] == "//..."
    ctest = plan(Framework("ctest", root, tool="ctest"), test_ids=["ctest::subtracts"])
    assert ctest[:2] == ["/bin/bash", "-c"] and "-R '^(subtracts)$'" in ctest[2] and "cmake --build" in ctest[2]
    workspace = Framework("jsworkspace", root, tool="pnpm", package_manager="pnpm",
                          packages={"packages/b": "@m/b", "packages/c": "@m/c"})
    script = plan(workspace, packages=["packages/b"])[2]
    assert "pnpm --filter @m/b test" in script and "@m/c" not in script
    assert "@m/c" in plan(workspace)[2]                                   # whole suite: every package
    # runners that cannot select: None (the caller runs the whole suite)
    assert fw.plan_run(Framework("make", root, tool="make", command="make test"), root, art, files=["a.c"]) is None
    assert fw.plan_run(Framework("container", root), root, art) is None


def test_missing_tools_and_containers_are_reported(tmp_path, only_fake_path):
    from engine.coding.strategies.test_runner import NoTests, plan_tests

    java = write(tmp_path / "java", {"pom.xml": "<project/>", "gradlew": "#!/bin/sh\n", "build.gradle": ""})
    detection = fw.detect(java, sys.executable)
    assert detection.framework is None
    assert any("mvn is not installed" in m for m in detection.missing)
    assert any("gradle is not installed" in m and "would download" in m for m in detection.missing)
    reason = fw.no_framework_reason(java, sys.executable)
    assert "Missing tools" in reason and "nothing is installed automatically" in reason
    why = NoTests()
    assert plan_tests(java, "", sys.executable, tmp_path / "j.xml", why) is None
    assert "mvn is not installed" in why.reason

    compose = write(tmp_path / "compose", {"docker-compose.yml": "services:\n  app:\n    image: python:3.12\n"
                                                                 "  tests:\n    build: .\n    command: pytest -q\n"})
    detection = fw.detect(compose, sys.executable)
    assert detection.framework is None and detection.container is not None
    assert "docker compose -f docker-compose.yml run --rm tests" in detection.explain()
    assert "never starts containers" in detection.explain()

    fake_tool(only_fake_path, "npm", "import sys\nopen(sys.argv[0] + '.ran', 'w').write('x')\n")
    dockerized = write(tmp_path / "dockerized", {"package.json": '{"scripts": {"test": "docker compose run --rm api npm test"}}'})
    assert fw.detect_framework(dockerized, sys.executable) is None                # never run: it starts containers
    why = NoTests()
    assert plan_tests(dockerized, "", sys.executable, tmp_path / "d.xml", why) is None
    assert "container" in why.reason and "docker compose run" in why.reason

    devcontainer = write(tmp_path / "dev", {".devcontainer/devcontainer.json":
                                            '// comment\n{"image": "mcr.microsoft.com/devcontainers/python:3.12",'
                                            ' "postAttachCommand": "make test",}'})
    info = ba.detect_container(devcontainer)
    assert info.command == "make test" and "python:3.12" in info.source


def test_wrapper_used_only_with_downloaded_distribution(tmp_path, only_fake_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    root = write(tmp_path / "g", {"build.gradle": "", "gradlew": "#!/bin/sh\n"})
    assert fw.detect_framework(root, sys.executable) is None
    write(home, {".gradle/wrapper/dists/gradle-8.7-bin/x/gradle-8.7/bin/gradle": ""})
    fw._detection_cache.clear()
    framework = fw.detect_framework(root, sys.executable)
    assert framework.name == "gradle" and framework.tool == str(root / "gradlew")


# --------------------------------------------------------------------------- #
# Monorepos and impact selection
# --------------------------------------------------------------------------- #

def test_monorepo_package_mapping(tmp_path):
    root = write(tmp_path / "mono", {
        "package.json": '{"private": true, "workspaces": ["packages/*", "apps/*"]}',
        "packages/core/package.json": '{"name": "@m/core"}',
        "packages/core/src/sum.ts": "export const sum = 1\n",
        "packages/ui/package.json": '{"name": "@m/ui", "scripts": {"test": "vitest run"}, "dependencies": {"@m/core": "*"}}',
        "apps/web/package.json": '{"name": "web", "scripts": {"test": "jest"}, "dependencies": {"@m/ui": "*"}}',
        "apps/api/package.json": '{"name": "api", "scripts": {"test": "jest"}}',
        "pyproject.toml": "[tool.uv.workspace]\nmembers = [\"py/*\"]\nexclude = [\"py/old\"]\n",
        "py/svc/pyproject.toml": "[project]\nname='svc'\n", "py/old/pyproject.toml": "",
        "Cargo.toml": "[workspace]\nmembers = [\"crates/*\"]\n", "crates/a/Cargo.toml": "[package]\nname='a'\n",
        "go.work": "go 1.22\nuse ./gosvc\n", "gosvc/go.mod": "module example.com/gosvc\n",
    })
    assert ba.workspace_packages(root) == {"apps/api": "js", "apps/web": "js", "packages/core": "js",
                                           "packages/ui": "js", "py/svc": "uv", "crates/a": "cargo", "gosvc": "go"}
    assert ba.package_of("packages/core/src/sum.ts", ba.workspace_packages(root)) == "packages/core"
    assert ba.package_of("README.md", ba.workspace_packages(root)) is None
    framework = Framework("jsworkspace", root, tool="npm", package_manager="npm",
                          packages={"packages/ui": "@m/ui", "apps/web": "web", "apps/api": "api"})
    # a library without tests: the packages depending on it, transitively (affected), not the unrelated ones
    files, packages, full, reasons = ba.adapter_selection(root, ["packages/core/src/sum.ts"], framework)
    assert packages == ["apps/web", "packages/ui"] and not full and reasons["apps/web"] == "depends on packages/core"
    files, packages, full, _ = ba.adapter_selection(root, ["apps/api/src/server.ts"], framework)
    assert packages == ["apps/api"] and not full
    _, _, full, _ = ba.adapter_selection(root, ["tsconfig.json"], framework)
    assert full


def test_impact_selection_for_adapters(tmp_path):
    from engine.coding.verification.impact import count_test_files, select_tests

    root = write(tmp_path / "jvm", {
        "pom.xml": "<project><modules><module>core</module></modules></project>",
        "core/pom.xml": "<project/>",
        "core/src/main/java/com/x/Calc.java": "class Calc {}",
        "core/src/main/java/com/x/Util.java": "class Util {}",
        "core/src/test/java/com/x/CalcTest.java": "class CalcTest {}",
        "core/src/test/java/com/x/CalcIT.java": "class CalcIT {}",
    })
    maven = Framework("maven", root, tool="mvn")
    selection = select_tests(root, ["core/src/main/java/com/x/Calc.java"], "maven", "", maven)
    assert selection.files == ["core/src/test/java/com/x/CalcIT.java", "core/src/test/java/com/x/CalcTest.java"]
    selection = select_tests(root, ["core/src/main/java/com/x/Util.java"], "maven", "", maven)
    assert selection.packages == ["core"] and not selection.full                  # no test by name: its module
    assert select_tests(root, ["pom.xml"], "maven", "", maven).full
    assert count_test_files(root, "maven") == 2
    dart_root = write(tmp_path / "dart", {"pubspec.yaml": "name: c\n", "lib/calc.dart": "", "test/calc_test.dart": ""})
    selection = select_tests(dart_root, ["lib/calc.dart"], "dart", "", Framework("dart", dart_root, tool="dart"))
    assert selection.files == ["test/calc_test.dart"]
    selection = select_tests(dart_root, ["lib/other.dart"], "dart", "", Framework("dart", dart_root, tool="dart"))
    assert selection.full                                                       # nothing related by name: whole suite
    make = select_tests(root, ["a.c"], "make", "", Framework("make", root, command="make test"))
    assert make.full


# --------------------------------------------------------------------------- #
# Test categories
# --------------------------------------------------------------------------- #

def test_categories_and_slow_test_filter(tmp_path):
    root = write(tmp_path / "cat", {
        "tests/unit/test_calc.py": "def test_a():\n    pass\n",
        "tests/integration/test_db.py": "def test_db():\n    pass\n",
        "tests/test_api.py": "import pytest\n\n@pytest.mark.integration\ndef test_api():\n    pass\n",
        "tests/test_flow.py": "import pytest\npytestmark = pytest.mark.e2e\n",
        "e2e/login.spec.ts": "", "src/calc.e2e.ts": "", "src/calc.test.ts": "",
        "src/test/java/CalcIT.java": "", "src/integrationTest/java/DbTest.java": "",
        "build.gradle": "sourceSets {\n  integrationTest {\n  }\n}\n",
        "jest.config.json": json.dumps({"projects": [{"displayName": "unit", "testMatch": ["<rootDir>/src/**/*.test.ts"]},
                                                     {"displayName": "integration", "roots": ["<rootDir>/itest"]}]}),
        "itest/db.test.ts": "",
    })
    markers = ba.configured_categories(root)
    assert markers["itest/"] == "integration" and markers["src/integrationTest/"] == "integration"
    expected = {"tests/unit/test_calc.py": "unit", "tests/integration/test_db.py": "integration",
                "tests/test_api.py": "integration", "tests/test_flow.py": "e2e", "e2e/login.spec.ts": "e2e",
                "src/calc.e2e.ts": "e2e", "src/calc.test.ts": "unit", "src/test/java/CalcIT.java": "integration",
                "src/integrationTest/java/DbTest.java": "integration", "itest/db.test.ts": "integration"}
    for relative, category in expected.items():
        assert ba.test_category(root, relative, markers) == category, relative
    files = list(expected)
    kept, deferred = ba.filter_slow_tests(root, files, ["src/calc.ts"], include_slow=False)
    assert set(kept) == {"tests/unit/test_calc.py", "src/calc.test.ts"}
    kept, _ = ba.filter_slow_tests(root, files, ["tests/integration/test_db.py"], include_slow=False)
    assert "tests/integration/test_db.py" in kept                                # the change touches it
    kept, deferred = ba.filter_slow_tests(root, files, [], include_slow=True)
    assert kept == files and not deferred


def test_verification_session_defers_integration_tests_until_thorough(tmp_path):
    from engine.coding.verification import VerificationSession

    root = write(tmp_path / "proj", {
        "pytest.ini": "[pytest]\n", "calc.py": "def add(a, b):\n    return a + b\n",
        "tests/test_calc.py": "from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n",
        "tests/integration/test_calc_db.py": "from calc import add\n\ndef test_db():\n    assert add(1, 1) == 2\n"})
    for level, expected in (("standard", ["tests/test_calc.py"]),
                            ("thorough", ["tests/integration/test_calc_db.py", "tests/test_calc.py"])):
        session = VerificationSession(root, level=level, python=sys.executable, store_dir=tmp_path / f"s-{level}",
                                      work_dir=tmp_path / f"w-{level}")
        asyncio.run(session.framework())
        selection = asyncio.run(session._selection_for(["calc.py"]))
        assert selection.files == expected, level
        session.cleanup()


def test_probing_plans_never_write_into_the_project(tmp_path, only_fake_path):
    from engine.coding.workspace.project import project_profile
    from engine.coding.strategies.test_runner import plan_tests

    fake_tool(only_fake_path, "mvn")
    root = write(tmp_path / "jvm", {"pom.xml": "<project/>"})
    before = sorted(p.name for p in root.iterdir())
    plan = plan_tests(root, "", "python", root / ".x")
    assert plan is not None and plan.framework == "maven" and plan.adapter is not None
    assert "maven (use run_tests)" in project_profile(root)
    assert sorted(p.name for p in root.iterdir()) == before
