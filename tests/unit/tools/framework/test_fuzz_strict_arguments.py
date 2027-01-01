"""
Fuzz of the strict argument validator (engine/tools/framework/arguments.py check_arguments strict + validation.py)
against the input schema of EVERY registered tool (tests/support/registered_tools.py), T14 / AR-25.

For each tool (and, with an operation catalogue, a random operation of it) a candidate valid call is generated from
the schema the call is validated against (tests/support/fuzz_schema.py), then hostile variants: a required argument
missing, unknown keys, a value of a type no normalisation can convert, NaN / Infinity, huge strings, deep nests, odd
keys, and arguments that are not an object at all. Properties:
  - the check never raises;
  - a call jsonschema finds valid is accepted (no violation);
  - a variant that must fail is refused with a clear text ("invalid arguments for <tool>: ...", the expected shape);
  - arguments that are not a JSON object are flagged malformed (the loop refuses them as a protocol error).
Seed: CARLEGID_FUZZ_SEED (tests/support/fuzz_seed.py); the failure message names it.
"""

from __future__ import annotations

import math

import pytest
from jsonschema import Draft202012Validator

from engine.tools.framework.arguments import INVALID_ARGUMENTS_KEY, check_arguments, tool_argument_check
from engine.tools.framework.operations import is_nested, operation_keys, operation_schema, operation_specs
from tests.support.fuzz_schema import instance, mutations
from tests.support.fuzz_seed import budget, fuzz_rng, seed_note
from tests.support.registered_tools import unique_tools

NAME = "strict_arguments"


@pytest.fixture(scope="module")
def tools():
    return sorted(unique_tools().items())


def _target(rng, tool) -> tuple[dict, str, dict, tuple[str, ...]]:
    """(schema validated against, operation, fixed first-level arguments, protected keys) for one call."""
    schema = dict(tool.definition().input_schema)
    specs = operation_specs(tool)
    if not specs:
        return schema, "", {}, ()
    key, args_key = operation_keys(tool)
    operation = rng.choice(sorted(specs))
    effective = operation_schema(schema, specs[operation], args_key)
    return effective, operation, {key: operation}, (key, args_key) if is_nested(schema, args_key) else (key,)


def _check(tool, arguments):
    return tool_argument_check(tool, arguments, strict=True)


def test_every_tool_validates_generated_calls_without_crashing(tools):
    rng = fuzz_rng(NAME)
    accepted = refused = skipped = 0
    order = list(tools)
    # A count, not a time budget: every tool three times (x CARLEGID_FUZZ_BUDGET), about 2 s of CPU. The earlier
    # 4 s wall-clock budget drew fewer calls on a loaded machine and the `accepted` floor below then failed.
    for _ in range(3 * budget()):
        rng.shuffle(order)
        for name, tool in order:
            effective, operation, fixed, protected = _target(rng, tool)
            candidate = instance(rng, effective)
            if not isinstance(candidate, dict):
                candidate = {}
            candidate.update(fixed)
            note = f"{seed_note(NAME)} tool {name} operation {operation!r}"
            try:
                valid = Draft202012Validator(effective).is_valid(candidate)
            except Exception:                         # a schema jsonschema cannot read: the validator skips it too
                valid = False
            check = _check(tool, candidate)
            if valid:
                assert check.violations == [], f"a valid call refused: {check.violations} {candidate!r:.300} {note}"
                accepted += 1
            else:
                skipped += 1
            for label, variant, must_fail in mutations(rng, candidate if valid else {}, effective, protected):
                try:
                    result = _check(tool, variant)
                except Exception as exc:              # noqa: BLE001 - any exception is the bug being looked for
                    pytest.fail(f"the check raised {exc!r} on {label} {note}")
                if must_fail:
                    assert result.violations, f"{label} accepted: {str(variant)[:300]} {note}"
                    text = result.refusal(name)
                    assert text.startswith(f"invalid arguments for {name}: ") and "Expected" in text, f"{text!r} {note}"
                    refused += 1
            for odd in ([], "text", None, 3, {INVALID_ARGUMENTS_KEY: "{oops"}):
                assert _check(tool, odd).malformed, f"{odd!r} not flagged malformed {note}"
    print(f"strict fuzz: accepted {accepted}, refused {refused}, candidates not valid {skipped}")
    assert accepted > len(tools) // 2 and refused, f"accepted {accepted} refused {refused} skipped {skipped} {seed_note(NAME)}"


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_regression_non_finite_numbers_are_refused(value):
    """JSON has no NaN / Infinity, but Python's parser reads them: a bound (minimum / maximum) never caught them."""
    schema = {"type": "object", "properties": {"ratio": {"type": "number", "minimum": 0, "maximum": 1},
                                               "items": {"type": "array", "items": {"type": "number"}}},
              "required": ["ratio"]}
    assert check_arguments({"ratio": value}, schema, strict=True).violations
    assert check_arguments({"ratio": 0.5, "items": [1, value]}, schema, strict=True).violations
    assert check_arguments({"ratio": 0.5, "items": [1, 2.5]}, schema, strict=True).violations == []


def test_regression_non_finite_under_multiple_of_is_a_refusal_not_a_crash():
    """jsonschema's multipleOf raised ValueError / OverflowError on NaN / Infinity (fitness_calc rir)."""
    schema = {"type": "object", "properties": {"rir": {"type": "number", "multipleOf": 0.5}}}
    for value in (math.nan, math.inf):
        check = check_arguments({"rir": value}, schema, strict=True)
        assert check.violations == [f"`rir` must be a finite number (got {value})"]


def test_regression_a_text_the_operation_accepts_is_not_turned_into_a_list_first():
    """calendar_contacts create_contacts: `contacts` is an array at the tool level, array or text for the operation."""
    tool = unique_tools()["calendar_contacts"]
    key = operation_keys(tool)[0]
    check = _check(tool, {key: "create_contacts", "contacts": "Ada Lovelace, ada@example.org"})
    assert check.violations == [] and check.arguments["contacts"] == "Ada Lovelace, ada@example.org"
    listed = _check(tool, {key: "create_contacts", "contacts": [{"name": "Ada"}]})
    assert listed.violations == [] and listed.arguments["contacts"] == [{"name": "Ada"}]
    wrong = _check(tool, {key: "create_contacts", "contacts": True})
    assert wrong.violations
