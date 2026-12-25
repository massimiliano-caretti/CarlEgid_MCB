"""The failure text of a node test in the verification findings: the values, not the timing and the internal stack."""

from pathlib import Path

from engine.coding.verification.classification import failure_details
from engine.coding.verification.frameworks.parse import parse_tap

FRAMES = "\n".join(f"    at step{n} (node:internal/test_runner/very/long/path/of/the/runner:{n}:9)" for n in range(20))
TAP = f"""TAP version 13
# Subtest: totals
not ok 1 - totals
  ---
  duration_ms: 12.6
  type: 'test'
  location: '/p/test/a.test.mjs:2:1'
  failureType: 'testCodeFailure'
  error: 'Expected values to be strictly equal'
  code: 'ERR_ASSERTION'
  stack: |-
{FRAMES}
  expected: 42
  actual: 41
  operator: 'strictEqual'
  ...
1..1
"""


def test_the_values_of_a_node_failure_reach_the_finding():
    outcome = parse_tap(TAP, Path("/p"))
    details = failure_details(outcome.failures, list(outcome.failures))
    assert "expected: 42" in details and "actual: 41" in details and "a.test.mjs:2:1" in details
    assert "duration_ms" not in details and "node:internal" not in details


def test_other_failure_texts_stay_as_they_are():
    text = "E   assert 1 == 2\nshop/cart.py:3: AssertionError"
    assert failure_details({"t": text}, ["t"]) == f"t:\n{text}"
