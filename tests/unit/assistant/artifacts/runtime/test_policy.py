"""The owner's global artifact policy (runtime/policy.py): "ask" by default, "never" refuses, a bad file or value
never breaks the runtime."""

from __future__ import annotations

import pytest

from engine.assistant.artifacts.runtime import policy
from engine.assistant.artifacts.runtime.access import RuntimeRefused


def test_defaults_saving_and_refusing(tmp_path):
    assert policy.current(tmp_path) == {"ask": "ask", "connectors": "ask"} == policy.current(None)
    policy.refuse_if_never(tmp_path, "ask")                                   # nothing saved: allowed to ask
    assert policy.save(tmp_path, {"connectors": "never"}) == {"ask": "ask", "connectors": "never"}
    with pytest.raises(RuntimeRefused) as refused:
        policy.refuse_if_never(tmp_path, "connectors")
    assert refused.value.status == 403
    policy.refuse_if_never(tmp_path, "ask")
    with pytest.raises(policy.PolicyError):
        policy.save(tmp_path, {"ask": "always"})
    with pytest.raises(policy.PolicyError):
        policy.save(tmp_path, {"db": "never"})
    assert policy.current(tmp_path)["connectors"] == "never"                  # a refused save changes nothing
    policy.policy_file(tmp_path).write_text("{broken", encoding="utf-8")
    assert policy.current(tmp_path) == {"ask": "ask", "connectors": "ask"}
    policy.policy_file(tmp_path).write_text('{"ask": "never", "connectors": 3}', encoding="utf-8")
    assert policy.current(tmp_path) == {"ask": "never", "connectors": "ask"}
