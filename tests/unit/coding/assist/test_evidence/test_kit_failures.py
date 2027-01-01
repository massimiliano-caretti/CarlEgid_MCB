"""
agent.test_evidence, the kit and the failures (kit.py, failures.py):

  - the runner is read from the project's files (pytest, node:test, jest, vitest, go, cargo; mocha / ava: no kit)
  - the test file: the one the request names, else the project's tests folder; the import line per language and
    module system; batches of 8 tests; the "the code is the reference" paragraph only for pins-current requests
  - node's TAP block keeps location (the assertion's line), message, expected, actual and operator; drops the stack
  - tap_summary counts passed / failed like the parser and gives None for output that is not TAP
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.coding.assist.test_evidence import kit as K
from engine.coding.assist.test_evidence.api import javascript_api, python_api
from engine.coding.assist.test_evidence.failures import is_tap, legible_block, tap_summary

TAP = """TAP version 13
# Subtest: adds
not ok 1 - adds
  ---
  duration_ms: 5.765411
  type: 'test'
  location: '{root}/test/a.test.mjs:3:1'
  failureType: 'testCodeFailure'
  error: |-
    Expected values to be strictly deep-equal:
    + actual - expected

      {{
    +   a: 1
    -   a: 2
      }}

  code: 'ERR_ASSERTION'
  name: 'AssertionError'
  expected:
    a: 2
  actual:
    a: 1
  operator: 'deepStrictEqual'
  stack: |-
    TestContext.<anonymous> (file://{root}/test/a.test.mjs:5:29)
    Test.runInAsyncScope (node:async_hooks:214:14)
  ...
# Subtest: ok
ok 2 - ok
  ---
  duration_ms: 0.264468
  type: 'test'
  ...
1..2
# tests 2
# pass 1
# fail 1
"""


def test_the_runner_is_read_from_the_project_files(tmp_path):
    assert K.runner_of(tmp_path) == ""
    (tmp_path / "conftest.py").write_text("")
    assert K.runner_of(tmp_path) == "pytest"
    for deps, runner in (({}, "node"), ({"jest": "^29"}, "jest"), ({"vitest": "^1"}, "vitest"), ({"mocha": "^10"}, "")):
        (tmp_path / "package.json").write_text(json.dumps({"devDependencies": deps}))
        assert K.runner_of(tmp_path) == runner, deps
    (tmp_path / "package.json").unlink()
    (tmp_path / "conftest.py").unlink()
    (tmp_path / "go.mod").write_text("module x\n")
    assert K.runner_of(tmp_path) == "go"


def test_the_import_line_follows_the_language_and_the_module_system():
    py = python_api("wallet/ledger.py", "class Ledger:\n    pass\n\ndef total(x):\n    return x\n")
    assert K.import_line(py, "tests/test_ledger.py") == "from wallet.ledger import total, Ledger"
    esm = javascript_api("src/validate.js", "export function check(x) { return x; }\n")
    assert K.import_line(esm, "test/validate.test.mjs") == 'import { check } from "../src/validate.js";'
    cjs = javascript_api("lib/sum.js", "function sum(a, b) { return a + b; }\nmodule.exports = { sum };\n")
    assert K.import_line(cjs, "sum.test.js") == 'const { sum } = require("./lib/sum.js");'


def test_the_kit_names_the_runner_the_file_the_import_and_the_batches(tmp_path):
    (tmp_path / "package.json").write_text("{}")
    api = javascript_api("src/validate.js", "export function check(x) { return x; }\n")
    request = "Write tests for src/validate.js in test/validate.test.mjs. The tests must pass on the current code."
    note = K.kit_note(tmp_path, request, [api], pins_current=True)
    assert "node:test" in note and "test/validate.test.mjs" in note and "NO propertyVal" in note
    assert 'import { check } from "../src/validate.js";' in note and f"{K.BATCH} tests at most" in note
    assert "the code is right and the test is wrong" in note
    assert "the code is right" not in K.kit_note(tmp_path, "Add tests for once().", [api], pins_current=False)
    (tmp_path / "package.json").write_text(json.dumps({"devDependencies": {"mocha": "^10"}}))
    assert K.kit_note(tmp_path, request, [api], pins_current=True) == ""


def test_the_default_test_file_follows_the_runner(tmp_path):
    api = python_api("wallet/ledger.py", "def total(x):\n    return x\n")
    assert K.test_file_of("Write tests for the ledger.", tmp_path, [api], "pytest").endswith("test_ledger.py")
    js = javascript_api("src/emitter.js", "export function on(x) { return x; }\n")
    assert K.test_file_of("Add tests.", tmp_path, [js], "node").endswith("emitter.test.mjs")


def test_a_tap_block_keeps_location_message_expected_and_actual(tmp_path):
    output = TAP.format(root=tmp_path)
    block = output.split("not ok 1 - adds\n", 1)[1].split("# Subtest: ok", 1)[0]
    text = legible_block(block, tmp_path)
    assert "at test/a.test.mjs:5 (the test starts at line 3)" in text
    assert "Expected values to be strictly deep-equal" in text
    assert "expected:" in text and "a: 2" in text and "actual:" in text and "a: 1" in text
    assert "deepStrictEqual" in text
    assert "duration_ms" not in text and "runInAsyncScope" not in text and "ERR_ASSERTION" not in text


def test_tap_summary_counts_and_keeps_the_values_and_ignores_other_output(tmp_path):
    (tmp_path / "test").mkdir()
    (tmp_path / "test" / "a.test.mjs").write_text("// test\n")
    summary = tap_summary("node", 1, TAP.format(root=tmp_path), Path(tmp_path))
    assert summary is not None and summary.passed == 1 and summary.failed == 1
    details = " ".join(str(failure) for failure in summary.failures)
    assert "a: 2" in details and "a: 1" in details
    assert not is_tap("PASS src/a.test.js\n  ✓ adds") and tap_summary("npm", 0, "PASS all good", tmp_path) is None
