"""
Byte-identical domain agents (I172): every built-in agent still produces exactly what tests/fixtures/
domain_agents_snapshot.json recorded from the agent.py declarations before they moved to one <name>.md per agent —
fields, offered line, on-demand candidate, role prompt, delegated-run spec, declared tools (tests/support/
agent_snapshot.py). An agent changed on purpose: `python -m tests.support.agent_snapshot --write`, then review the
diff of the fixture.
"""

from __future__ import annotations

import json

import pytest

from tests.support.agent_snapshot import SNAPSHOT, build

EXPECTED = json.loads(SNAPSHOT.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def current():
    return json.loads(json.dumps(build(), ensure_ascii=False, sort_keys=True))


def test_the_same_agents_are_built_in(current):
    assert sorted(current["agents"]) == sorted(EXPECTED["agents"])
    assert current["offered_to_network_users"] == EXPECTED["offered_to_network_users"]
    assert current["reference_texts"] == EXPECTED["reference_texts"]


@pytest.mark.parametrize("name", sorted(EXPECTED["agents"]))
def test_agent_is_byte_identical(current, name):
    expected, actual = EXPECTED["agents"][name], current["agents"].get(name)
    assert actual is not None, f"{name} is no longer built in"
    for part in expected:
        if part == "fields":
            for field_name, value in expected["fields"].items():
                assert actual["fields"].get(field_name) == value, f"{name}: field {field_name}"
            assert sorted(actual["fields"]) == sorted(expected["fields"]), name
        else:
            assert actual[part] == expected[part], f"{name}: {part}"
