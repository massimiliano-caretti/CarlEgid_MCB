"""
TODO I220 P1 g: the debugging loop as checkable steps (engine/agents/modes/debug_experiments.py): predictions,
experiments, decisions; the gate note on a second subsystem while two hypotheses are open; off = nothing.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.modes import debug_experiments as dx
from engine.agents.modes.debug_mode import DebugProtocol, DebugSession

HYPOTHESES = ["the cache is not invalidated after a write", "a race between the two worker threads"]


def _loop(gate: str = "note"):
    protocol = DebugProtocol(active=True, stage="instrument", hypotheses=list(HYPOTHESES))
    notes = []
    loop = SimpleNamespace(debug=DebugSession(protocol, "chat"), debug_board=None, add_note=notes.append,
                           _services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(
                               debug_experiment_gate=gate))),
                           _trace=SimpleNamespace(event=lambda *a, **k: None))
    return loop, protocol, notes


def _edit(loop, protocol, path):
    before = set(protocol.fixed_files)
    protocol.fixed_files.add(path)
    dx.observe(loop, {"name": "edit_file", "arguments": {"path": path}}, SimpleNamespace(ok=True, output="ok"), before)


def test_off_creates_nothing_and_says_nothing():
    loop, protocol, notes = _loop("off")
    dx.observe_text(loop, "H1 predicts a stale value")
    _edit(loop, protocol, "engine/cache/store.py")
    _edit(loop, protocol, "engine/workers/pool.py")
    assert loop.debug_board is None and notes == []


def test_two_subsystems_before_an_experiment_told_them_apart_get_one_note():
    loop, protocol, notes = _loop()
    dx.observe_text(loop, "Now the experiment.")
    assert notes == [dx.PREDICTION_NOTE]                  # no hypothesis carries a prediction yet
    _edit(loop, protocol, "engine/cache/store.py")
    _edit(loop, protocol, "engine/workers/pool.py")
    _edit(loop, protocol, "engine/other/x.py")
    assert len(notes) == 2 and "H1, H2" in notes[1] and "engine/workers/pool.py" in notes[1]


def test_an_experiment_and_a_decision_open_the_gate():
    loop, protocol, notes = _loop()
    dx.observe_text(loop, "H1 predicts that a second read returns the old value; H2 predicts random failures.")
    run = SimpleNamespace(ok=True, output="read 1: new\nread 2: old")
    dx.observe(loop, {"name": "run_python", "arguments": {"code": "probe()"}}, run, set())
    dx.observe_text(loop, "The second read is old: H1 confirmed, H2 ruled out.")
    _edit(loop, protocol, "engine/cache/store.py")
    _edit(loop, protocol, "engine/workers/pool.py")
    board = loop.debug_board
    assert notes == [] and [h.status for h in board.hypotheses] == ["confirmed", "refuted"]
    assert board.experiments[0].result == "read 2: old" and board.experiments[0].open_then == [1, 2]
    assert board.hypotheses[0].prediction.startswith("that a second read")
    lines = board.ledger_lines()
    assert lines[0][:3] == ("H", "hyp:1", "confirmed") and lines[-1][0] == "X"


def test_ledger_status_edits_and_the_durable_state():
    board = dx.DebugBoard()
    board.sync_hypotheses(HYPOTHESES)
    board.apply_ledger_status("hyp:2", "refuted: no threads in the reproduction")
    restored = dx.DebugBoard.from_state(board.to_state())
    assert [h.status for h in restored.hypotheses] == ["open", "refuted"] and restored.told_apart()


def test_subsystem_of_a_path():
    assert dx.subsystem("src/pkg/cache/store.py") == "pkg/cache"
    assert dx.subsystem("engine/workers/pool.py") == "engine/workers"
    assert dx.subsystem("main.py") == "(root)"


def test_the_turns_own_value_wins_over_the_setting():
    """The coding bench's paired arms set the gate per request (engine/core/settings/agent_coding.turn_setting)."""
    loop, protocol, notes = _loop("off")
    loop._config = SimpleNamespace(agent_overrides={"debug_experiment_gate": "note"})
    assert dx.loop_mode(loop) == dx.MODE_NOTE and dx.mode(loop._services.settings) == dx.MODE_OFF
    _edit(loop, protocol, "engine/cache/store.py")
    _edit(loop, protocol, "engine/workers/pool.py")
    assert loop.debug_board is not None and len(notes) == 1
    loop, protocol, notes = _loop("note")
    loop._config = SimpleNamespace(agent_overrides={"debug_experiment_gate": "off"})
    _edit(loop, protocol, "engine/cache/store.py")
    _edit(loop, protocol, "engine/workers/pool.py")
    assert loop.debug_board is None and notes == []
