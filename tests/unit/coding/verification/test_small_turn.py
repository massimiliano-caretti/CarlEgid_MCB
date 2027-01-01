"""
A small model's coding turn without the costs the coding-turn overhead bench found (2026-12-13,
scripts/bench/coding_turn_overhead.py; engine/coding/verification/small_turn.py, early_baseline.py, the final
verification's parallel checks), with every correctness guard kept:

  - direct start: the localization before step 1 asks the model nothing (no picks, no spec inference); a large model
    or the switch off: as before
  - the final gate active: no requirements judge, no ripple judge, a fix round only for required ripple items
  - agent.mutation_small_models: the mutation sample on new tests only when the request asks about the tests
  - the baseline started at step 1: it runs on the unchanged project, a read waits for nothing, anything else waits
    for it, a selected (not whole-suite) baseline waits for the first edit as before, stop leaves it pending
  - the final static / security / integrity checks beside the related tests: the same findings in the same order, a
    failing test run cancels them, the original copy is never built while they run
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.coding.analysis.localization import turn as T
from engine.coding.analysis.ripple.model import RippleItem, RippleReport
from engine.coding.verification import early_baseline, small_turn
from engine.coding.verification import findings as F
from tests.unit.coding.analysis.test_localization_refactor import BUG, _loop, recorded  # noqa: F401 (fixture)
from tests.unit.coding.verification.test_final_gate import make_loop
from tests.unit.coding.verification.test_verification_core import CALC, edit, kinds, make_project, new_session

SMALL, LARGE = "qwen3.5:9b", "qwen3-coder:30b"


def model(name):
    return SimpleNamespace(name=name, details={}, has_tools=True)


# --------------------------------------------------------------------------- #
# Before step 1: the deterministic localization
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("name, mode, asked", [(SMALL, "auto", False), (SMALL, "off", True), (LARGE, "auto", True),
                                               (LARGE, "on", False)])
def test_direct_start_localizes_without_a_model_question(tmp_path, recorded, name, mode, asked):  # noqa: F811
    loop = _loop(tmp_path)
    loop._config.model = model(name)
    loop._services.settings.agent.coding_direct_start = mode
    asyncio.run(T.prepare_turn(loop, BUG))
    assert recorded["localize"] == [loop._early_query if asked else None]
    assert recorded["spec"] == (1 if asked else 0)
    assert loop.notes == ["[Where to start] crm/customer.py"]          # the deterministic note is still given


# --------------------------------------------------------------------------- #
# The end of the turn: the final gate in place of the model judges
# --------------------------------------------------------------------------- #

def ripple(*blocking):
    return RippleReport(items=[RippleItem("tests", f"name{i}", f"text {i}", blocking=flag)
                               for i, flag in enumerate(blocking)])


def test_with_the_final_gate_only_required_ripple_items_start_a_round(tmp_path):
    small, large = make_loop(tmp_path, "Fix it"), make_loop(tmp_path, "Fix it", model=LARGE)
    assert not small_turn.model_judges(small) and small_turn.model_judges(large)
    assert small_turn.ripple_round(small, ripple(False, False)) is None
    sent = small_turn.ripple_round(small, ripple(False, True))
    assert [item.blocking for item in sent.items] == [True]
    whole = ripple(False, True)
    assert small_turn.ripple_round(large, whole) is whole and small_turn.ripple_round(small, None) is None
    off = make_loop(tmp_path, "Fix it", mode="off")
    assert small_turn.ripple_round(off, whole) is whole


def test_with_the_final_gate_the_requirements_are_checked_without_the_judge(tmp_path, monkeypatch):
    from engine.agents.modes import requirements
    from engine.agents.review import coordinator
    from engine.coding.verification import request_checks

    asked = []

    async def check(items, facts, ask=None, needs_evidence=False):
        asked.append(ask)
        return []

    async def no_checks(loop):
        return []

    monkeypatch.setattr(requirements, "check_requirements", check)
    monkeypatch.setattr(request_checks, "of_turn", no_checks)
    context = SimpleNamespace(project_root=str(tmp_path), conversation_id="c1",
                              services=SimpleNamespace(checkpoints=None, settings=SimpleNamespace(agent=None)))
    for name, judged in ((SMALL, False), (LARGE, True)):
        loop = make_loop(tmp_path, "Fix it", model=name)
        loop.requirements, loop.side_query, loop.localization = ["r1"], object(), None
        asyncio.run(coordinator.check_turn_requirements(loop, context, None, diff_fn=lambda c: ""))
        assert (asked[-1] is loop.side_query) is judged


# --------------------------------------------------------------------------- #
# Mutation sample on new tests
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("name, mode, request_text, runs", [
    (SMALL, "auto", "Fix the discount bug", False),
    (SMALL, "auto", "Fix the bug and check that the tests catch it", True),
    (SMALL, "auto", "Verifica la qualità dei test con i mutanti", True),
    (SMALL, "off", "Do the tests catch the bug?", False),
    (SMALL, "on", "Fix the discount bug", True),
    (SMALL, False, "Fix the discount bug", False),                       # YAML's bare off
    (LARGE, "auto", "Fix the discount bug", True),
])
def test_mutation_sample_for_small_models(name, mode, request_text, runs):
    settings = SimpleNamespace(mutation_small_models=mode)
    assert small_turn.mutation_sample(settings, model(name), request_text) is runs


def test_a_small_models_session_skips_the_sample_unless_asked(tmp_path):
    test_file = "from calc import double\n\n\ndef test_double():\n    assert double(2) == 4\n"
    for request_text, sampled in (("Add a test for add", False), ("Add a test and tell me if the tests catch "
                                                                    "a wrong sign", True)):
        root = make_project(tmp_path / str(sampled))
        session = new_session(root, tmp_path / f"s{sampled}")
        session.mutation_wanted = lambda text: small_turn.mutation_sample(
            SimpleNamespace(mutation_small_models="auto"), model(SMALL), text)
        session.request_text = request_text
        edit(session, root, "calc.py", CALC + "\n\ndef double(x):\n    return 2 * x\n")
        edit(session, root, "tests/test_more.py", test_file)
        asyncio.run(session.finalize())
        assert (session.mutation_report is not None) is sampled
        session.cleanup()


# --------------------------------------------------------------------------- #
# The baseline started at step 1
# --------------------------------------------------------------------------- #

def test_the_early_baseline_runs_on_the_unchanged_project_once(tmp_path):
    root = make_project(tmp_path / "proj")
    session = new_session(root, tmp_path)

    async def scenario():
        assert session.start_early_baseline() and session.early_baseline_running
        assert not session.start_early_baseline()                       # one at a time
        await early_baseline.settle(session, [{"name": "read_file"}])
        assert session.early_baseline_running                           # a read waits for nothing
        await early_baseline.settle(session, [{"name": "read_file"}, {"name": "run_shell"}])
        assert not session.early_baseline_running and session.baseline_state == "done"
        await session.before_edit([root / "calc.py"])                   # no second baseline
    asyncio.run(scenario())
    baselines = [r for r in session.evidence.records if r.source == "baseline"]
    assert len(baselines) == 1 and baselines[0].full_suite and "tests/test_calc.py::test_add" in baselines[0].passed
    session.cleanup()


def test_a_selected_baseline_waits_for_the_first_edit(tmp_path, monkeypatch):
    from engine.coding.verification import session_runs

    monkeypatch.setattr(session_runs, "SMALL_SUITE_FILES", 0)          # an unmeasured suite too large to run whole
    root = make_project(tmp_path / "proj")
    session = new_session(root, tmp_path)

    async def scenario():
        assert session.start_early_baseline()
        await session.settle_early_baseline()
        assert session.baseline_state == "pending" and not session.evidence.records
    asyncio.run(scenario())
    edit(session, root, "calc.py", CALC.replace("return a + b", "return a - b"))
    baseline = [r for r in session.evidence.records if r.source == "baseline"]
    assert len(baseline) == 1 and not baseline[0].full_suite
    assert kinds(asyncio.run(session.finalize()))["regression"] == ["tests/test_calc.py::test_add"]
    session.cleanup()


def test_stop_cancels_a_running_baseline_and_leaves_it_pending(tmp_path):
    root = make_project(tmp_path / "proj")
    session = new_session(root, tmp_path)

    async def slow(about_to_change, early=False):
        await asyncio.sleep(60)

    session.run_baseline = slow

    async def scenario():
        loop = SimpleNamespace(verification=session)
        assert session.start_early_baseline()
        task = session._early_baseline
        early_baseline.stop(loop)
        await asyncio.sleep(0)
        return task
    task = asyncio.run(scenario())
    assert task.cancelled() and session.baseline_state == "pending" and not session.early_baseline_running
    session.cleanup()


def test_the_setting_and_the_turn_decide_the_start(tmp_path):
    started = []
    session = SimpleNamespace(start_early_baseline=lambda: started.append(1) or True)
    for name, mode, eligible, expected in ((SMALL, "auto", True, True), (SMALL, "auto", False, False),
                                           (LARGE, "auto", True, False), (LARGE, "on", True, True),
                                           (SMALL, "off", True, False)):
        agent = SimpleNamespace(verification_early_baseline=mode)
        loop = SimpleNamespace(verification=session, _config=SimpleNamespace(model=model(name)),
                               _services=SimpleNamespace(settings=SimpleNamespace(agent=agent)),
                               _trace=SimpleNamespace(event=lambda *a, **k: None))
        assert early_baseline.start(loop, eligible) is expected
    assert len(started) == 2


# --------------------------------------------------------------------------- #
# The final checks beside the related tests
# --------------------------------------------------------------------------- #

def _final_kinds(tmp_path, parallel: bool, name: str):
    root = make_project(tmp_path / name)
    session = new_session(root, tmp_path / f"w{name}")
    session.parallel_final = parallel
    edit(session, root, "calc.py", CALC.replace("return a + b", "return a - b"))

    async def static(report):
        await asyncio.sleep(0.05)                                        # finishes after the tests started
        report.findings.append(F.not_run("static stand-in", "static checks"))
    session._final_static = static
    report = asyncio.run(session.finalize())
    session.cleanup()
    return [finding.kind for finding in report.findings], kinds(report)


def test_parallel_final_checks_keep_the_findings_and_their_order(tmp_path):
    parallel, sequential = _final_kinds(tmp_path, True, "p"), _final_kinds(tmp_path, False, "s")
    assert parallel == sequential
    assert parallel[0][0] == F.NOT_RUN and parallel[1]["regression"] == ["tests/test_calc.py::test_add"]


def test_a_failing_test_run_cancels_the_parallel_checks(tmp_path):
    root = make_project(tmp_path / "proj")
    session = new_session(root, tmp_path)
    edit(session, root, "calc.py", CALC.replace("return a + b", "return a - b"))
    seen = {}

    async def static(report):
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            seen["cancelled"] = True
            raise

    async def broken(*args, **kwargs):
        await asyncio.sleep(0.01)
        raise RuntimeError("runner crashed")

    session._final_static, session._final_impact = static, broken
    with pytest.raises(RuntimeError):
        asyncio.run(session.finalize())
    assert seen == {"cancelled": True}
    session.cleanup()


def test_the_original_copy_waits_for_the_parallel_checks(tmp_path):
    root = make_project(tmp_path / "proj")
    session = new_session(root, tmp_path)
    edit(session, root, "calc.py", CALC.replace("return a + b", "return a - b"))
    order = []

    async def static(report):
        await asyncio.sleep(0.2)                     # still running when the related tests ask for the copy
        order.append("static done")

    async def impact(report, framework, copy_provider):
        await copy_provider()
        order.append("copy built")
        return set()

    async def copy(changes):
        return None, "stand-in"

    session._final_static, session._final_impact, session._original_copy = static, impact, copy
    asyncio.run(session.finalize())
    session.cleanup()
    assert order == ["static done", "copy built"]
