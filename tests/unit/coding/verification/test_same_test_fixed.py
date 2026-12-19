"""
CRIT-5 (owner 2026-12-19, P0): "reproduced and fixed" needs the SAME test, really run. A test that failed before the
fix and was SKIPPED after, while another test passed, gave reproduced_fixed. Each path that says fixed / reproduced /
effective is checked with the owner's scenario: the project checks and their outcome (the base run and a recorded
reproduction), the Bug Reproducer's replay (real pytest), agentless' named test (real pytest, a fake model), the
red/green proof, the Arena's reproduction score; and the shared rule (engine/coding/verification/same_test.py) tells
fixed, still failing, skipped, deselected, removed and renamed apart.
"""

from __future__ import annotations

import asyncio

from engine.agents.projects import checks, outcome
from engine.agents.projects.model import Project
from engine.coding.verification import same_test
from tests.unit.agents.projects.test_patch_checks import Writer, folder, run_project  # noqa: F401
from tests.unit.coding.strategies.test_agentless_acceptance import NAMED, run_safe_mode
from tests.unit.agents.loop.test_agentless_and_best_state import patch
from tests.unit.coding.verification.test_bug_reproduction import _replay

ADD, OTHER = "test_calc.py::test_add", "test_calc.py::test_other"


# --------------------------------------------------------------------------- #
# The shared rule
# --------------------------------------------------------------------------- #

def test_each_fate_is_told_apart_and_only_fixed_counts():
    before = {"passed": 1, "failed": 4, "errors": 0, "passed_names": ["t.py::keep"],
              "failing_names": ["t.py::a", "t.py::b", "t.py::c", "u.py::d"]}
    after = {"passed": 2, "failed": 1, "errors": 0, "skipped_names": ["t.py::b"],
             "passed_names": ["t.py::a[1]", "t.py::keep"], "failing_names": ["t.py::c"]}
    found = same_test.fates(["t.py::a", "t.py::b", "t.py::c", "u.py::d"], after, before=before)
    assert found["fixed"] == ["t.py::a"] and found["skipped"] == ["t.py::b"]
    assert found["still_failing"] == ["t.py::c"] and found["removed"] == ["u.py::d"]
    assert not same_test.proven(found) and "1 skipped after: t.py::b" in same_test.summary(found)
    renamed = {**after, "passed_names": ["t.py::keep", "u.py::d_renamed"], "passed": 2}
    assert same_test.fates(["u.py::d"], renamed, before=before)["renamed"] == ["u.py::d"]
    assert same_test.fates(["u.py::d"], after, selection=["t.py"])["deselected"] == ["u.py::d"]
    assert same_test.fates(["u.py::d"], after)["missing"] == ["u.py::d"]            # before unknown: not told apart
    assert same_test.fates(["t.py::a"], {"passed": 3, "failed": 0, "errors": 0})["unknown"] == ["t.py::a"]
    assert same_test.proven(same_test.fates(["t.py::a"], after))


def test_names_are_read_from_a_printed_run():
    text = ("t.py::test_a PASSED [ 50%]\nt.py::test_b SKIPPED (why) [ 75%]\nt.py::test_c FAILED [100%]\n"
            "FAILED t.py::test_c - assert 1 == 2\ntest_x (pkg.T) ... ok\n--- SKIP: TestGo\ntest m::k ... ignored\n")
    assert same_test.names_in(text) == {"t.py::test_a": "passed", "t.py::test_b": "skipped",
                                        "t.py::test_c": "failed", "pkg.T.test_x": "passed", "TestGo": "skipped",
                                        "m::k": "skipped"}


# --------------------------------------------------------------------------- #
# The project checks and their outcome
# --------------------------------------------------------------------------- #

class SkipAfter:
    """The owner's scenario: test_add fails on the base; on the combined change it is SKIPPED, test_other passes."""

    async def __call__(self, worktree, target):
        fixed = "a + b" in (worktree.path / "calc.py").read_text()
        if fixed:
            return {"passed": 1, "failed": 0, "errors": 0, "failing_names": [], "passed_names": [OTHER],
                    "skipped_names": [ADD], "command": "pytest " + target}
        return {"passed": 1, "failed": 1, "errors": 0, "failing_names": [ADD], "passed_names": [OTHER],
                "skipped_names": [], "command": "pytest " + target}


def test_a_reproduction_skipped_after_the_fix_is_not_reproduced_and_fixed(services, folder):  # noqa: F811
    store, finished = run_project(services, folder, Writer(reproduce=True), SkipAfter())
    found = outcome.of(finished, store.tasks(finished.id))
    assert found["level"] != outcome.REPRODUCED_FIXED, found
    assert found["level"] == outcome.PLAUSIBLE_FIX and "skipped after" in found["why"]
    assert finished.integration["checks"]["proven"]["fates"]["skipped"] == [ADD]


def test_base_failures_skipped_after_the_fix_are_not_reproduced_and_fixed():
    found = {checks.COMBINED: {"passed": 1, "failed": 0, "errors": 0, "failing_names": [], "passed_names": [OTHER],
                               "skipped_names": [ADD]},
             checks.BASE: {"passed": 1, "failed": 1, "errors": 0, "failing_names": [ADD], "passed_names": [OTHER]}}
    proven = checks._proven(found)
    project = Project(id="p", title="t", goal="g")
    project.integration = {"status": "ready", "checks": {"state": checks.VERIFIED, "why": "1 passed",
                                                         "proven": proven}}
    level = outcome.of(project, [])["level"]
    assert level == outcome.PLAUSIBLE_FIX, level
    fixed_too = {**found, checks.COMBINED: {"passed": 2, "failed": 0, "errors": 0, "failing_names": [],
                                            "passed_names": [OTHER, ADD]}}
    project.integration["checks"]["proven"] = checks._proven(fixed_too)
    assert outcome.of(project, [])["level"] == outcome.REPRODUCED_FIXED


# --------------------------------------------------------------------------- #
# The Bug Reproducer's replay, real pytest
# --------------------------------------------------------------------------- #

SKIPPING = ("import pytest\nimport calc\nfrom calc import clamp\n\n\n"
            "@pytest.mark.skipif(getattr(calc, 'SKIP', False), reason='later')\n"
            "def test_clamps_high():\n    assert clamp(5, 0, 3) == 3\n\n\n"
            "def test_inside():\n    assert clamp(1, 0, 3) == 1\n")


def test_the_replay_does_not_call_a_skipped_reproduction_fixed(tmp_path):
    data = _replay(tmp_path, "SKIP = True\n\n\ndef clamp(x, lo, hi):\n    return x\n", SKIPPING)
    assert data["verdict"] != "fixed", data
    assert data["verdict"] == "not_proven" and data["fates"]["skipped"] == ["tests/test_repro.py::test_clamps_high"]


def test_the_replay_still_calls_the_same_test_passing_fixed(tmp_path):
    data = _replay(tmp_path, "def clamp(x, lo, hi):\n    return max(lo, min(x, hi))\n", SKIPPING)
    assert data["verdict"] == "fixed" and data["fates"]["fixed"] == ["tests/test_repro.py::test_clamps_high"]


# --------------------------------------------------------------------------- #
# Agentless: a patch that makes the named test skip is never "makes the named test pass"
# --------------------------------------------------------------------------- #

CHEAT = patch("    text = text.lower()", '    if "Æ" in text:\n        import pytest\n        pytest.skip("later")\n'
              "    text = text.lower()", "slugkit/slug.py")


def test_agentless_never_credits_a_skipped_named_test(services, tmp_path):
    project, loop, fake, result = run_safe_mode(services, tmp_path, [CHEAT, CHEAT], "cheat")
    note = loop._pending_notes[-1]
    assert f"makes the named test {NAMED} pass" not in note, note
    assert result.chosen is None or result.chosen.partial


# --------------------------------------------------------------------------- #
# The red/green proof: a target is effective only when the same id failed before and passed after
# --------------------------------------------------------------------------- #

def test_red_green_effective_needs_the_same_id_green():
    from engine.coding.verification.session_final import effective_ids

    status = {"t.py::test_a[1]": "skipped", "t.py::test_a[2]": "passed"}
    assert effective_ids("t.py::test_a", ["t.py::test_a[1]"], status, "pytest") == []
    assert effective_ids("t.py::test_a", ["t.py::test_a[2]"], status, "pytest") == ["t.py::test_a[2]"]


def test_arena_reproduction_score_needs_its_own_tests():
    from engine.agents.specialists.arena_runner.scoring import reproduction_passed

    run = {"passed": 1, "failed": 0, "errors": 0, "failing_names": [], "passed_names": ["tests/test_repro.py::test_b"],
           "skipped_names": ["tests/test_repro.py::test_a"]}
    assert reproduction_passed(run, ["test_a"]) is False
    run_ok = {**run, "passed": 2, "passed_names": ["tests/test_repro.py::test_a", "tests/test_repro.py::test_b"],
              "skipped_names": []}
    assert reproduction_passed(run_ok, ["test_a"]) is True
    assert asyncio.iscoroutinefunction(reproduction_passed) is False
