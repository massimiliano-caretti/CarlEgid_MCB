"""Tests that import compiled TypeScript run after the build (engine/coding/strategies/build_first.py)."""

import json
import os
import shutil
from types import SimpleNamespace

import pytest

from engine.coding.strategies import build_first
from engine.coding.strategies.test_runner import plan_tests
from engine.coding.verification.frameworks.plan import plan_run

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the build is put first with bash")


@pytest.fixture
def project(tmp_path, monkeypatch):
    files = {"tsconfig.json": '{\n  // "outDir": "old",\n  "compilerOptions": {\n    "outDir": "./build"\n  }\n}',
             "package.json": "{}", "src/a.ts": "export const a = 1;\n",
             "test/a.test.mjs": 'import { a } from "../build/src/a.js";\n'}
    for path, text in files.items():
        (tmp_path / path).parent.mkdir(exist_ok=True)
        (tmp_path / path).write_text(text)
    monkeypatch.setattr(build_first.shutil, "which", lambda name: f"/bin/{name}")
    return tmp_path


TESTS = ["test/a.test.mjs"]


def _output(project, age_s):
    built = project / "build/src/a.js"
    built.parent.mkdir(parents=True, exist_ok=True)
    built.write_text("export const a = 1;\n")
    when = max((project / name).stat().st_mtime for name in ("src/a.ts", "tsconfig.json", "package.json")) - age_s
    os.utime(built, (when, when))


def test_the_build_comes_first_when_its_output_is_missing_or_old(project):
    assert build_first.build_needed(project, TESTS) == ["/bin/tsc", "-p", "."]
    _output(project, age_s=60)
    assert build_first.build_needed(project, TESTS) == ["/bin/tsc", "-p", "."]
    _output(project, age_s=-60)
    assert build_first.build_needed(project, TESTS) == []


def test_the_projects_own_build_wins(project):
    (project / "package.json").write_text(json.dumps({"scripts": {"build": "tsc -b"}}))
    assert build_first.build_needed(project, TESTS) == ["npm", "run", "build", "--silent"]


def test_no_build_for_tests_that_do_not_need_it(project, monkeypatch):
    (project / "test/a.test.mjs").write_text('import { a } from "../src/a.js";\nimport "../building/x.js";\n')
    assert build_first.build_needed(project, TESTS) == []
    assert build_first.with_build(["node", "--test"], project, TESTS) == ["node", "--test"]
    (project / "tsconfig.json").write_text('{"compilerOptions": {"outDir": "."}}')
    assert build_first.build_needed(project, TESTS) == []
    (project / "tsconfig.json").unlink()
    assert build_first.build_needed(project, TESTS) == []


def test_without_a_compiler_the_command_is_as_before(project, monkeypatch):
    monkeypatch.setattr(build_first.shutil, "which", lambda name: None)
    assert build_first.with_build(["node", "--test"], project, TESTS) == ["node", "--test"]


def test_npm_test_that_builds_is_left_alone(project):
    for scripts, builds in (({"test": "node --test"}, False), ({"test": "tsc -p . && node --test"}, True),
                            ({"test": "node --test", "pretest": "make"}, True)):
        (project / "package.json").write_text(json.dumps({"scripts": scripts}))
        plan = plan_tests(project, "", "python", project / "junit.xml")
        assert plan.framework == "npm" and (plan.command[0] == "npm") is builds
        assert plan.command[-3:] == ["npm", "test", "--silent"]


@pytest.mark.skipif(not (shutil.which("tsc") and shutil.which("node")), reason="needs tsc and node")
def test_both_runners_judge_the_code_as_it_is_now(tmp_path):
    import subprocess
    (tmp_path / "src").mkdir()
    (tmp_path / "tsconfig.json").write_text(json.dumps({"compilerOptions": {
        "target": "ES2022", "module": "NodeNext", "outDir": "build", "rootDir": ".", "types": []}, "include": ["src"]}))
    (tmp_path / "package.json").write_text('{"type": "module"}')
    (tmp_path / "a.test.mjs").write_text(
        'import { test } from "node:test";\nimport assert from "node:assert/strict";\n'
        'import { a } from "./build/src/a.js";\ntest("it\'s $a", () => assert.equal(a, 2));\n')
    for source, expected in (("export const a: number = 2;\n", 0), ("export const a: number = 3;\n", 1),
                             ("export const a: number = 'x';\n", 2)):
        (tmp_path / "src/a.ts").write_text(source)
        plans = [plan_tests(tmp_path, "", "python", tmp_path / "j.xml"),
                 plan_run(SimpleNamespace(name="node", root=tmp_path), tmp_path, tmp_path / "artifacts",
                          test_ids=["a.test.mjs::it's $a"])]
        for plan in plans:
            shutil.rmtree(tmp_path / "build", ignore_errors=True)
            run = subprocess.run(plan.command, cwd=tmp_path, capture_output=True, text=True, timeout=60)
            assert run.returncode == expected, run.stdout + run.stderr
            assert (expected == 2) is ("error TS2322" in run.stdout)
