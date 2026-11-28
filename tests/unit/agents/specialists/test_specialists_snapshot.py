"""
Byte-identical specialists (I173): the built-in specialists still produce exactly what tests/fixtures/
specialists_snapshot.json recorded from the inline SPECIALISTS dict before they moved to one <name>.md each — order,
summary, role prompt, tool names, the explorer's tools and the default tools of a custom agent (tests/support/
agent_snapshot.py). A specialist changed on purpose: `python -m tests.support.agent_snapshot --write`, then review the
diff of the fixture.
"""

from __future__ import annotations

import json

import pytest

from tests.support.agent_snapshot import SPECIALISTS_SNAPSHOT, build_specialists

EXPECTED = json.loads(SPECIALISTS_SNAPSHOT.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def current():
    return json.loads(json.dumps(build_specialists(), ensure_ascii=False, sort_keys=True))


def test_the_same_specialists_in_the_same_order(current):
    assert current["order"] == EXPECTED["order"]
    assert current["summaries"] == EXPECTED["summaries"]


@pytest.mark.parametrize("name", EXPECTED["order"])
def test_specialist_is_byte_identical(current, name):
    assert current["specialists"][name] == EXPECTED["specialists"][name]


def test_tool_sets_are_unchanged(current):
    assert current["explorer_tools"] == EXPECTED["explorer_tools"]
    assert current["explorer"] == EXPECTED["explorer"]          # the explore tool's agent (not a specialist, D49)
    assert current["custom_default_tools"] == EXPECTED["custom_default_tools"]
