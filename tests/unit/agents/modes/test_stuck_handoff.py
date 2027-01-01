"""
agent.debug_stuck_handoff (engine/agents/modes/debug_mode/stuck_handoff.py; study 2026-12-22 item 7, witness v2/03):

  - off (the default): every step without progress counts, as before
  - on: under the debugging protocol's HYPOTHESES / INSTRUMENT stages, with no fix in, a step without progress in which a
    probe ran (none refused) is neutral for the stuck counter
  - never neutral: a refused probe, a step with no probe, a step with progress, a fix already in, another stage, no
    probe cap, past NEUTRAL_PER_TURN
  - in the loop's stuck check the counter does not move on a neutral step, and the step back still comes on the others
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop.progress import ProgressMixin
from engine.agents.modes.debug_mode import stuck_handoff as H
from engine.agents.modes.debug_mode.detection import FIX, HYPOTHESIZE, INSTRUMENT, REPRODUCE


def _loop(mode: str = "on", stage: str = INSTRUMENT, fixed=(), cap: int = 3):
    events: list[str] = []
    agent = SimpleNamespace(debug_stuck_handoff=mode, no_progress_limit=6)
    protocol = SimpleNamespace(stage=stage, fixed_files=set(fixed))
    flagged: list[bool] = []
    return SimpleNamespace(
        _config=SimpleNamespace(coding=True, model=SimpleNamespace(name="qwen3.5:9b")),
        _services=SimpleNamespace(settings=SimpleNamespace(agent=agent)),
        debug=SimpleNamespace(active=True, protocol=protocol), probes=SimpleNamespace(run=0, refusals=0, cap=cap),
        _step_progress=False, _steps_without_progress=0, attempts=SimpleNamespace(flag_stuck=lambda: flagged.append(True)),
        _trace=SimpleNamespace(event=lambda kind, text, **_: events.append(kind)), events=events, flagged=flagged,
        add_note=lambda note: None)


def _probe(loop, refused: bool = False) -> None:
    loop.probes.run += 1
    loop.probes.refusals += refused


def test_off_nothing_is_neutral():
    loop = _loop("off")
    _probe(loop)
    assert not H.neutral(loop)


def test_a_probe_step_of_the_investigation_is_neutral():
    for stage in (HYPOTHESIZE, INSTRUMENT):
        loop = _loop(stage=stage)
        _probe(loop)
        assert H.neutral(loop) and loop.events == ["stuck_handoff"]
        assert not H.neutral(loop)                       # the next step ran no probe: it counts


def test_never_neutral_outside_its_case():
    cases = [_loop(stage=REPRODUCE), _loop(stage=FIX), _loop(fixed={"a.py"}), _loop(cap=0)]
    for loop in cases:
        _probe(loop)
        assert not H.neutral(loop)
    refused = _loop()
    _probe(refused, refused=True)
    assert not H.neutral(refused)                        # the cap refused a probe: the repeat counter has spoken
    progress = _loop()
    _probe(progress)
    progress._step_progress = True
    assert not H.neutral(progress)
    inactive = _loop()
    inactive.debug.active = False
    _probe(inactive)
    assert not H.neutral(inactive)


def test_at_most_a_few_per_turn():
    loop = _loop()
    given = 0
    for _ in range(H.NEUTRAL_PER_TURN + 3):
        _probe(loop)
        given += H.neutral(loop)
    assert given == H.NEUTRAL_PER_TURN


def test_the_stuck_check_does_not_move_on_a_neutral_step(monkeypatch):
    from engine.agents.loop import finish_rules
    monkeypatch.setattr(finish_rules, "done_when_green", lambda loop: False)
    on, off = _loop("on"), _loop("off")
    for loop in (on, off):
        for _ in range(3):                               # three probe steps in a row, as v2/03 before CALL 11
            _probe(loop)
            assert ProgressMixin._check_stuck(loop) is False
    assert on._steps_without_progress == 0 and not on.flagged
    assert off._steps_without_progress == 3 and off.flagged == [True]   # off: the step back, as before
    on.debug.protocol.stage = FIX                        # the fix is the next stage: the counter is back
    for _ in range(3):
        ProgressMixin._check_stuck(on)
    assert on._steps_without_progress == 3 and on.flagged == [True]
