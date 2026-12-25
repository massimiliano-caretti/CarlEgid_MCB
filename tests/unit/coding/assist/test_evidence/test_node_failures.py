"""
What run_tests shows of a failing JavaScript run (failures.node_summary, test_runner.summarize_output, next_step).

The outputs are the ones node 22 prints for one small suite, in its TAP and spec reporters; jest's is its usual text.
"""

from __future__ import annotations

from engine.coding.assist.next_step import first_failing_test
from engine.coding.assist.test_evidence.failures import node_summary
from engine.coding.strategies.test_runner import PRINTED_HEADER, format_summary, summarize_output

TAP = """TAP version 13
# DEBUG value 3
# node:internal/modules/esm/resolve:275
# Error [ERR_MODULE_NOT_FOUND]: Cannot find module '{root}/src/none.mjs' imported from {root}/test/b.test.mjs
#     at finalizeResolution (node:internal/modules/esm/resolve:275:11)
# Node.js v22.22.1
# Subtest: format money
not ok 1 - format money
  ---
  duration_ms: 12.6
  type: 'test'
  location: '{root}/test/a.test.mjs:2:1'
  failureType: 'testCodeFailure'
  error: |-
    Expected values to be strictly equal:

    '€3.00' !== '3.00 €'

  code: 'ERR_ASSERTION'
  name: 'AssertionError'
  expected: '3.00 €'
  actual: '€3.00'
  operator: 'strictEqual'
  stack: |-
    TestContext.<anonymous> (file://{root}/test/a.test.mjs:4:65)
    Test.runInAsyncScope (node:async_hooks:214:14)
  ...
# Subtest: test/b.test.mjs
not ok 2 - test/b.test.mjs
  ---
  duration_ms: 396.4
  type: 'test'
  location: '{root}/test/b.test.mjs:1:1'
  failureType: 'testCodeFailure'
  error: 'test failed'
  code: 'ERR_TEST_FAILURE'
  ...
1..2
# tests 2
# pass 0
# fail 2
# duration_ms 598.0
"""
SPEC = """DEBUG value 3
✖ format money (14.0ms)
✔ fine (0.6ms)
ℹ tests 2
ℹ pass 1
ℹ fail 1
ℹ cancelled 0
ℹ duration_ms 598.0

✖ failing tests:

test at test/a.test.mjs:2:1
✖ format money (14.0ms)
  AssertionError [ERR_ASSERTION]: Expected values to be strictly equal:

  '€3.00' !== '3.00 €'

      at TestContext.<anonymous> (file:///p/test/a.test.mjs:4:65)
      at Test.runInAsyncScope (node:async_hooks:214:14) {
    generatedMessage: true,
    code: 'ERR_ASSERTION',
    actual: '€3.00',
    expected: '3.00 €',
    operator: 'strictEqual',
    diff: 'simple'
  }
"""
JEST = """FAIL test/money.test.js
  ● formats money

    expect(received).toBe(expected) // Object.is equality

    Expected: "3.00 €"
    Received: "€3.00"

      at Object.<anonymous> (test/money.test.js:4:20)
"""


def test_the_tap_run_gives_place_message_and_values(tmp_path):
    text = format_summary(node_summary("npm", 1, TAP.format(root=tmp_path), tmp_path))
    assert "0 passed, 2 failed" in text and "[1] format money" in text
    assert "at test/a.test.mjs:4 (the test starts at line 2)" in text
    assert "expected: '3.00 €'" in text and "actual: '€3.00'" in text and "runInAsyncScope" not in text
    assert first_failing_test(text) == ("format money", "test/a.test.mjs", 4)        # the hint named it "not"


def test_what_the_run_printed_and_why_a_file_did_not_load_are_kept(tmp_path):
    text = format_summary(node_summary("npm", 1, TAP.format(root=tmp_path), tmp_path))
    tail = text.split(PRINTED_HEADER, 1)[1]
    assert "DEBUG value 3" in tail and "Cannot find module" in tail
    assert "node:internal" not in tail and "duration_ms" not in tail and "Subtest" not in tail


def test_the_spec_reporter_gives_the_same(tmp_path):
    summary = node_summary("npm", 1, SPEC, tmp_path)
    text = format_summary(summary)
    assert summary.passed == 1 and summary.failed == 1 and len(summary.failures) == 1
    assert "[1] format money\n" in text and "at test/a.test.mjs:4 (the test starts at line 2)" in text
    assert "actual: '€3.00'" in text and "expected: '3.00 €'" in text
    assert "generatedMessage" not in text and "async_hooks" not in text and "DEBUG value 3" in text


def test_another_runner_keeps_its_values():
    assert node_summary("npm", 1, JEST, None) is None
    text = format_summary(summarize_output("npm", 1, JEST))
    assert 'Expected: "3.00 €"' in text and 'Received: "€3.00"' in text and "test/money.test.js:4" in text
    long = format_summary(summarize_output("npm", 1, JEST + "      noise line\n" * 500))
    assert 'Received: "€3.00"' in long and "noise" not in long


def test_a_green_run_shows_its_counts_only(tmp_path):
    green = "# DEBUG x\n# Subtest: a\nok 1 - a\n1..1\n# pass 1\n# fail 0\n"
    text = format_summary(node_summary("npm", 0, green, tmp_path))
    assert "ALL PASSED - 1 passed" in text and "DEBUG" not in text
