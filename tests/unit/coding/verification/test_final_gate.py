"""
The deterministic final gate of small models (engine/coding/verification/final_gate.py, agent.coding_final_gate):
a failed command after the last edit, old names left by a rename, protected paths changed and files outside the
request block the end at most coding_final_gate_rounds times, never revert anything, and what is still open is
reported. Bench 2026-12-12: tasks 07 (README named without extension, old names) and 10 (a script failing with
exit 1 after the last edit, ignored).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.verification import final_gate


class Trace:
    def __init__(self):
        self.events = []

    def event(self, kind, text, **_):
        self.events.append((kind, text))


class Checkpoints:
    def __init__(self, changes):
        self.changes = changes

    def turn_changes(self, _conversation_id):
        return self.changes


def make_loop(root: Path, request: str, *, model="qwen3.5:9b", mode="auto", rounds=2, changes=(), log=(),
              outputs=(), edits=(), protected=()):
    agent = SimpleNamespace(coding_final_gate=mode, coding_final_gate_rounds=rounds)
    loop = SimpleNamespace(
        _config=SimpleNamespace(coding=True, model=SimpleNamespace(name=model, details={})),
        _ctx=SimpleNamespace(project_root=str(root), conversation_id="c1", request_protected=tuple(protected),
                             plan_mode=False, restricted=False, delegation_depth=0),
        _services=SimpleNamespace(settings=SimpleNamespace(agent=agent), checkpoints=Checkpoints(list(changes))),
        _trace=Trace(), echo_request=request, modified_files=[root / "x"], tool_log=list(log),
        tool_outputs=list(outputs), edit_log_indexes=set(edits), notes=[])
    loop.add_note = loop.notes.append
    return loop


def write(root: Path, files: dict) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


def test_active_by_size():
    root = Path(".")
    assert final_gate.active(make_loop(root, "x"))
    assert not final_gate.active(make_loop(root, "x", model="qwen3-coder:30b"))
    assert final_gate.active(make_loop(root, "x", model="qwen3-coder:30b", mode="on"))
    assert not final_gate.active(make_loop(root, "x", mode="off"))


@pytest.mark.parametrize("text, pairs", [
    ("Rename Customer to Client everywhere", [("Customer", "Client")]),
    ("Rinomina la classe Customer in Client e sposta crm/customer.py in crm/client.py",
     [("Customer", "Client"), ("crm/customer.py", "crm/client.py")]),
    ("`get_user` diventa `fetch_user`", [("get_user", "fetch_user")]),
    ("move on to the next step", []),
    ("Fix the bug in parser.py", []),
])
def test_rename_pairs(text, pairs):
    assert final_gate.rename_pairs(text) == pairs


def test_failed_command_after_the_last_edit_blocks_then_is_reported(tmp_path):
    failing = "Exit code: 1\n--- output ---\nTraceback (most recent call last):\n  ...\nValueError: naive datetime\n"
    loop = make_loop(tmp_path, "Replace utcnow", log=[("edit_file", True), ("run_python", False)],
                     outputs=["ok", failing], edits={0}, rounds=1)
    assert asyncio.run(final_gate.end_gate(loop))
    assert "run_python" in loop.notes[0] and "ValueError: naive datetime" in loop.notes[0]
    assert "Nothing is reverted" in loop.notes[0]
    assert not asyncio.run(final_gate.end_gate(loop))            # rounds spent: the end goes on, reported
    assert final_gate.report_lines(loop) and loop._trace.events[-1][0] == "final_gate_open"


def test_a_failure_before_the_edit_or_a_quiet_grep_does_not_block(tmp_path):
    failing = "Exit code: 1\n--- output ---\nTraceback (most recent call last):\nKeyError: 'a'\n"
    before = make_loop(tmp_path, "x", log=[("run_python", False), ("edit_file", True)], outputs=[failing, "ok"],
                       edits={1})
    assert final_gate.command_failure(before) == []
    grep = make_loop(tmp_path, "x", log=[("edit_file", True), ("run_shell", False)],
                     outputs=["ok", "Exit code: 1\n--- output ---\n(no output)"], edits={0})
    assert final_gate.command_failure(grep) == []


def test_old_names_left_by_a_rename(tmp_path):
    write(tmp_path, {"crm/client.py": "class Client:\n    pass\n", "app.py": "from crm.client import Client\n",
                     "README.md": "Use Customer to store people.\n", "notes.md": "Customer was renamed to Client\n"})
    lines = final_gate.leftover_names(tmp_path, [("Customer", "Client")])
    assert len(lines) == 1 and "README.md:1" in lines[0] and "notes.md" not in lines[0]
    write(tmp_path, {"crm/customer.py": "", "main.py": "import crm.customer\n"})
    lines = final_gate.leftover_names(tmp_path, [("crm/customer.py", "crm/client.py")])
    assert any("is still there" in line for line in lines)
    assert any("main.py:1" in line for line in lines)


def test_no_rename_done_yet_does_not_claim_old_names(tmp_path):
    write(tmp_path, {"a.py": "class Customer: pass\n"})
    assert final_gate.leftover_names(tmp_path, [("Customer", "Client")]) == []


def test_old_names_in_protected_files_are_not_the_models_to_fix(tmp_path):
    write(tmp_path, {"a.py": "class Client: pass\n", "tests/test_a.py": "from a import Customer\n"})
    assert final_gate.leftover_names(tmp_path, [("Customer", "Client")], ("<tests>",)) == []


def test_readme_named_without_extension_is_in_scope(tmp_path):
    write(tmp_path, {"crm/client.py": "class Client: pass\n", "README.md": "Client docs\n",
                     "other/unrelated.py": "x = 2\n"})
    changes = [(tmp_path / "crm/client.py", "class Customer: pass\n"), (tmp_path / "README.md", "Customer docs\n"),
               (tmp_path / "other/unrelated.py", "x = 1\n")]
    loop = make_loop(tmp_path, "Rename Customer to Client in crm/client.py and update the README", changes=changes)
    lines = final_gate.out_of_scope(loop, tmp_path, changes, loop.echo_request,
                                    final_gate.rename_pairs(loop.echo_request))
    assert lines and "other/unrelated.py" in lines[0] and "README" not in lines[0]


def test_protected_paths_changed(tmp_path):
    write(tmp_path, {"tests/test_a.py": "assert True\n", "a.py": "y = 1\n"})
    changes = [(tmp_path / "tests/test_a.py", "assert False\n"), (tmp_path / "a.py", "y = 0\n")]
    lines = final_gate.protected_touched(tmp_path, changes, ("<tests>",))
    assert len(lines) == 1 and "tests/test_a.py" in lines[0] and "a.py," not in lines[0]


def test_large_model_never_gated(tmp_path):
    failing = "Exit code: 1\n--- output ---\nTraceback (most recent call last):\nKeyError: 'a'\n"
    loop = make_loop(tmp_path, "x", model="qwen3-coder:30b", log=[("edit_file", True), ("run_python", False)],
                     outputs=["ok", failing], edits={0})
    assert not asyncio.run(final_gate.end_gate(loop)) and loop.notes == []
