"""A pre-fetched red test is the reproduction, the code shown counts as read, probes are scratch for the stages."""

from pathlib import Path
from types import SimpleNamespace

from engine.agents.modes import debug_mode
from engine.agents.modes.debug_mode import DebugProtocol, DebugSession
from engine.coding.analysis import failing_test_reproduced as reproduced
from engine.coding.analysis.failing_test_prefetch import PathFunction
from engine.coding.verification.acceptance import ACCEPTANCE_NOTE
from engine.coding.workspace.file_versions import FileVersionRegistry


def _loop(root, on=True):
    protocol = DebugProtocol()
    protocol.activate("bug")
    agent = SimpleNamespace(coding_trust_failing_test=on)
    return SimpleNamespace(
        _services=SimpleNamespace(settings=SimpleNamespace(agent=agent), file_reads=FileVersionRegistry()),
        _ctx=SimpleNamespace(project_root=root, conversation_id="c"), debug=DebugSession(protocol, "c"),
        _pending_notes=[debug_mode.PROTOCOL_NOTE, ACCEPTANCE_NOTE, "[other]"])


def test_mark_moves_the_protocol_and_drops_the_contradicting_notes(tmp_path):
    source = tmp_path / "m.py"
    source.write_text("def f():\n    return 1\n")
    loop = _loop(tmp_path)
    reproduced.mark(loop, ["tests/t.py::a"], "AssertionError", tmp_path, [PathFunction("m.py", "f", 1, 2, 2)])
    protocol = loop.debug.protocol
    assert protocol.stage == debug_mode.HYPOTHESIZE and protocol.reproduction_tool == "run_tests"
    assert loop._pending_notes == ["[other]", reproduced.PROTOCOL_NOTE] and loop.failure_reproduced
    assert loop._services.file_reads.lines_seen("c", source, 1, 2)
    assert protocol.record_hypotheses(["cause"]) == [] and protocol.stage == debug_mode.FIX


def test_an_edit_without_hypotheses_gets_no_order_after_the_prefetch(tmp_path):
    loop = _loop(tmp_path)
    reproduced.mark(loop, ["t.py::a"], "boom", tmp_path, [])
    notes = loop.debug.protocol.observe_edit("m.py", ["x = 1"], scratch=False)
    assert not any("hypotheses" in note for note in notes)


def test_scripts_folder_and_new_unimported_files_are_probes(tmp_path):
    loop = _loop(tmp_path)
    (tmp_path / "scripts").mkdir()
    (tmp_path / "main.py").write_text("import helper\n")
    (tmp_path / "helper.py").write_text("")
    (tmp_path / "reproduce_bug.py").write_text("")
    assert reproduced.is_probe_file(loop, tmp_path / "scripts" / "x.py", False, False)
    assert reproduced.is_probe_file(loop, tmp_path / "reproduce_bug.py", True, False)
    assert not reproduced.is_probe_file(loop, tmp_path / "helper.py", True, False)
    assert not reproduced.is_probe_file(loop, tmp_path / "main.py", False, False)
    assert not reproduced.is_probe_file(loop, tmp_path / "reproduce_bug.py", True, True)
    assert not reproduced.is_probe_file(_loop(tmp_path, on=False), tmp_path / "scripts" / "x.py", False, False)
    assert not reproduced.is_probe_file(loop, Path("/elsewhere/x.py"), True, False)
