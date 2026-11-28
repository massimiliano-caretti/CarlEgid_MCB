"""
Write scope of coding turns (engine/security/permissions/write_scope.py, owner decision 1 of the coding review
2026-10-12): in a coding turn with an open project a write / edit, or a command / script that would create a file
outside the project and the chat's working folder, is refused without a dialog (agent.write_scope: project) and the
refusal names the project root and outputs/; `ask` keeps today's permission dialog; CarlEgid's own repository and data
folder are refused in both modes; turns without an open project and conversation turns are unchanged; the temp
folders stay writable (the sandbox gives the code a private /tmp).
"""

from __future__ import annotations

import asyncio
import shlex
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.unit.security.permissions.test_path_rules import context_for


def make_loop(services, context, tool_names, coding=True):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.runs.transcripts import EphemeralTranscript

    tools = [services.tools.get(name) for name in tool_names]
    model = SimpleNamespace(name="m", has_tools=True, has_thinking=False, has_vision=False)

    async def prompt():
        return "system"

    return AgentLoop(services, AgentConfig(model=model, tools=tools, coding=coding), EphemeralTranscript("task", 4096),
                     context, prompt)


def call(name, **arguments) -> dict:
    return {"id": "1", "name": name, "arguments": arguments}


def run(loop, tool_call):
    return asyncio.run(loop._run_tool_safely(tool_call))


def approving(services, monkeypatch, answer=True):
    """Today's dialog, answered without a person: records the tool and path of every request."""
    asked = []

    async def fake_request(conversation_id, tool_name, arguments, summary, emit, **kwargs):
        asked.append((tool_name, str(arguments.get("path") or arguments.get("command") or "")))
        return answer

    monkeypatch.setattr(services.permissions, "request", fake_request)
    return asked


@pytest.fixture()
def project(tmp_path):
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "lib.py").write_text("x = 1\n", encoding="utf-8")
    return root


@pytest.fixture()
def elsewhere(tmp_path, monkeypatch):
    """
    A folder elsewhere on the disk. pytest's tmp_path lives under /tmp, which the zone treats as the sandbox's private
    temp folder (writable), so the temp roots are hidden for these tests.
    """
    monkeypatch.setattr("engine.security.permissions.impact.model.TEMP_ROOTS", ())
    folder = tmp_path / "elsewhere"
    folder.mkdir()
    return folder


def test_writes_outside_the_project_are_refused_without_a_dialog(services, project, elsewhere, monkeypatch):
    asked = approving(services, monkeypatch)
    context = context_for(services, project_root=project)
    loop = make_loop(services, context, ["write_file", "edit_file", "run_shell", "run_python", "read_file"])
    outside = elsewhere / "lib.py"
    result, denied = run(loop, call("write_file", path=str(outside), content="x"))
    assert not result.ok and denied and result.output.startswith("ERROR: write refused")
    assert str(project) in result.output and str(context.workspace / "outputs") in result.output
    assert not outside.exists()
    other = elsewhere / "other.py"
    other.write_text("a = 1\n", encoding="utf-8")
    result, _ = run(loop, call("edit_file", path=str(other), old_text="a = 1", new_text="a = 2"))
    assert "write refused" in result.output and other.read_text(encoding="utf-8") == "a = 1\n"
    # A command or a script creating a file outside: judged on its impact
    note = elsewhere / "note.txt"
    result, _ = run(loop, call("run_shell", command=f"echo hi > {shlex.quote(str(note))}"))
    assert "write refused" in result.output and not note.exists()
    result, _ = run(loop, call("run_python", code=f"open({str(elsewhere / 'p.txt')!r}, 'w').write('x')"))
    assert "write refused" in result.output and not (elsewhere / "p.txt").exists()
    assert asked == [] and not any(e.type == "permission_request" for e in context.events)
    # Reading outside is not a write: the dialog of today
    result, _ = run(loop, call("read_file", path=str(other)))
    assert result.ok and "a = 1" in result.output and asked == [("read_file", str(other))]


def test_inside_the_project_and_the_workspace_nothing_changes(services, project, elsewhere, monkeypatch):
    asked = approving(services, monkeypatch)
    context = context_for(services, project_root=project)
    loop = make_loop(services, context, ["write_file", "run_shell"])
    result, _ = run(loop, call("write_file", path="pkg/new.py", content="y = 2\n"))
    assert result.ok and (project / "pkg" / "new.py").read_text(encoding="utf-8") == "y = 2\n"
    report = context.workspace / "outputs" / "report.md"
    result, _ = run(loop, call("write_file", path=str(report), content="# r\n"))
    assert result.ok and report.exists()
    result, _ = run(loop, call("run_shell", command="echo hi > pkg/log.txt"))
    assert "write refused" not in result.output
    assert [name for name, _ in asked] == ["write_file", "write_file", "run_shell"]


def test_ask_mode_keeps_the_dialog_but_carlegids_own_folders_stay_refused(services, project, elsewhere, monkeypatch):
    from engine.security.permissions import write_scope

    services.settings.agent.write_scope = "ask"
    asked = approving(services, monkeypatch, answer=False)
    context = context_for(services, project_root=project)
    loop = make_loop(services, context, ["write_file"])
    outside = elsewhere / "lib.py"
    result, denied = run(loop, call("write_file", path=str(outside), content="x"))
    assert "write refused" not in result.output and "DENIED" in result.output and denied
    assert asked == [("write_file", str(outside))]                 # today's dialog decided
    # CarlEgid's own repository (a benchmark fixture inside it) and its data folder: refused in ask mode too
    repo = elsewhere / "carlegid"
    fixture = repo / "bench" / "suite_v2" / "02_report_dates" / "repo" / "parsing.py"
    fixture.parent.mkdir(parents=True)
    monkeypatch.setattr(write_scope, "REPO_ROOT", repo)
    result, denied = run(loop, call("write_file", path=str(fixture), content="x"))
    assert not result.ok and denied and "CarlEgid's own folders" in result.output and not fixture.exists()
    assert str(project) in result.output
    data_file = Path(services.settings.paths.data_dir) / "bench" / "runs" / "x.py"
    result, _ = run(loop, call("write_file", path=str(data_file), content="x"))
    assert "CarlEgid's own folders" in result.output and not data_file.exists()
    assert asked == [("write_file", str(outside))]
    # Unknown values of the setting mean "project"; only "ask" asks
    assert write_scope.write_scope(SimpleNamespace(write_scope="ASK")) == "ask"
    assert write_scope.write_scope(SimpleNamespace(write_scope="whatever")) == "project"
    assert write_scope.write_scope(SimpleNamespace()) == "project"


def test_no_effect_without_a_project_or_outside_coding_turns(services, project, elsewhere, monkeypatch):
    asked = approving(services, monkeypatch)
    outside = elsewhere / "a.txt"
    loop = make_loop(services, context_for(services), ["write_file"], coding=True)      # no open project
    result, _ = run(loop, call("write_file", path=str(outside), content="x"))
    assert result.ok and outside.exists()
    other = elsewhere / "b.txt"
    loop = make_loop(services, context_for(services, project_root=project), ["write_file"], coding=False)
    result, _ = run(loop, call("write_file", path=str(other), content="x"))              # conversation turn
    assert result.ok and other.exists()
    assert asked == [("write_file", str(outside)), ("write_file", str(other))]


def test_the_temp_folders_stay_writable(services, project):
    from engine.security.permissions.write_scope import refusal_for

    context = context_for(services, project_root=project)
    write_file = services.tools.get("write_file")
    assert refusal_for(write_file, {"path": "/tmp/carlegid-test-probe.txt"}, context) is None


def test_the_judgement_itself(services, project, elsewhere):
    from engine.security.permissions.write_scope import applies, refusal_for, written_paths

    context = context_for(services, project_root=project)
    write_file = services.tools.get("write_file")
    assert applies(True, context) and not applies(False, context) and not applies(True, context_for(services))
    assert written_paths(services.tools.get("read_file"), {"path": "/etc/hosts"}, context, None) == []
    assert refusal_for(write_file, {"path": "pkg/lib.py"}, context) is None
    assert refusal_for(write_file, {"path": str(context.workspace / "scratch" / "t.py")}, context) is None
    refusal = refusal_for(write_file, {"path": str(elsewhere / "x.py")}, context)
    assert refusal and refusal.startswith("write refused") and str(project) in refusal and "outputs" in refusal


def test_two_turns_through_the_chat_runner_refuse_the_outside_write_and_keep_the_prefix(services, tmp_path, elsewhere,
                                                                                         monkeypatch):
    """
    The real ChatRunner, two coding turns of a project chat: the write outside the project is refused without a dialog
    (the refusal, naming the project root, is the tool result the model reads), the write inside the project goes on,
    and the second turn's requests extend the first's (the refusal is an ordinary tool result, no prompt change).
    """
    from tests.unit.agents.loop.test_tools_turns import assert_clean, make_project, tool_call, two_turns
    from tests.unit.llm.context.test_turn_prefix_extension import extends

    asked = approving(services, monkeypatch)
    project = make_project(tmp_path)
    outside = elsewhere / "copy.py"
    steps_1 = [tool_call("write_file", path=str(outside), content="x = 1\n"),
               {"message": {"content": "Refused, as expected."}, "done": True}]
    steps_2 = [tool_call("write_file", path="pkg/extra.py", content="y = 2\n"),
               {"message": {"content": "Written."}, "done": True}]
    # the headroom of a long chat folder path (its home's media folder in a test's own data folder): no compaction
    first, second, turn_1, turn_2, _ = two_turns(services, project, steps_1, steps_2, context_length=9216)
    assert_clean(first)
    assert_clean(second)
    assert not outside.exists() and (project / "pkg" / "extra.py").read_text(encoding="utf-8") == "y = 2\n"
    results = [str(m["content"]) for m in turn_1[-1]["messages"] if m["role"] == "tool"]
    assert any("write refused" in r and str(project) in r and "outputs" in r for r in results)
    assert ("write_file", str(outside)) not in asked                # no dialog for the refused write
    assert extends(turn_1[-1]["messages"], turn_2[0]["messages"])


# --------------------------------------------------------------------------- #
# CarlEgid's own folders cannot become the project (2026-11-08: a chat refused three times on CarlEgid_MCB/ opened it
# as the project, then `cp ... .` wrote there)
# --------------------------------------------------------------------------- #

def test_the_model_cannot_move_the_project_into_carlegids_own_repository(services, project, elsewhere, monkeypatch):
    from engine.security.permissions import write_scope

    asked = approving(services, monkeypatch)
    repo = elsewhere / "carlegid"
    repo.mkdir()
    monkeypatch.setattr(write_scope, "REPO_ROOT", repo)
    context = context_for(services, project_root=project)
    loop = make_loop(services, context, ["open_project", "run_shell"])
    result, _ = run(loop, call("open_project", path=str(repo)))
    assert not result.ok and "open_project refused" in result.output and str(project) in result.output
    assert context.project_root == project                       # the user's project stays open
    assert services.conversations.get_conversation(context.conversation_id).get("code_folder") in (None, "")
    source = context.workspace / "outputs" / "report.md"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("r", encoding="utf-8")
    result, _ = run(loop, call("run_shell", command=f"cp {shlex.quote(str(source))} {shlex.quote(str(repo))}/"))
    assert "CarlEgid's own folders" in result.output and not (repo / "report.md").exists()
    assert not [a for a in asked if a[0] == "open_project"]       # refused before any dialog


def test_opening_carlegids_folders_the_rules(services, project, elsewhere, monkeypatch):
    from engine.security.permissions import write_scope
    from engine.security.permissions.write_scope import open_project_refusal

    repo = elsewhere / "carlegid"
    repo.mkdir()
    monkeypatch.setattr(write_scope, "REPO_ROOT", repo)
    data_dir = Path(services.settings.paths.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    no_project = context_for(services)
    assert open_project_refusal(repo, no_project) is None              # no project open: the dialog decides
    assert open_project_refusal(data_dir, no_project)                  # the data folder: never a project
    with_project = context_for(services, project_root=project)
    assert open_project_refusal(project, with_project) is None         # the same project again
    assert open_project_refusal(elsewhere, with_project) is None       # another user folder: the dialog decides
    assert open_project_refusal(repo, with_project)
    assert open_project_refusal(repo, context_for(services, project_root=repo)) is None   # already the project


def test_the_data_folder_stays_refused_when_carlegids_repository_is_the_project(services, monkeypatch):
    from engine.security.permissions import write_scope
    from engine.security.permissions.write_scope import refusal_for

    data_dir = Path(services.settings.paths.data_dir)
    repo = data_dir.parent
    monkeypatch.setattr(write_scope, "REPO_ROOT", repo)
    monkeypatch.setattr("engine.security.permissions.impact.model.TEMP_ROOTS", ())
    context = context_for(services, project_root=repo)
    write_file = services.tools.get("write_file")
    assert refusal_for(write_file, {"path": str(repo / "engine_note.md")}, context) is None
    refusal = refusal_for(write_file, {"path": str(data_dir / "Synthetic_Person" / "mind.sqlite3")}, context)
    assert refusal and "CarlEgid's own folders" in refusal
    assert refusal_for(write_file, {"path": str(context.workspace / "outputs" / "a.md")}, context) is None
    # A project INSIDE the data folder (the chat's own worktree) stays writable
    tree = data_dir / "chat_worktrees" / "c" / "1" / "tree"
    tree.mkdir(parents=True)
    in_tree = context_for(services, project_root=tree)
    assert refusal_for(write_file, {"path": str(tree / "feature.py")}, in_tree) is None
    assert refusal_for(write_file, {"path": str(data_dir / "chat_history.sqlite3")}, in_tree)
