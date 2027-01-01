"""
Baseline at the light verification level (agent.verification_light_baseline; engine/coding/verification/session.py).

  - on: a light session runs a baseline before the first edit, only the tests of the files about to change when the
    suite's duration is unknown, and its final report tells the regression from the test that was already failing;
  - off (default): a light session runs no baseline, exactly as before (a failure it cannot classify stays a
    regression to check, never "pre-existing");
  - the setting reaches the session the agent loop creates.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from tests.unit.coding.verification.test_verification_core import CALC, edit, kinds, make_project, new_session

CLAMP_TEST = "from calc import clamp\n\n\ndef test_clamp():\n    assert clamp(5, 0, 3) == 3\n"
OTHER_TEST = "def test_other():\n    assert True\n"


def project(tmp_path):
    return make_project(tmp_path / "proj", {"tests/test_clamp.py": CLAMP_TEST, "tests/test_other.py": OTHER_TEST})


def test_light_with_the_baseline_tells_pre_existing_failures_apart(tmp_path):
    root = project(tmp_path)
    session = new_session(root, tmp_path, level="light", light_baseline=True)
    edit(session, root, "calc.py", CALC.replace("return a + b", "return a - b"))       # breaks add
    baseline = session.evidence.records[0]
    assert baseline.source == "baseline" and not baseline.full_suite                    # unmeasured suite: selection
    assert "tests/test_other.py" not in baseline.selection
    assert session.evidence.baseline_failures == {"tests/test_clamp.py::test_clamp"}
    found = kinds(asyncio.run(session.finalize()))
    assert found["regression"] == ["tests/test_calc.py::test_add"]
    assert found["pre_existing"] == ["tests/test_clamp.py::test_clamp"]
    session.cleanup()


def test_light_without_the_setting_runs_no_baseline(tmp_path):
    root = project(tmp_path)
    session = new_session(root, tmp_path, level="light")
    edit(session, root, "calc.py", CALC.replace("return a + b", "return a - b"))
    assert not [r for r in session.evidence.records if r.source == "baseline"]
    assert session.baseline_state == "pending"
    found = kinds(asyncio.run(session.finalize()))
    assert "pre_existing" not in found
    session.cleanup()


def test_the_setting_reaches_the_loops_session(tmp_path, monkeypatch):
    from engine.coding.verification import loop_hooks

    created = {}

    class Recorder:
        def __init__(self, root, **options):
            created.update(options)

    monkeypatch.setattr(loop_hooks, "VerificationSession", Recorder)
    monkeypatch.setattr(loop_hooks, "register", lambda *args: None)
    root = project(tmp_path)
    for on in (True, False):
        agent = SimpleNamespace(verification="light", verification_max_s=0, python_executable="python3",
                                verification_command="", verification_light_baseline=on)
        services = SimpleNamespace(settings=SimpleNamespace(agent=agent, paths=SimpleNamespace(data_dir=tmp_path)),
                                   files=None, checkpoints=None)
        context = SimpleNamespace(project_root=root, computer_access=True, restricted=False, plan_mode=False,
                                  effort="normal", conversation_id="c1", status=None, workspace=tmp_path,
                                  verification_level=None)
        loop = SimpleNamespace(_config=SimpleNamespace(coding=True, stream_to_user=True), _ctx=context,
                               _services=services)
        assert loop_hooks.create_session(loop) is not None
        assert created["light_baseline"] is on and created["level"] == "light"
