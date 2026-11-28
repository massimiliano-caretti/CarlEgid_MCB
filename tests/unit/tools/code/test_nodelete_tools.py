"""
Deletion guard through the real tools (run_python, run_shell, the trash, MCP tools, undo_changes, internal runs):
the explicit confirmation is never covered by full access / "Always allow" / an "auto" policy / an automation's
automatic answer; a network user is refused; code the static rules cannot read (getattr / exec / base64) that deletes
a project file finds it restored afterwards, and the user is told; a snapshot that cannot be taken asks first.
Real bubblewrap where it works (the task sandbox), otherwise the code runs without isolation (profile off).
"""

from __future__ import annotations

import asyncio
import base64
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.sandbox import core as sb
from engine.tools.framework.base import ToolContext


@dataclass
class Recorder:
    """emit() of a chat: records the events and answers the permission dialogs like a given client would."""
    services: object
    answer: str | None = None                      # decision sent back to every permission request (None = none)
    events: list = field(default_factory=list)

    async def __call__(self, event):
        self.events.append(event)
        if event.type == "permission_request" and self.answer is not None:
            request_id = event.data["request_id"]
            asyncio.get_running_loop().call_soon(self.services.permissions.resolve, request_id, self.answer)

    def destructive(self):
        return [e for e in self.events if e.type == "permission_request" and e.data.get("destructive")]

    def statuses(self):
        return [e.data.get("text", "") for e in self.events if e.type == "status"]


@pytest.fixture()
def chat(services, tmp_path, monkeypatch):
    from engine.security.permissions import permission_manager
    monkeypatch.setattr(permission_manager, "PERMISSION_TIMEOUT_S", 5)      # an unanswered dialog never hangs a test
    project = tmp_path / "proj"
    (project / "src").mkdir(parents=True)
    (project / "data.csv").write_text("a,b\n1,2\n")
    (project / "notes.txt").write_text("my notes\n")
    (project / "src" / "app.py").write_text("print('app')\n")
    services.settings.agent.sandbox = "task" if sb.bwrap_works() else "off"
    services.settings.agent.python_executable = Path(sys.executable)
    conversation_id = services.conversations.create_conversation()["id"]
    services.checkpoints.begin(conversation_id, "turn 1")
    recorder = Recorder(services)
    context = ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=recorder,
                          project_root=project)
    return SimpleNamespace(project=project, context=context, recorder=recorder, services=services, id=conversation_id)


def run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


OBFUSCATED = {
    "getattr": "import os\ngetattr(os, 're' + 'move')('data.csv')\n",
    "exec": "exec(\"import os; os.\" + \"unlink('data.csv')\")\n",
    "base64": "import base64\nexec(base64.b64decode('{code}').decode())\n".format(
        code=base64.b64encode(b"import shutil, os\nos.remove('data.csv')\nshutil.rmtree('src')\n").decode()),
}


@pytest.mark.parametrize("variant", sorted(OBFUSCATED))
def test_obfuscated_python_delete_is_restored_and_the_user_told(chat, variant):
    from engine.tools.code.execution import RunPythonTool

    result = run(RunPythonTool(), {"code": OBFUSCATED[variant], "filename": "cleanup.py"}, chat.context)
    assert not chat.recorder.destructive()                          # the static rules could not read it
    assert (chat.project / "data.csv").read_text() == "a,b\n1,2\n"     # ... and the snapshot put it back
    assert (chat.project / "src" / "app.py").read_text() == "print('app')\n"
    assert "CarlEgid RESTORED" in result.output
    assert result.cards and result.cards[0]["kind"] == "deletion_guard" and result.cards[0]["restored_count"] >= 1
    assert any("restored" in text for text in chat.recorder.statuses())


def test_a_computed_python_delete_target_is_asked_first(chat):
    """A path the script computes while it runs cannot be judged in advance: the explicit dialog (fail closed)."""
    from engine.tools.code.execution import RunPythonTool

    chat.recorder.answer = "deny"
    code = "import os\nname = ''.join(['d', 'ata.csv'])\nos.remove(name)\n"
    result = run(RunPythonTool(), {"code": code, "filename": "cleanup.py"}, chat.context)
    assert chat.recorder.destructive()
    assert "DENIED" in result.output and (chat.project / "data.csv").exists()


def test_shell_obfuscated_delete_is_restored(chat):
    from engine.tools.code.execution import RunShellTool

    encoded = base64.b64encode(b"rm notes.txt").decode()
    chat.recorder.answer = "allow_once"          # D67: a decoded script piped to a shell is a destructive-class
    result = run(RunShellTool(), {"command": f"echo {encoded} | base64 -d | sh"}, chat.context)   # dialog
    assert (chat.project / "notes.txt").read_text() == "my notes\n"
    assert "DESTRUCTIVE ACTION REFUSED" in result.output          # a plain approval never covers it


def test_harmless_runs_add_nothing(chat):
    from engine.tools.code.execution import RunPythonTool, RunShellTool

    python = run(RunPythonTool(), {"code": "print(open('data.csv').read())", "filename": "read.py"}, chat.context)
    shell = run(RunShellTool(), {"command": "ls src && echo made > made_here.txt && rm made_here.txt"}, chat.context)
    for result in (python, shell):
        assert "deletion guard" not in result.output and not result.cards
    assert not chat.recorder.destructive()


@pytest.mark.parametrize("mode", ["full_access", "always_allow", "auto_policy"])
def test_automatic_approvals_never_cover_a_delete(chat, mode):
    from engine.tools.code.execution import RunShellTool

    permissions = chat.services.permissions
    if mode == "full_access":
        permissions.set_full_access(chat.id, True)
    elif mode == "always_allow":
        permissions._chat_grants.setdefault(chat.id, set()).add("run_shell")
    else:
        permissions.set_policy("run_shell", "auto")
    chat.recorder.answer = "allow_once"                              # what an automation answers automatically
    result = run(RunShellTool(), {"command": "rm data.csv"}, chat.context)
    assert chat.recorder.destructive(), "the explicit destructive dialog is always shown"
    assert not result.ok and "REFUSED" in result.output
    assert (chat.project / "data.csv").exists()


def test_denied_and_unanswered_deletes_do_not_run(chat):
    from engine.tools.code.execution import RunPythonTool

    chat.recorder.answer = "deny"
    result = run(RunPythonTool(), {"code": "import os\nos.remove('data.csv')"}, chat.context)
    assert "DENIED" in result.output and (chat.project / "data.csv").exists()


def test_confirmed_delete_goes_to_the_trash_and_can_be_restored(chat):
    from engine.storage.trash import Trash
    from engine.tools.code.execution import RunShellTool

    chat.recorder.answer = "confirm_destructive"
    result = run(RunShellTool(), {"command": "rm data.csv"}, chat.context)
    assert result.ok and not (chat.project / "data.csv").exists()
    assert "trash" in result.output
    trash = Trash.for_services(chat.services)
    (entry,) = trash.list()
    assert entry["original"] == str((chat.project / "data.csv").resolve())
    trash.restore(entry["id"])
    assert (chat.project / "data.csv").read_text() == "a,b\n1,2\n"


def test_a_network_user_is_refused_without_a_dialog(chat):
    from engine.tools.code.execution import RunShellTool

    chat.context.restricted = True
    chat.recorder.answer = "confirm_destructive"
    result = run(RunShellTool(), {"command": "rm data.csv"}, chat.context)
    assert "network cannot delete" in result.output and not chat.recorder.destructive()
    assert (chat.project / "data.csv").exists()


def test_snapshot_beyond_the_limits_asks_first(chat):
    from engine.tools.code.execution import RunShellTool

    chat.services.settings.safety.deletion_snapshot_max_files = 2
    chat.recorder.answer = "deny"
    result = run(RunShellTool(), {"command": "echo ran > marker.txt"}, chat.context)
    (request,) = chat.recorder.destructive()
    assert request.data["destructive"]["items"][0]["kind"] == "unprotected"
    assert "DENIED" in result.output and not (chat.project / "marker.txt").exists()      # never ran
    chat.recorder.answer = "confirm_destructive"                                        # the user accepts the risk
    result = run(RunShellTool(), {"command": "echo ran > marker.txt"}, chat.context)
    assert result.ok and (chat.project / "marker.txt").exists()
    asked = len(chat.recorder.destructive())
    run(RunShellTool(), {"command": "echo again >> marker.txt"}, chat.context)       # same turn: accepted once
    assert len(chat.recorder.destructive()) == asked
    chat.recorder.answer = "allow_once"                                             # a delete still asks, always
    assert "REFUSED" in run(RunShellTool(), {"command": "rm data.csv"}, chat.context).output
    chat.services.checkpoints.begin(chat.id, "turn 2")                              # a new turn asks again
    chat.recorder.answer = "deny"
    assert "DENIED" in run(RunShellTool(), {"command": "echo x > marker2.txt"}, chat.context).output


def test_snapshot_off_runs_as_before(chat):
    from engine.tools.code.execution import RunPythonTool

    chat.services.settings.safety.deletion_snapshot = False
    result = run(RunPythonTool(), {"code": OBFUSCATED["getattr"]}, chat.context)
    assert not (chat.project / "data.csv").exists() and "deletion guard" not in result.output


def test_carlegids_own_scratch_cleanup_still_works(chat):
    from engine.coding.workspace.scratch import scratch_dir
    from engine.tools.code.execution import RunShellTool

    scratch = scratch_dir(chat.context)
    (scratch / "probe").mkdir()
    (scratch / "probe" / "x.py").write_text("1")
    result = run(RunShellTool(), {"command": 'rm -rf "$CARLEGID_SCRATCH/probe"'}, chat.context)
    assert result.ok and not (scratch / "probe").exists() and not chat.recorder.destructive()


def test_internal_runs_refuse_static_deletes_and_restore_dynamic_ones(chat):
    plan = sb.plan_for(chat.context, purpose=sb.PURPOSE_TESTS, cwd=chat.project)

    async def scenario(command):
        return await sb.run_sandboxed(sb.plan_for(chat.context, purpose=sb.PURPOSE_TESTS, cwd=chat.project), command,
                                      chat.project, 30, workspace=chat.context.workspace)

    refused = asyncio.run(scenario("rm -rf src && pytest"))                         # e.g. a CarlEgid.md command
    assert refused.code == 126 and "REFUSED" in refused.output and (chat.project / "src" / "app.py").exists()
    hidden = f"{sys.executable} -c \"import os; getattr(os, 'remove')('notes.txt')\""
    restored = asyncio.run(scenario(hidden))
    assert (chat.project / "notes.txt").exists() and "RESTORED" in restored.note()
    assert plan.net_context is chat.context


def test_mcp_delete_tools_confirm_explicitly(chat):
    from engine.integrations.mcp_bridge import McpTool
    from engine.security.guards.tool_deletes import KIND_DELETE, KIND_OVERWRITE, mcp_kind

    assert mcp_kind("delete_file") == mcp_kind("moveFile") == mcp_kind("git_rm") == KIND_DELETE
    assert mcp_kind("x", "Move or rename files and directories") == KIND_DELETE
    assert mcp_kind("write_file", "Create a new file or completely overwrite an existing file") == KIND_OVERWRITE
    assert mcp_kind("anything", annotations={"destructiveHint": True}) == KIND_DELETE
    assert mcp_kind("read_file", "Read the complete contents of a file") is None
    assert mcp_kind("list_dir", annotations={"readOnlyHint": True}) is None

    calls = []

    class Session:
        async def call_tool(self, name, arguments):
            calls.append(name)
            return SimpleNamespace(content=[SimpleNamespace(type="text", text="done")], is_error=False)

    connection = SimpleNamespace(name="filesystem", session=Session())
    delete = McpTool(connection, SimpleNamespace(name="delete_file", description="Delete a file", inputSchema={}))
    write = McpTool(connection, SimpleNamespace(name="write_file", description="Create a new file or completely "
                                                "overwrite an existing file", inputSchema={}))
    read = McpTool(connection, SimpleNamespace(name="read_file", description="Read a file", inputSchema={}))
    target = {"path": str(chat.project / "notes.txt")}
    assert delete.permission_plan(target, chat.context).confirms_itself
    assert write.permission_plan(target, chat.context).confirms_itself                # the file exists
    assert write.permission_plan({"path": str(chat.project / "new.txt")}, chat.context) is None
    assert read.permission_plan(target, chat.context) is None
    chat.services.permissions.set_full_access(chat.id, True)
    chat.recorder.answer = "allow_once"
    refused = run(delete, target, chat.context)
    assert "REFUSED" in refused.output and calls == [] and chat.recorder.destructive()
    chat.recorder.answer = "confirm_destructive"
    assert run(delete, target, chat.context).ok and calls == ["delete_file"]
    assert run(read, target, chat.context).ok and calls == ["delete_file", "read_file"]


def test_mcp_images_of_two_calls_in_the_same_second_are_both_kept(chat):
    import base64

    from engine.integrations.mcp_bridge import McpTool

    class Session:
        def __init__(self):
            self.count = 0

        async def call_tool(self, name, arguments):
            self.count += 1
            data = base64.b64encode(f"image {self.count}".encode()).decode()
            return SimpleNamespace(content=[SimpleNamespace(type="image", data=data, mimeType="image/png")],
                                   is_error=False)

    connection = SimpleNamespace(name="charts", session=Session())
    tool = McpTool(connection, SimpleNamespace(name="draw", description="Draw a chart", inputSchema={}))
    first, second = run(tool, {}, chat.context), run(tool, {}, chat.context)
    assert first.files[0] != second.files[0]
    assert first.files[0].read_bytes() == b"image 1" and second.files[0].read_bytes() == b"image 2"


def test_undo_of_an_earlier_turn_asks_and_keeps_deleted_files_in_the_trash(chat):
    from engine.coding.workspace.checkpoints import record_before_change
    from engine.storage.trash import Trash
    from engine.tools.code.project import UndoChangesTool

    created = chat.project / "report.md"
    record_before_change(chat.context, created, None)                    # turn 1 creates report.md
    created.write_text("delivered in turn 1, then edited by the user")
    chat.services.checkpoints.begin(chat.id, "turn 2")
    chat.recorder.answer = "deny"
    refused = run(UndoChangesTool(), {"action": "undo"}, chat.context)
    assert "DENIED" in refused.output and created.exists() and chat.recorder.destructive()
    chat.recorder.answer = "confirm_destructive"
    assert run(UndoChangesTool(), {"action": "undo"}, chat.context).ok
    assert not created.exists()
    (entry,) = Trash.for_services(chat.services).list()
    assert entry["original"] == str(created)


def test_undo_of_the_current_turn_needs_nothing(chat):
    from engine.coding.workspace.checkpoints import record_before_change
    from engine.tools.code.project import UndoChangesTool

    created = chat.project / "draft.md"
    record_before_change(chat.context, created, None)
    created.write_text("this turn's own draft")
    assert run(UndoChangesTool(), {"action": "undo"}, chat.context).ok
    assert not created.exists() and not chat.recorder.destructive()


def test_safety_settings_defaults_and_presets(services):
    from engine.agents.tool_choice.toolbox import PRESETS

    safety = services.settings.safety
    assert safety.deletion_guard and safety.deletion_snapshot and safety.trash_days == 30
    assert "__pycache__" in safety.deletion_snapshot_skip and "build" not in safety.deletion_snapshot_skip
    for preset in PRESETS.values():                                       # no preset carries a switch for it
        assert "deletion" not in str(preset.public())


def test_git_branch_switch_and_stash_are_not_undone_but_other_deletes_are(chat):
    import subprocess

    from engine.tools.code.execution import RunShellTool

    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(chat.project)]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "main"], check=True)
    subprocess.run([*git, "checkout", "-q", "-b", "feature"], check=True)
    (chat.project / "feature_only.py").write_text("F = 1\n")
    subprocess.run([*git, "add", "feature_only.py"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "feature"], check=True)
    chat.services.permissions.set_policy("run_shell", "auto")
    switched = run(RunShellTool(), {"command": "git -c user.name=t -c user.email=t@t checkout -q main"}, chat.context)
    assert switched.ok and not (chat.project / "feature_only.py").exists()             # git moved it: not restored
    assert "deletion guard" not in switched.output
    (chat.project / "wip.txt").write_text("work in progress")
    stashed = run(RunShellTool(), {"command": "git -c user.name=t -c user.email=t@t stash push -q -u"}, chat.context)
    assert stashed.ok and not (chat.project / "wip.txt").exists()                       # in the stash
    popped = run(RunShellTool(), {"command": "git stash pop -q"}, chat.context)
    assert popped.ok and (chat.project / "wip.txt").read_text() == "work in progress"
    # A git command that ALSO deletes an untracked file git never saw: that one comes back
    (chat.project / "mine.txt").write_text("never committed")
    hidden = base64.b64encode(b"rm mine.txt").decode()
    chat.recorder.answer = "deny"                # D67: the decoded script piped to a shell asks, and is refused here
    mixed = run(RunShellTool(), {"command": f"git status -s; echo {hidden} | base64 -d | sh"}, chat.context)
    assert (chat.project / "mine.txt").read_text() == "never committed" and not mixed.ok


def test_refactor_deletes_from_a_language_server_ask(chat):
    from engine.coding.lsp.edits import plan_from_workspace_edit
    from engine.coding.lsp.protocol import path_to_uri
    from engine.tools.code.refactor import RefactorRefused, RefactorTool

    doomed = chat.project / "src" / "app.py"
    edit = {"documentChanges": [{"kind": "delete", "uri": path_to_uri(doomed)}]}
    chat.recorder.answer = "deny"
    with pytest.raises(RefactorRefused, match="DENIED"):
        asyncio.run(RefactorTool()._apply(plan_from_workspace_edit(edit), chat.context, None))
    assert doomed.exists() and chat.recorder.destructive()
    # A rename inside the project keeps the content: no dialog
    before = len(chat.recorder.destructive())
    moved = {"documentChanges": [{"kind": "rename", "oldUri": path_to_uri(chat.project / "notes.txt"),
                                  "newUri": path_to_uri(chat.project / "docs.txt")}]}
    asyncio.run(RefactorTool()._apply(plan_from_workspace_edit(moved), chat.context, None))
    assert (chat.project / "docs.txt").read_text() == "my notes\n" and len(chat.recorder.destructive()) == before


def test_persistent_terminal_and_python_session(chat):
    from engine.tools.code.python_session import PythonSessionTool
    from engine.tools.code.shell_session import ShellSessionTool

    encoded = base64.b64encode(b"rm data.csv").decode()
    notes = str(chat.project / "notes.txt")

    async def scenario():
        shell = await ShellSessionTool().run({"action": "run", "command": f"echo {encoded} | base64 -d | sh"},
                                             chat.context)
        await chat.services.shells.close_conversation(chat.id)
        kernel = await PythonSessionTool().run({"code": f"import os\ngetattr(os, 'remove')({notes!r})"}, chat.context)
        await chat.services.kernels.reset(chat.id)
        return shell, kernel

    chat.recorder.answer = "deny"            # D67: the decoded script piped to a shell asks first; refused here
    shell, kernel = asyncio.run(scenario())
    assert (chat.project / "data.csv").read_text() == "a,b\n1,2\n" and not shell.ok
    assert (chat.project / "notes.txt").read_text() == "my notes\n" and "CarlEgid RESTORED" in kernel.output
