"""
Tests of the coding tools, second round (ds4-inspired):
anchored [upto] edits, refusal of files changed since they were read, atomic writes,
numbered excerpt after edits, byte-limited reads with continuation, terminal output
hygiene and head/tail observations of long outputs.
"""

import asyncio
import os
import stat

import pytest

from engine.core.atomic_write import AtomicWriteError, atomic_write
from engine.coding.analysis.output_digest import (command_observation, log_observation, smart_truncate, terminal_safe_text)
from engine.tools.files.edit import EditError, Replacement, apply_replacement, edit_excerpt


def make_context(services, project_root=None, model_name="m"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name=model_name, services=services, emit=emit,
                       project_root=project_root)


def run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


SOURCE = (
    "import os\n"
    "\n"
    "def load(path):\n"
    "    rows = []\n"
    "    for line in open(path):\n"
    "        rows.append(line)\n"
    "    return rows\n"
    "\n"
    "def save(path, rows):\n"
    "    with open(path, 'w') as f:\n"
    "        f.writelines(rows)\n"
    "    return rows\n"
)


# --------------------------------------------------------------------------- #
# 1. Anchored [upto] edits
# --------------------------------------------------------------------------- #

def test_upto_replaces_span_from_unique_head_to_tail():
    result = apply_replacement(SOURCE, Replacement("def load(path):\n[upto]\n        rows.append(line)\n    return rows\n",
                                                   "def load(path):\n    return list(open(path))\n"))
    assert "def load(path):\n    return list(open(path))\n\ndef save" in result
    assert "rows.append" not in result and "f.writelines(rows)\n    return rows\n" in result   # save untouched


def test_upto_tail_may_appear_before_head_but_must_be_unique_after_it():
    # "return rows" appears in load AND save: after the head "def save" it is unique
    result = apply_replacement(SOURCE, Replacement("def save(path, rows):\n[upto]\n    return rows", "def save(path, rows):\n    pass"))
    assert result.endswith("def save(path, rows):\n    pass\n") and "def load(path):\n    rows = []" in result


def test_upto_errors_head_and_tail():
    with pytest.raises(EditError, match="more than one \\[upto\\]"):
        apply_replacement(SOURCE, Replacement("def load(path):\n[upto]\n    rows = []\n[upto]\n    return rows", "x"))
    with pytest.raises(EditError, match="(?s)HEAD before \\[upto\\] was not found.*Nearest lines"):
        apply_replacement(SOURCE, Replacement("def lode(path):\n[upto]\n    return rows", "x"))
    with pytest.raises(EditError, match="HEAD before \\[upto\\] appears 2 times"):
        apply_replacement(SOURCE, Replacement("    return rows\n[upto]\ndef save", "x"))
    with pytest.raises(EditError, match="TAIL after \\[upto\\] was not found after the HEAD"):
        apply_replacement(SOURCE, Replacement("def save(path, rows):\n[upto]\n    rows = []", "x"))
    with pytest.raises(EditError, match="TAIL after \\[upto\\] appears 2 times after the HEAD.*generic"):
        apply_replacement(SOURCE, Replacement("def load(path):\n[upto]\n    return rows", "x"))
    with pytest.raises(EditError, match="after \\[upto\\] is empty"):
        apply_replacement(SOURCE, Replacement("def load(path):\n[upto]\n\n", "x"))
    with pytest.raises(EditError, match="replace_all"):
        apply_replacement(SOURCE, Replacement("def load(path):\n[upto]\n    rows = []", "x", replace_all=True))


def test_literal_upto_text_in_file_is_edited_normally():
    content = 'MARKER = "[upto]"\nother = 1\n'
    assert apply_replacement(content, Replacement('MARKER = "[upto]"', 'MARKER = "[to]"')) == 'MARKER = "[to]"\nother = 1\n'


def test_normal_tolerant_matching_still_works():
    """agent.edit_matching tolerant (exact refuses it: tests/unit/tools/files/test_exact_edit.py)."""
    source = "class A:\n    def f(self):\n        return 1\n"
    result = apply_replacement(source, Replacement("def f(self):\n    return 1", "def f(self):\n    return 2"),
                               tolerant=True)
    assert result == "class A:\n    def f(self):\n        return 2\n"


def test_upto_in_multi_edit(services, tmp_path):
    from engine.tools.files.edit import MultiEditTool
    from engine.tools.files.files import ReadFileTool

    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, project_root=tmp_path)
    assert run(ReadFileTool(), {"path": "m.py"}, context).ok
    result = run(MultiEditTool(), {"path": "m.py", "edits": [
        {"old_text": "def load(path):\n[upto]\n        rows.append(line)\n", "new_text": "def load(path):\n    rows = list(open(path))\n"},
        {"old_text": "import os", "new_text": "import sys"},
    ]}, context)
    assert result.ok, result.output
    text = (tmp_path / "m.py").read_text()
    assert text.startswith("import sys\n") and "rows = list(open(path))\n    return rows" in text
    failed = run(MultiEditTool(), {"path": "m.py", "edits": [
        {"old_text": "import sys", "new_text": "import re"},
        {"old_text": "def save(path, rows):\n[upto]\n}", "new_text": "x"}]}, context)
    assert not failed.ok and "edit 2 of 2" in failed.output and "no change applied" in failed.output
    assert (tmp_path / "m.py").read_text() == text                            # all or nothing


# --------------------------------------------------------------------------- #
# 2. Files changed since they were read
# --------------------------------------------------------------------------- #

def test_changed_file_is_refused_until_read_again(services, tmp_path):
    from engine.tools.files.edit import EditFileTool
    from engine.tools.files.files import ReadFileTool, WriteFileTool

    target = tmp_path / "a.py"
    target.write_text("x = 1\n")
    context = make_context(services, project_root=tmp_path)
    run(ReadFileTool(), {"path": "a.py"}, context)
    # Our own edits keep the registry current: a second edit needs no new read
    assert run(EditFileTool(), {"path": "a.py", "old_text": "x = 1", "new_text": "x = 2"}, context).ok
    assert run(EditFileTool(), {"path": "a.py", "old_text": "x = 2", "new_text": "x = 3"}, context).ok
    # Same size, same mtime second: only the hash/inode/ns catch it (VS Code saving the file)
    stamp = target.stat()
    target.write_text("y = 3\n")
    os.utime(target, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    refused = run(EditFileTool(), {"path": "a.py", "old_text": "y = 3", "new_text": "y = 4"}, context)
    assert not refused.ok and "file changed since it was last read" in refused.output and "read it again" in refused.output
    written = run(WriteFileTool(), {"path": "a.py", "content": "z = 0\n"}, context)
    assert not written.ok and "changed since it was last read" in written.output
    assert target.read_text() == "y = 3\n"
    run(ReadFileTool(), {"path": "a.py"}, context)
    assert run(EditFileTool(), {"path": "a.py", "old_text": "y = 3", "new_text": "y = 4"}, context).ok


def test_touch_without_content_change_is_not_a_change(services, tmp_path):
    from engine.tools.files.edit import EditFileTool
    from engine.tools.files.files import ReadFileTool

    target = tmp_path / "a.py"
    target.write_text("x = 1\n")
    context = make_context(services, project_root=tmp_path)
    run(ReadFileTool(), {"path": "a.py"}, context)
    os.utime(target, (1, 1))
    assert run(EditFileTool(), {"path": "a.py", "old_text": "x = 1", "new_text": "x = 2"}, context).ok


def test_never_read_rules_unchanged(services, tmp_path):
    from engine.tools.files.edit import EditFileTool
    from engine.tools.files.files import WriteFileTool

    (tmp_path / "old.py").write_text("a = 1\n")
    context = make_context(services, project_root=tmp_path)
    refused = run(WriteFileTool(), {"path": "old.py", "content": "b = 1\n"}, context)
    assert not refused.ok and "read the file first" in refused.output           # as before
    refused = run(EditFileTool(), {"path": "old.py", "old_text": "a  =  1", "new_text": "a = 2"}, context)
    assert not refused.ok and "read the file first" in refused.output           # as before
    created = run(WriteFileTool(), {"path": "new.py", "content": "c = 1\n"}, context)
    assert created.ok and (tmp_path / "new.py").read_text() == "c = 1\n"


def test_undo_updates_the_registry(services, tmp_path):
    from engine.tools.files.edit import EditFileTool
    from engine.tools.files.files import ReadFileTool
    from engine.tools.code.project import UndoChangesTool

    target = tmp_path / "x.py"
    target.write_text("A = 1\n")
    context = make_context(services, project_root=tmp_path)
    other = make_context(services, project_root=tmp_path)            # another chat that read the edited file
    services.checkpoints.begin(context.conversation_id, "turn")
    run(ReadFileTool(), {"path": "x.py"}, context)
    assert run(EditFileTool(), {"path": "x.py", "old_text": "A = 1", "new_text": "A = 2"}, context).ok
    run(ReadFileTool(), {"path": "x.py"}, other)
    wrong = run(UndoChangesTool(), {"action": "undo", "checkpoint_id": "latest"}, context)
    assert not wrong.ok and "must be a number" in wrong.output and target.read_text() == "A = 2\n"
    assert run(UndoChangesTool(), {"action": "undo"}, context).ok
    assert target.read_text() == "A = 1\n"
    refused = run(EditFileTool(), {"path": "x.py", "old_text": "A  = 1", "new_text": "A = 3"}, context)
    assert not refused.ok and "read the file first" in refused.output          # restored: read it again
    refused = run(EditFileTool(), {"path": "x.py", "old_text": "A = 1", "new_text": "A = 3"}, other)
    assert not refused.ok and "changed since it was last read" in refused.output
    run(ReadFileTool(), {"path": "x.py"}, context)
    assert run(EditFileTool(), {"path": "x.py", "old_text": "A = 1", "new_text": "A = 3"}, context).ok


def test_registry_keys_are_separate_paths(tmp_path):
    from engine.coding.workspace.file_versions import FileVersionRegistry

    registry = FileVersionRegistry()
    project, worktree = tmp_path / "proj" / "a.py", tmp_path / "wt" / "a.py"
    for path in (project, worktree):
        path.parent.mkdir()
        path.write_text("same\n")
    registry.record("chat", project)
    worktree.write_text("changed in the worktree\n")
    assert registry.changed_since_read("chat", project) is None
    assert registry.changed_since_read("chat", worktree) is None              # never read: no refusal from this check
    assert registry.problem_before_edit("chat", worktree).startswith("read the file first")


# --------------------------------------------------------------------------- #
# 3. Atomic writes
# --------------------------------------------------------------------------- #

def test_atomic_write_preserves_mode_and_follows_symlinks(tmp_path):
    target = tmp_path / "script.sh"
    target.write_text("echo 1\n")
    target.chmod(0o750)
    inode = target.stat().st_ino
    atomic_write(target, "echo 2\n")
    assert target.read_text() == "echo 2\n" and stat.S_IMODE(target.stat().st_mode) == 0o750
    assert target.stat().st_ino != inode                                       # replaced, not rewritten in place
    link = tmp_path / "link.sh"
    link.symlink_to(target)
    atomic_write(link, "echo 3\n")
    assert link.is_symlink() and target.read_text() == "echo 3\n"
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".carlegid-tmp")]   # no temporary left


def test_atomic_write_refuses_hard_links(services, tmp_path):
    from engine.tools.files.edit import EditFileTool
    from engine.tools.files.files import ReadFileTool

    target = tmp_path / "a.py"
    target.write_text("x = 1\n")
    os.link(target, tmp_path / "b.py")
    with pytest.raises(AtomicWriteError, match="hard-linked"):
        atomic_write(target, "x = 2\n")
    context = make_context(services, project_root=tmp_path)
    run(ReadFileTool(), {"path": "a.py"}, context)
    result = run(EditFileTool(), {"path": "a.py", "old_text": "x = 1", "new_text": "x = 2"}, context)
    assert not result.ok and "hard-linked" in result.output and target.read_text() == "x = 1\n"


def test_atomic_write_new_file_uses_umask(tmp_path):
    path = atomic_write(tmp_path / "new.txt", b"data")
    assert path.read_bytes() == b"data"
    assert stat.S_IMODE(path.stat().st_mode) == 0o666 & ~_current_umask()


def _current_umask():
    old = os.umask(0)
    os.umask(old)
    return old


# --------------------------------------------------------------------------- #
# 4. Numbered excerpt after edits
# --------------------------------------------------------------------------- #

def test_edit_result_has_numbered_excerpt_and_shift(services, tmp_path):
    from engine.tools.files.edit import EditFileTool
    from engine.tools.files.files import ReadFileTool

    lines = [f"line_{n} = {n}" for n in range(1, 41)]
    (tmp_path / "f.py").write_text("\n".join(lines) + "\n")
    context = make_context(services, project_root=tmp_path)
    run(ReadFileTool(), {"path": "f.py"}, context)
    result = run(EditFileTool(), {"path": "f.py", "old_text": "line_10 = 10", "new_text": "line_10 = 10\nextra_a = 1\nextra_b = 2"},
                 context)
    assert result.ok and "+extra_a = 1" not in result.output                   # the excerpt replaces the diff
    assert "+extra_a = 1" in result.display_output                             # the chat still shows it
    assert "lines 6-20 of 42 (after the edit)" in result.output
    assert "    6  line_6 = 6" in result.output and "   11  extra_a = 1" in result.output
    assert "   20  line_18 = 18" in result.output and "line_19 = 19" not in result.output
    assert "old line 11 is now line 13; line numbers below this point moved by +2" in result.output


def test_large_edit_excerpt_shows_head_and_tail():
    before = "start\nend\n"
    after = "start\n" + "".join(f"new_{n}\n" for n in range(1, 61)) + "end\n"
    excerpt = edit_excerpt(before, after, "f.py")
    assert "   19  new_18" in excerpt and "new_19\n" not in excerpt and "new_20\n" not in excerpt
    assert "... 24 edited lines omitted ..." in excerpt and "   44  new_43" in excerpt and "   62  end" in excerpt
    assert "moved by +60" in excerpt


def test_excerpt_without_shift_and_for_deletions():
    assert "Line shift" not in edit_excerpt("a\nb\nc\n", "a\nB\nc\n", "f")
    deleted = edit_excerpt("a\nb\nc\nd\n", "a\nd\n", "f")
    assert "old line 4 is now line 2; line numbers below this point moved by -2" in deleted


# --------------------------------------------------------------------------- #
# 5. Byte-limited reads
# --------------------------------------------------------------------------- #

def test_minified_single_line_read_continues_mid_line(services, tmp_path):
    from engine.tools.files.files import ReadFileTool

    # 300 KB single line with multi-byte characters (cuts must not split them)
    content = ("var a=1;function f(x){return x*2}/*è€*/" * 8000)[:300_000]
    (tmp_path / "app.min.js").write_text(content + "\n", encoding="utf-8")
    services.settings.agent.read_max_bytes = 65536
    services.settings.ollama.num_ctx = 131072
    context = make_context(services, project_root=tmp_path)
    pieces, arguments, calls = [], {"path": "app.min.js"}, 0
    while True:
        calls += 1
        output = run(ReadFileTool(), arguments, context).output
        body, _, footer = output.partition("\n[lines ")
        label = "    1 (continued)  " if arguments.get("byte_offset") else "    1  "
        assert body.startswith(label)
        pieces.append(body[len(label):])
        assert len(body.encode()) <= 65536 + 40
        if "byte_offset=" not in footer:
            break
        offset = int(footer.split("byte_offset=")[1].rstrip("]\n"))
        assert "Read truncated at byte limit. Continue with start_line=1, byte_offset=" in footer
        arguments = {"path": "app.min.js", "start_line": 1, "byte_offset": offset}
    assert "".join(pieces) == content and calls == len(content.encode()) // 65536 + 1


def test_read_cap_and_default_lines_follow_context(services, tmp_path):
    from engine.tools.files.files import ReadFileTool, default_read_lines, read_byte_cap

    assert (default_read_lines(8192), default_read_lines(16384), default_read_lines(32768)) == (120, 240, 500)
    assert read_byte_cap(65536, 8192) == 8192 and read_byte_cap(65536, 262144) == 65536 and read_byte_cap(65536, 0) == 65536
    (tmp_path / "long.txt").write_text("".join(f"row {n}\n" for n in range(1, 1001)))
    services.settings.ollama.num_ctx = 8192
    context = make_context(services, project_root=tmp_path)
    output = run(ReadFileTool(), {"path": "long.txt"}, context).output
    assert "[lines 1-120 of 1000]" in output and "[Continue with start_line=121]" in output
    services.memory_planner._decisions[context.model_name] = {"num_ctx": 65536}      # planned window of the model
    assert "[lines 1-500 of 1000]" in run(ReadFileTool(), {"path": "long.txt"}, context).output
    assert "[lines 3-4 of 1000]" in run(ReadFileTool(), {"path": "long.txt", "start_line": 3, "max_lines": 2}, context).output


def test_read_stops_at_line_boundary_and_rejects_binary(services, tmp_path):
    from engine.tools.files.files import ReadFileTool

    services.settings.agent.read_max_bytes = 4096
    (tmp_path / "rows.txt").write_text("".join(f"{n:04d}" + "x" * 95 + "\n" for n in range(1, 101)))
    context = make_context(services, project_root=tmp_path)
    output = run(ReadFileTool(), {"path": "rows.txt"}, context).output
    assert "[lines 1-40 of 100]" in output and "Continue with start_line=41, byte_offset=0]" in output
    (tmp_path / "blob.bin").write_bytes(b"\x00\x01\x02")
    assert not run(ReadFileTool(), {"path": "blob.bin"}, context).ok


# --------------------------------------------------------------------------- #
# 6-7. Terminal hygiene and head/tail observations
# --------------------------------------------------------------------------- #

def test_terminal_safe_text_strips_escapes_and_keeps_content():
    raw = ("\x1b[1;31mFAILED\x1b[0m test_a \x1b]0;window title\x07done \x1b]8;;http://x\x1b\\link\x1b]8;;\x1b\\"
           "\x1b[2K\x1b[1Gprogress 50%\rprogress 100%\r\n\x07bell\x00\x1b(B\ttab è")
    clean = terminal_safe_text(raw)
    assert clean == "FAILED test_a done linkprogress 50%\nprogress 100%\nbell\ttab è"
    assert "\x1b" not in clean and smart_truncate(clean, 1000) == clean


def test_run_shell_output_is_clean(services, tmp_path):
    from engine.tools.code.execution import RunShellTool

    context = make_context(services, project_root=tmp_path)
    result = run(RunShellTool(), {"command": "printf '\\033[32mgreen\\033[0m ok\\n'"}, context)
    assert "green ok" in result.output and "\x1b" not in result.output


def test_long_command_output_head_tail_with_log(services, tmp_path):
    lines = [f"line {n}" for n in range(1, 5001)]
    lines[2500] = "ValueError: something broke in the middle"
    log = tmp_path / "logs" / "cmd.log"
    view = command_observation("\n".join(lines), 4000, log)
    assert log.read_text().count("\n") == 4999                                # the full output is kept on disk
    assert f"full log in {log}" in view and "<head>\nline 1\nline 2" in view
    assert "ValueError: something broke" in view and view.rstrip().endswith("line 5000\n</tail>")
    assert len(view) < 4000 + 500
    assert command_observation("short \x1b[1mbold\x1b[0m", 4000, log) == "short bold"


def test_background_log_first_head_then_tail(tmp_path):
    log = tmp_path / "server.log"
    log.write_text("".join(f"boot {n}\n" for n in range(1, 301)))
    first = log_observation(log, first=True, running=True)
    assert f"output_path={log}" in first and "<head -100" in first and "boot 1\n" in first and "boot 100\n" in first
    assert "boot 101\n" not in first
    running = log_observation(log, first=False, running=True)
    assert "<tail -4" in running and running.count("boot ") == 4 and "boot 300" in running
    finished = log_observation(log, first=False, running=False)
    assert "<tail -20" in finished and "boot 281\n" in finished and "boot 280\n" not in finished


def test_shell_session_background_logs_observations(services, tmp_path):
    from engine.tools.code.shell_session import ShellSessionTool

    context = make_context(services, project_root=tmp_path)
    tool = ShellSessionTool()

    async def scenario():
        started = await tool.run({"action": "start", "name": "gen", "command": "for i in $(seq 1 300); do echo \"n $i\"; done"},
                                 context)
        assert started.ok
        process = context.services.shells.background(context.conversation_id)["gen"]
        await process.process.wait()
        first = await tool.run({"action": "logs", "name": "gen"}, context)
        later = await tool.run({"action": "logs", "name": "gen"}, context)
        explicit = await tool.run({"action": "logs", "name": "gen", "lines": 3}, context)
        session = await tool.run({"action": "run", "command": "printf '\\033[31mred\\033[0m\\n'"}, context)
        await context.services.shells.close_conversation(context.conversation_id)
        return first, later, explicit, session

    first, later, explicit, session = asyncio.run(scenario())
    assert "<head -100" in first.output and "n 1\n" in first.output and "output_path=" in first.output
    assert "<tail -20" in later.output and "n 300" in later.output and "n 280\n" not in later.output
    assert explicit.output.rstrip().endswith("n 298\nn 299\nn 300")
    assert "red" in session.output and "\x1b" not in session.output


def test_an_exact_unique_old_text_needs_no_read(services, tmp_path):
    """
    G29 (agent.edit_matching tolerant only; exact closes it: test_exact_edit.py): v2 lost 4 edits to "read the file
    first" although old_text matched exactly; what changed since a read stays.
    """
    from engine.tools.files.edit import EditFileTool
    from engine.tools.files.files import ReadFileTool

    services.settings.agent.edit_matching = "tolerant"
    target = tmp_path / "m.py"
    target.write_text("a = 1\nb = 1\nb = 1\n")
    context = make_context(services, project_root=tmp_path)
    assert run(EditFileTool(), {"path": "m.py", "old_text": "a = 1", "new_text": "a = 2"}, context).ok
    repeated = make_context(services, project_root=tmp_path)
    refused = run(EditFileTool(), {"path": "m.py", "old_text": "b = 1", "new_text": "b = 2"}, repeated)
    assert not refused.ok and "read the file first" in refused.output          # not unique: no proof
    assert run(ReadFileTool(), {"path": "m.py"}, context).ok
    target.write_text("a = 3\nb = 1\nb = 1\n")
    stale = run(EditFileTool(), {"path": "m.py", "old_text": "a = 3", "new_text": "a = 4"}, context)
    assert not stale.ok and "changed since it was last read" in stale.output


def test_list_directory_in_a_project_is_name_and_size(services, tmp_path):
    """G41: 90 padded chars a line with a date no code task reads; outside a project the listing stays as it was."""
    from engine.tools.files.files import ListDirectoryTool

    project = tmp_path / "proj"
    (project / "pkg").mkdir(parents=True)
    (project / "a.py").write_text("x = 1\n")
    listing = run(ListDirectoryTool(), {"path": str(project)}, make_context(services, project_root=project)).output
    assert listing.splitlines()[1:] == ["pkg/", "a.py  0.0 KB"]
    services.settings.agent.coding_compact_results = False     # on, the short form applies outside a project too
    assert "FILE  a.py" in run(ListDirectoryTool(), {"path": str(project)}, make_context(services)).output
