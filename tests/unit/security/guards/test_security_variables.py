"""
Decision D9: the destructive guard asks the explicit confirmation when the target of rm, of an output redirection
(> / >>) or of xargs rm depends on a variable that cannot be known; resolved variables are judged by the real path
(engine/security/guards/destructive_rules.py, destructive_eval.py, destructive_guard.py).
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

import pytest

from engine.security.guards.destructive_guard import GuardEnv, assess_python, assess_shell, guard_tool_call


@pytest.fixture()
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    project = home / "proj"
    workspace = tmp_path / "data" / "workspace" / "chat"
    for folder in (project, workspace / "scratch"):
        folder.mkdir(parents=True)
    (home / ".bashrc").write_text("export PATH=$PATH:/opt/bin\n")
    (project / "out.log").write_text("log")
    (project / "notes.txt").write_text("notes")
    (workspace / "scratch" / "x.txt").write_text("x")
    monkeypatch.setenv("HOME", str(home))
    (tmp_path / "systemp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "systemp"))   # tmp_path itself lives in the temp folder
    for name in ("X", "OUT", "TARGET", "f"):
        monkeypatch.delenv(name, raising=False)
    return GuardEnv(cwd=project.resolve(), workspace=workspace.resolve(), project_root=project.resolve(),
                    variables={"CARLEGID_SCRATCH": str(workspace.resolve() / "scratch")})


def kinds(command: str, env: GuardEnv) -> list[str]:
    return [finding.kind for finding in assess_shell(command, env).blocking]


@pytest.mark.parametrize("command", [
    "rm $X",                                  # plain delete of an unknown target (was: no confirmation)
    'rm -f "$TARGET"',
    "rm $(cat list.txt)",
    "find . -name '*.tmp' | xargs rm",        # xargs rm (was: no confirmation without -r)
    "ls | xargs -I{} rm {}",
    "for f in *.log; do rm $f; done",         # a loop variable cannot be known
    "X=/tmp/safe; X=/; rm $X",               # assigned twice: unknown
])
def test_unknown_delete_targets_ask(command, env):
    assert kinds(command, env) == ["delete"]


@pytest.mark.parametrize("command,kind", [
    ("echo x > $OUT", "write"),               # unresolved redirection target
    ("echo x >> $OUT", "write"),
    ("echo x > $HOME/.bashrc", "truncate"),   # resolved: an existing non-empty file outside the project
    ("echo x >> $HOME/.bashrc", "write"),     # resolved: appended outside the project
    ("echo x >> ${HOME}/.profile", "write"),  # resolved, missing file outside the project: still a write there
    ("X=$HOME/.bashrc; echo x >> $X", "write"),
])
def test_redirections_through_variables_ask(command, kind, env):
    assert kinds(command, env) == [kind]


@pytest.mark.parametrize("command", [
    "rm $CARLEGID_SCRATCH/x.txt",             # resolved inside the working folder
    "echo x > $CARLEGID_SCRATCH/new.txt",
    "echo x >> $PWD/notes.txt",               # PWD = the command's folder (the project)
    "echo x > $HOME/proj/new.txt",            # new file in the project
    "echo x > ${HOME}/proj/new2.txt 2>/dev/null; cat $X",
    "cd $X && ls",                            # unresolved cd: unchanged (no candidate)
    "echo x >> build.log",                    # literal append: no rule (unchanged)
    "rm missing.txt",                         # literal, nothing to lose (unchanged)
])
def test_resolved_or_safe_targets_do_not_ask(command, env):
    assert kinds(command, env) == []


@pytest.mark.parametrize("command", ["f=out.log; rm $f", "rm $HOME/proj/notes.txt"])
def test_resolved_project_deletes(command, env):
    """Resolved into the project: free under the earlier rules, the explicit confirmation with the deletion guard."""
    import dataclasses
    assert kinds(command, dataclasses.replace(env, deletion_guard=False)) == []
    assert kinds(command, env) == ["delete"]


def test_literal_targets_keep_the_previous_rules(env):
    assert kinds(f"echo x > {Path.home()}/.bashrc", env) == ["truncate"]
    # Resolved into the project: judged exactly like the literal path (an existing untracked file is confirmed)
    assert kinds("echo x > $HOME/proj/out.log", env) == kinds(f"echo x > {Path.home()}/proj/out.log", env) == ["truncate"]
    assert kinds("rm -rf $X", env) == ["delete"]                       # recursive unknown: asked before too


def test_python_values_keep_the_previous_rules(env):
    code = ("import os, subprocess\n"
            "d = 'out'\n"
            "os.remove(f'{d}/x.txt')\n"
            "subprocess.run(f'rm {d}', shell=True)\n"
            "subprocess.run(['rm', d])\n")
    assert assess_python(code, env).blocking == []


class _Permissions:
    def __init__(self):
        self.confirmations = []

    def take_deferred(self, *args):
        return False

    async def confirm_destructive(self, conversation_id, tool_name, arguments, summary, preview, emit):
        self.confirmations.append(preview)
        return "denied"


def test_guard_tool_call_asks_the_explicit_confirmation(env, tmp_path):
    from types import SimpleNamespace

    from engine.tools.code.execution import RunShellTool

    permissions = _Permissions()
    context = SimpleNamespace(conversation_id="c1", services=SimpleNamespace(permissions=permissions),
                              workspace=env.workspace, project_root=env.project_root, code_root=env.project_root,
                              emit=None)

    def call(command):
        return asyncio.run(guard_tool_call(RunShellTool(), {"command": command}, context, command=command,
                                           cwd=env.project_root))

    refused = call("echo x > $HOME/.bashrc")
    assert refused is not None and "DENIED" in refused.output and len(permissions.confirmations) == 1
    assert permissions.confirmations[0]["items"][0]["kind"] == "truncate"
    refused = call("cat names | xargs rm")
    assert refused is not None and len(permissions.confirmations) == 2
    # Resolved inside the working folder: no confirmation at all
    assert call("rm $CARLEGID_SCRATCH/x.txt") is None and len(permissions.confirmations) == 2
