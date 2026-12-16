"""
To-do list 2, block 1 S4-S7 (engine/sandbox/core.py, shell_session_tools.py, permissions):

  S4  the persistent terminal and its background processes have no network by default (like tests and scripts):
      a command that needs it asks (network=true with a reason, or a network client in the command) and runs once
      in its own sandbox; install_package keeps its network;
  S5  host calls (isolate=False: approved git remotes, system packages, process control) keep only the secret
      variables their reason needs (git: the SSH agent and forge tokens; installs: registry tokens; else none);
  S6  file-size limit (RLIMIT_FSIZE) among the resource limits, adaptive from the free disk space, with its own
      exit reason;
  S7  without bubblewrap the impact category "no_sandbox" asks once per project ("Allow for this project") instead
      of a logged warning only; the dialog shows the install hint. The grant names the reason (bubblewrap missing,
      AppArmor...): a different later loss of isolation asks again.
"""

from __future__ import annotations

import asyncio
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.sandbox import core as sb

PYTHON = sys.executable
PROJECT_ROOT = Path(__file__).resolve().parents[4]


def tool_context(services, project=None, emit=None, user_id=None):
    from engine.tools.framework.base import ToolContext

    async def ignore(event):
        pass

    conversation = services.conversations.create_conversation(user_id=user_id)
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit or ignore,
                       project_root=project, user_id=user_id, restricted=False, computer_access=True)


def answer_dialogs(manager, decisions: list[str], seen: list):
    async def emit(event):
        seen.append(event)
        if event.type == "permission_request":
            manager.resolve(event.data["request_id"], decisions.pop(0) if decisions else "deny")
    return emit


# --------------------------------------------------------------------------- #
# S4: terminal and background processes without network by default
# --------------------------------------------------------------------------- #

def test_terminal_has_no_network_by_default_and_asks_for_it(services, tmp_path):
    from engine.security.permissions.impact import impact_for_call
    from engine.tools.code.shell_session import ShellSessionTool, session_plan

    services.settings.agent.sandbox = "task"
    project = tmp_path / "proj"
    project.mkdir()
    context = tool_context(services, project)
    base = session_plan(context, None, 60)
    assert base.purpose == sb.PURPOSE_SESSION and not base.network
    assert sb.PURPOSE_SESSION not in sb.NETWORK_ON_PURPOSES
    assert sb.PURPOSE_INSTALL in sb.NETWORK_ON_PURPOSES and sb.PURPOSE_APP in sb.NETWORK_ON_PURPOSES
    needed = session_plan(context, sb.CallSandbox(network=True, network_reason="package index"), 60)
    assert needed.network and needed.network_reason == "package index" and not base.covers(needed)
    # The model asks for the network like run_shell / run_python: the impact step reads the argument
    tool = ShellSessionTool()
    assert {"network", "network_reason"} <= set(tool.input_schema["properties"])
    impact = impact_for_call("shell_session", {"action": "run", "command": "python fetch.py", "network": True,
                                               "network_reason": "weather API"}, context)
    assert impact.network and impact.network_reason == "weather API"
    assert not impact_for_call("shell_session", {"action": "run", "command": "python fetch.py"}, context).network
    # A reason without network=true asks for it too (live 2026-11-20: qwen3.5:9b gave only network_reason); an
    # explicit network=false keeps it off
    asked = impact_for_call("run_python", {"code": "import urllib.request", "network_reason": "download the models"},
                            context)
    assert asked.network and asked.network_reason == "download the models"
    assert not impact_for_call("run_python", {"code": "print(1)", "network": False, "network_reason": "x"}, context).network
    assert not impact_for_call("run_python", {"code": "print(1)", "network_reason": "  "}, context).network


def test_approved_network_command_runs_once_outside_the_persistent_terminal(services, tmp_path, monkeypatch):
    from engine.tools.code import shell_session as module

    services.settings.agent.sandbox = "task"
    project = tmp_path / "proj"
    project.mkdir()
    context = tool_context(services, project)
    # The permission step approved the network for the commands that say so (the others stay contained)
    monkeypatch.setattr(module, "call_sandbox", lambda ctx, name, arguments:
                        sb.CallSandbox(network=True, network_reason="approved") if arguments.get("network") else sb.CallSandbox())
    tool = module.ShellSessionTool()

    async def scenario():
        first = await tool.run({"action": "run", "command": "export V=7; echo NET=${CARLEGID_NETWORK:-none}"}, context)
        once = await tool.run({"action": "run", "command": "export W=9; echo NET=${CARLEGID_NETWORK:-none}", "network": True,
                               "network_reason": "approved"}, context)
        third = await tool.run({"action": "run", "command": "echo V=$V W=${W:-unset}"}, context)
        session = services.shells.current(context.conversation_id)
        started = await tool.run({"action": "start", "name": "bg", "command": "echo BG=${CARLEGID_NETWORK:-none}"}, context)
        process = services.shells.background(context.conversation_id)["bg"].process
        await asyncio.wait_for(process.wait(), 30)
        await services.shells.close_conversation(context.conversation_id)
        return first, once, third, session, started

    first, once, third, session, started = asyncio.run(scenario())
    assert first.ok and once.ok and third.ok and started.ok
    assert session.plan is not None and not session.plan.network          # the persistent shell stays offline
    assert "ran once outside the persistent terminal" in once.output and "ran once" not in first.output
    assert "V=7 W=unset" in third.output                                    # its export did not carry over
    if sb.bwrap_works():
        assert "NET=off" in first.output and "NET=on" in once.output
        assert "BG=off" in (context.workspace / "logs" / "bg.log").read_text()


# --------------------------------------------------------------------------- #
# S5: host calls keep only the secrets their reason needs
# --------------------------------------------------------------------------- #

ENV = {"PATH": "/bin", "HOME": "/home/u", "SSH_AUTH_SOCK": "s", "GITHUB_TOKEN": "g", "NPM_TOKEN": "n",
       "AWS_SECRET_ACCESS_KEY": "a", "DBUS_SESSION_BUS_ADDRESS": "d", "GPG_AGENT_INFO": "p"}


def test_host_plans_keep_only_the_secrets_their_reason_needs():
    git = sb.SandboxPlan("host", sb.PURPOSE_SHELL, True, True, False, None, host_reasons=["git_remote"])
    assert git.environment(ENV) == {"PATH": "/bin", "HOME": "/home/u", "SSH_AUTH_SOCK": "s", "GITHUB_TOKEN": "g",
                                    "GPG_AGENT_INFO": "p"}
    install = sb.SandboxPlan("host", sb.PURPOSE_SHELL, True, True, False, None, host_reasons=["package_install"])
    assert install.environment(ENV) == {"PATH": "/bin", "HOME": "/home/u", "NPM_TOKEN": "n"}
    installer = sb.SandboxPlan("host", sb.PURPOSE_INSTALL, True, True, False, None)       # install_package on the host
    assert installer.environment(ENV) == {"PATH": "/bin", "HOME": "/home/u", "NPM_TOKEN": "n"}
    processes = sb.SandboxPlan("host", sb.PURPOSE_SHELL, True, True, False, None, host_reasons=["process_control"])
    assert processes.environment(ENV) == {"PATH": "/bin", "HOME": "/home/u"}
    both = sb.SandboxPlan("host", sb.PURPOSE_SHELL, True, True, False, None, host_reasons=["git_remote", "sudo"])
    assert "SSH_AUTH_SOCK" in both.environment(ENV) and "AWS_SECRET_ACCESS_KEY" not in both.environment(ENV)
    unknown = sb.SandboxPlan("host", sb.PURPOSE_SHELL, True, True, False, None)             # no reason recorded
    assert unknown.environment(ENV) == {"PATH": "/bin", "HOME": "/home/u"}
    task = sb.SandboxPlan("task", sb.PURPOSE_SHELL, False, False, True, None)
    assert task.environment(ENV) == {"PATH": "/bin", "HOME": "/home/u"}


def test_an_isolated_run_gets_its_own_tmp_unless_the_temporary_folder_is_writable_there(tmp_path):
    """Found by octave_run under TMPDIR=/tmp/cg1: the sandbox's /tmp is its own, the engine's TMPDIR did not exist."""
    temp = {"PATH": "/bin", "TMPDIR": "/tmp/cg1", "TEMP": "/tmp/cg1", "TMP": "/tmp/cg1"}
    isolated = sb.SandboxPlan("task", sb.PURPOSE_SHELL, False, False, True, None, writable=[str(tmp_path)])
    assert isolated.environment(temp) == {"PATH": "/bin", "TMPDIR": "/tmp", "TEMP": "/tmp", "TMP": "/tmp"}
    inside = {**temp, "TMPDIR": str(tmp_path / "tmp")}                        # a writable bind: kept
    assert isolated.environment(inside)["TMPDIR"] == str(tmp_path / "tmp")
    limits_only = sb.SandboxPlan("task", sb.PURPOSE_SHELL, False, False, False, None)    # the host's /tmp: unchanged
    assert limits_only.environment(temp) == temp


def test_call_sandbox_records_why_the_host_is_needed(services, tmp_path, monkeypatch):
    from engine.security.permissions.impact import shell_impact

    services.settings.agent.sandbox = "task"
    project = tmp_path / "proj"
    project.mkdir()
    context = tool_context(services, project)
    impact = shell_impact("git push origin main", project)
    impact.git_remote = impact.git_remote or ["push origin (github.com)"]
    monkeypatch.setattr(services.permissions, "take_approval", lambda *args: SimpleNamespace(impact=impact))
    opened = sb.call_sandbox(context, "run_shell", {"command": "git push origin main"})
    assert not opened.isolate and opened.host_reasons == ["git_remote"]
    plan = sb.plan_for(context, purpose=sb.PURPOSE_SHELL, isolate=False, host_reasons=opened.host_reasons)
    assert plan.profile == "host" and plan.host_reasons == ["git_remote"]
    assert plan.environment(ENV).get("SSH_AUTH_SOCK") == "s" and "AWS_SECRET_ACCESS_KEY" not in plan.environment(ENV)


# --------------------------------------------------------------------------- #
# S6: file-size limit
# --------------------------------------------------------------------------- #

def test_file_size_limit_is_adaptive_configurable_and_applied(tmp_path, monkeypatch):
    automatic = sb.ResourceLimits.from_settings(SimpleNamespace(), 60)
    assert automatic.file_size_mb >= 256 and "file_size_mb" in automatic.describe()
    assert sb.ResourceLimits.from_settings(SimpleNamespace(sandbox_file_size_mb=7), 60).file_size_mb == 7
    monkeypatch.setitem(sb._probe_cache, "systemd", False)
    wrapper, mechanisms = sb.limits_prefix(sb.ResourceLimits(cpu_s=5, memory_mb=128, open_files=64, processes=50, file_size_mb=1))
    assert "prlimit" in mechanisms and "--fsize=1048576" in wrapper
    real_which = shutil.which
    monkeypatch.setattr(sb.shutil, "which", lambda name: None if name == "prlimit" else real_which(name))
    wrapper, mechanisms = sb.limits_prefix(sb.ResourceLimits(file_size_mb=1))
    assert mechanisms == ["ulimit"] and "-f 1024" in " ".join(wrapper)
    monkeypatch.setattr(sb.shutil, "which", real_which)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="rlimits")
def test_run_past_the_file_size_limit_is_reported(tmp_path, monkeypatch):
    monkeypatch.setitem(sb._probe_cache, "systemd", False)
    limits = sb.ResourceLimits(cpu_s=0, memory_mb=0, open_files=0, processes=0, file_size_mb=1)
    wrapper, mechanisms = sb.limits_prefix(limits)
    plan = sb.SandboxPlan("task", "script", False, False, False, limits, mechanisms, wrapper)
    code = "open('big.bin', 'wb').write(b'0' * 3_000_000); print('WRITTEN')"
    result = asyncio.run(sb.run_sandboxed(plan, [PYTHON, "-c", code], tmp_path, 60))
    assert result.exit_reason == sb.EXIT_FILE_SIZE, (result.code, result.output)
    # the print never ran: no output line is exactly WRITTEN (Python 3.13's traceback quotes the source line, which
    # contains the word, so a plain substring test would fail there)
    assert "WRITTEN" not in [line.strip() for line in result.output.splitlines()]
    assert "1 MB" in sb.exit_text(result.exit_reason, plan)
    assert (tmp_path / "big.bin").stat().st_size <= 1024 * 1024
    # Bash writers are killed by the signal: the reason is the same
    shell = asyncio.run(sb.run_sandboxed(plan, "head -c 3000000 /dev/zero > big2.bin && echo WRITTEN", tmp_path, 60))
    assert shell.exit_reason == sb.EXIT_FILE_SIZE and "WRITTEN" not in [line.strip() for line in shell.output.splitlines()]


# --------------------------------------------------------------------------- #
# S7: without bubblewrap, a confirmation once per project
# --------------------------------------------------------------------------- #

def test_missing_bubblewrap_asks_once_per_project(services, tmp_path, monkeypatch):
    from engine.security.permissions.impact import CATEGORY_NO_SANDBOX, DEFAULT_POLICIES
    from engine.tools.code.execution import RunShellTool

    assert DEFAULT_POLICIES[CATEGORY_NO_SANDBOX] == "ask"
    monkeypatch.setattr(sb.detection, "bwrap_path", lambda: None)
    monkeypatch.setattr(sb.detection, "bwrap_works", lambda: False)
    monkeypatch.setattr(sb.detection, "container_ready", lambda agent=None: False)   # no image pulled either
    services.settings.agent.sandbox = "task"
    project = tmp_path / "proj"
    project.mkdir()
    manager = services.permissions
    manager.set_policy("run_shell", "auto")                 # even an auto tool confirms the missing isolation once
    seen: list = []
    decisions: list[str] = []
    emit = answer_dialogs(manager, decisions, seen)
    context = tool_context(services, project, emit=emit)
    tool = RunShellTool()

    async def ask(ctx, arguments):
        check = services.path_rules.check(tool, arguments, ctx)
        assert check.refusal is None, check.refusal
        return await manager.request(ctx.conversation_id, tool.name, arguments, tool.permission_summary(arguments),
                                     ctx.emit, rule_action=check.rule_action)

    def dialogs():
        return [e for e in seen if e.type == "permission_request"]

    async def scenario():
        manager.begin_turn(context.conversation_id)
        decisions.append("allow_project")
        assert await ask(context, {"command": "ls"})
        impact = dialogs()[-1].data["impact"]
        assert CATEGORY_NO_SANDBOX in impact["ask"] and impact["no_sandbox"] is True
        assert impact["sandbox_hint"] and "allow_project" in impact["grants"]
        count = len(dialogs())
        assert await ask(context, {"command": "echo contained > out.txt"})          # covered by the project grant
        other = tool_context(services, project, emit=emit)                           # another chat of the project
        manager.begin_turn(other.conversation_id)
        assert await ask(other, {"command": "pwd"})
        assert len(dialogs()) == count
        # A command that also needs the network asks for that (the no_sandbox grant does not widen)
        decisions.append("deny")
        assert not await ask(context, {"command": "curl https://example.com/"})
        return len(dialogs())

    total = asyncio.run(scenario())
    assert total == 2
    grants = manager.grants.active(None)
    assert any(g.kind == "project" and g.categories.get(CATEGORY_NO_SANDBOX) == ["unisolated:missing"] for g in grants)


def test_a_no_sandbox_grant_covers_only_the_same_reason():
    """An old 'allow for this project' must not cover a later, different loss of isolation (analysis 2026-12-16)."""
    from engine.security.permissions.grants import _covers

    assert _covers("no_sandbox", ["unisolated:missing"], "unisolated:missing")
    assert not _covers("no_sandbox", ["unisolated:missing"], "unisolated:apparmor")   # bubblewrap broke later
    assert not _covers("no_sandbox", ["*"], "unisolated:missing")                      # grants made before 0727
    assert _covers("network", ["*"], "example.com")                                    # other categories unchanged


def test_no_sandbox_category_only_when_isolation_is_missing(services, tmp_path, monkeypatch):
    from engine.security.permissions.impact import CATEGORY_NO_SANDBOX
    from engine.tools.code.execution import RunShellTool

    project = tmp_path / "proj"
    project.mkdir()
    tool = RunShellTool()

    def categories(sandbox: str, works: bool) -> set[str]:
        monkeypatch.setattr(sb.detection, "bwrap_path", lambda: "/usr/bin/bwrap" if works else None)
        monkeypatch.setattr(sb.detection, "bwrap_works", lambda: works)
        # nor a container to fall back on: this machine may have pulled the session image (PC-3.1)
        monkeypatch.setattr(sb.detection, "container_ready", lambda agent=None: False)
        services.settings.agent.sandbox = sandbox
        context = tool_context(services, project)
        services.permissions._impact_notes.clear()
        check = services.path_rules.check(tool, {"command": "ls"}, context)
        assert check.refusal is None
        note = next(iter(services.permissions._impact_notes.values()))
        return set(note.categories)

    assert CATEGORY_NO_SANDBOX in categories("task", False)
    assert CATEGORY_NO_SANDBOX not in categories("task", True)
    assert CATEGORY_NO_SANDBOX not in categories("off", False)           # no sandbox by the user's own choice
    assert CATEGORY_NO_SANDBOX in categories("workspace", False)


def test_settings_and_dialog_know_the_new_limit_and_category():
    settings = (PROJECT_ROOT / "config" / "settings.yaml").read_text(encoding="utf-8")
    assert "sandbox_file_size_mb" in settings and "no_sandbox" in settings
    dialog = (PROJECT_ROOT / "interface" / "js" / "components" / "permission_dialog.js").read_text(encoding="utf-8")
    assert "no_sandbox" in dialog and "sandbox_hint" in dialog
