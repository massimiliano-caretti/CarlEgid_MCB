"""run_tests on real runners: a target that selects nothing is never green, the ids it prints can be asked again, and code
that does not start is reported under the file with the error (probe of 2026-12-26)."""

from __future__ import annotations

import asyncio
import shutil

import pytest

from engine.coding.analysis import start_errors
from engine.coding.assist import next_step
from engine.coding.strategies import test_targets as targets
from engine.coding.strategies.test_runner import TestSummary, plan_tests
from engine.coding.verification.frameworks.parse import parse_go_text

NODE = {"package.json": '{"name":"x","type":"module","scripts":{"test":"node --test"}}',
        "calc.js": "export const add = (a, b) => a - b;\n",
        "calc.test.js": "import test from 'node:test';\nimport assert from 'node:assert';\nimport {add} from './calc.js';\n"
                        "test('add works', () => assert.equal(add(2, 3), 5));\ntest('zero', () => assert.equal(add(0, 0), 0));\n"}
CARGO = {"Cargo.toml": '[package]\nname = "calc"\nversion = "0.1.0"\nedition = "2021"\n',
         "src/lib.rs": "pub fn div(a: i32, b: i32) -> i32 { a / b + 1 }\n#[cfg(test)]\nmod tests {\n    #[test]\n"
                       "    fn halves() { assert_eq!(super::div(4, 2), 2); }\n}\n",
         "tests/a.rs": "#[test]\nfn outer() { assert_eq!(calc::div(9, 3), 3); }\n"}
GO_TWO = """\
=== RUN   TestF
--- PASS: TestF (0.00s)
PASS
ok  \texample.com/c/a\t0.010s
# example.com/c/d [example.com/c/d.test]
d/d.go:3:23: cannot use "x" (untyped string constant) as int value in return statement
FAIL\texample.com/c/d [build failed]
=== RUN   TestF
=== RUN   TestF/neg
    x_test.go:7: got 2, want 1
--- FAIL: TestF (0.00s)
    --- FAIL: TestF/neg (0.00s)
FAIL
FAIL\texample.com/c/b\t0.009s
FAIL
"""


def project(root, files):
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


@pytest.fixture
def run(services, tmp_path):
    from engine.tools.code.tests import RunTestsTool
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    services.settings.agent.sandbox = "off"

    def call(files, target=""):
        root = project(tmp_path / "p", files)
        chat = services.conversations.create_conversation()
        context = ToolContext(conversation_id=chat["id"], model_name="m", services=services, emit=emit, project_root=root)
        return asyncio.run(RunTestsTool().run({"target": target} if target else {}, context))
    return call


needs_node = pytest.mark.skipif(not shutil.which("npm"), reason="npm is not installed")
needs_cargo = pytest.mark.skipif(not shutil.which("cargo"), reason="cargo is not installed")


@needs_cargo
def test_cargo_printed_ids_and_files_run_and_a_wrong_name_is_not_green(run):
    whole = run(CARGO)
    assert "0 passed, 2 failed" in whole.output                   # --no-fail-fast: both binaries
    for target, name in (("calc::tests::halves", "halves"), ("tests/a.rs", "outer"), ("src/lib.rs", "halves"),
                         ("a::outer", "outer")):
        result = run(CARGO, target)
        assert not result.ok and f"::{name}" in result.output and "1 failed" in result.output, (target, result.output)
    nothing = run(CARGO, "halve")                                 # cargo's own filter: a part of the name is enough
    assert "1 failed" in nothing.output
    nothing = run(CARGO, "nope")
    assert not nothing.ok and nothing.proves_nothing and "NO TEST MATCHES 'nope'" in nothing.output
    assert "halves" in nothing.output and "PASSED" not in nothing.output


@needs_node
def test_node_printed_ids_run_alone_and_a_wrong_name_is_not_green(run):
    assert "0 passed, 1 failed" in run(NODE, "calc.test.js::add works").output
    assert run(NODE, "zero").ok
    nothing = run(NODE, "calc.test.js::add work")
    assert not nothing.ok and "NO TEST MATCHES" in nothing.output and "add works" in nothing.output


@needs_node
def test_a_syntax_error_sends_to_the_broken_file_not_to_the_test(run):
    result = run({**NODE, "calc.js": "export const add = ;\n"})
    hint = next_step._failing_test_hint(result.output, {"read_file"})
    assert hint.startswith("calc.js:1 does not load (SyntaxError") and "read_file calc.js" in hint


def test_python_one_broken_file_does_not_hide_the_others(run, tmp_path):
    files = {"bad.py": "def f(:\n    pass\n", "test_bad.py": "import bad\ndef test_z(): pass\n",
             "test_good.py": "def test_x(): pass\ndef test_y(): assert 1 == 2\n"}
    result = run(files)
    assert "1 passed, 1 failed, 1 errors" in result.output, result.output
    assert str(tmp_path) not in result.output and "site-packages" not in result.output
    assert "bad.py:1 does not load" in next_step._failing_test_hint(result.output, {"read_file"})
    assert run(files, "test_x").ok
    for target in ("test_nope", "test_good.py::test_nope"):
        assert "NO TEST MATCHES" in run(files, target).output


def test_go_packages_with_one_test_name_stay_apart(tmp_path):
    outcome = parse_go_text(GO_TWO, "example.com/c")
    assert outcome.statuses == {"./a::TestF": "passed", "./d::[package]": "error", "./b::TestF": "failed"}
    assert outcome.failures["./b::TestF"] == "in TestF/neg:\nx_test.go:7: got 2, want 1"
    assert "cannot use" in outcome.failures["./d::[package]"]


def test_go_panic_keeps_only_the_frames_of_the_project(tmp_path):
    text = ("=== RUN   TestP\n--- FAIL: TestP (0.00s)\npanic: boom\ngoroutine 19 [running]:\ntesting.tRunner.func1()\n"
            f"\t/usr/go/src/testing/testing.go:2128 +0x329\nex.com/c.P(...)\n\t{tmp_path}/c.go:5\nFAIL\tex.com/c\t0.01s\n")
    assert parse_go_text(text, "ex.com/c", None, tmp_path).failures[".::TestP"] == "panic: boom\nc.go:5 ex.com/c.P(...)"


def test_go_targets(tmp_path):
    project(tmp_path, {"go.mod": "module ex.com/c\n", "b/x_test.go": "package b\n", "a/in/y.go": "package in\n"})
    expected = {"./b::TestF": ["-run", "^TestF$", "./b"], "?::TestF": ["-run", "^TestF$", "./..."], "b": ["./b"],
                "TestD/neg": ["-run", "^TestD$/^neg$", "./..."], "b/x_test.go": ["./b"], "a": ["./a/..."],
                "./b::[package]": ["./b"], "./...": ["./..."]}
    assert {t: targets.arguments("go", tmp_path, t) for t in expected} == expected


def test_names_for_the_javascript_runners(tmp_path):
    project(tmp_path, {"a.test.js": ""})
    chosen = {script: targets.arguments("npm", tmp_path, "a.test.js::adds (1)", script)
              for script in ("jest", "vitest run", "mocha", "custom")}
    assert chosen == {"jest": ["-t", "adds\\ \\(1\\)", "a.test.js"], "vitest run": ["-t", "adds\\ \\(1\\)", "a.test.js"],
                      "mocha": ["-g", "adds (1)", "a.test.js"], "custom": ["a.test.js"]}
    assert targets.arguments("npm", tmp_path, "a.test.js::a.test.js", "node --test") == ["a.test.js"]


def test_a_runner_whose_output_is_not_read_stays_trusted():
    assert not targets.nothing_ran("npm", TestSummary("npm"), "all good\n", "")
    assert not targets.nothing_ran("make", TestSummary("make"), "", "check")
    assert targets.nothing_ran("cargo", TestSummary("cargo"), "", "x")


@pytest.mark.parametrize("output, place", [
    ("-- Configuring done\nsrc/t.c:4:20: error: 'x' undeclared\n", ("src/t.c", 4)),
    ("src/a.ts(3,5): error TS2322: Type 'string'\n", ("src/a.ts", 3)),
    ("src/a.ts:3:5 - error TS2322: Type 'string'\n", ("src/a.ts", 3)),
    ("src/A.java:7: error: ';' expected\n", ("src/A.java", 7)),
    ("error[E0308]: mismatched types\n --> src/lib.rs:3:5\n", ("src/lib.rs", 3)),
    ("test_a.py:1: in <module>\n    import a\na.py:9: in <module>\nE   NameError: name 'x' is not defined\n", ("a.py", 9)),
])
def test_the_place_of_code_that_does_not_start(output, place):
    error = start_errors.find(output)
    assert (error.path, error.line) == place


@pytest.mark.parametrize("output", [
    "[1] tests/test_a.py::test_x\nE   assert 1 == 2\ntests/test_a.py:4: in test_x\n",
    "tests/test_a.py:4: in test_x\na.py:2: in f\nE   TypeError: bad\n",
    'File "<string>", line 1\n    def f(:\nSyntaxError: invalid syntax\n',
])
def test_a_test_that_ran_is_not_code_that_does_not_start(output):
    assert start_errors.find(output) is None


def test_short_paths_touch_only_the_project(tmp_path):
    text = f"at file://{tmp_path}/src/a.js:3 and {tmp_path}2/b.js and /usr{tmp_path}/c.js"
    assert start_errors.short_paths(text, tmp_path) == f"at src/a.js:3 and {tmp_path}2/b.js and /usr{tmp_path}/c.js"


def test_plans_do_not_stop_at_the_first_broken_file(tmp_path):
    project(tmp_path, {"test_a.py": "def test_a(): pass\n"})
    assert targets.KEEP_COLLECTING in plan_tests(tmp_path, "", "python", tmp_path / "j.xml").command
