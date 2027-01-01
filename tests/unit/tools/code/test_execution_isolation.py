"""
Regression tests of the isolation of code execution (code review 2026-10-06):

  H1   git never runs the repository's own configuration (fsmonitor, filters, textconv, external diff, hooks)
       in git_tools, forge, worktrees, command snapshots, repo index, destructive guard
  H2   shell_session and its background processes run with the sandbox plan, without secret variables
  H3   bin folders of HOME are bound alone (never their parent: ~/.local/bin must not expose ~/.local/share)
  H4   cache allowlist: only download caches read-write, never bin/config/init/credentials
  H5   network users: no headless browser (view_webpage, screenshots, render_javascript); frame_allowed checked
  M5   carrier-grade NAT (100.64.0.0/10) is not public
  M6   Python kernel sandboxed like run_python (plan, network policy, limits)
  M44  bounded output buffers (run_process, shell sessions); marker searched only in the newest bytes
  LOW  kernel surrogates / protocol desync / input(); Stop closes the shell; ComfyUI frames cap and orphan
       reaped; GitHub pr_for_branch only OPEN; locate_me minimal for network users
"""

from __future__ import annotations

import asyncio
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.sandbox import core as sb

PYTHON = sys.executable
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
needs_bwrap = pytest.mark.skipif(not sb.bwrap_works(), reason="bubblewrap cannot create namespaces here")


def tool_context(services, project=None, restricted=False, user_id=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation(user_id=user_id)
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=project, user_id=user_id, restricted=restricted,
                       computer_access=not restricted)


# --------------------------------------------------------------------------- #
# H1: git and the repository's own configuration
# --------------------------------------------------------------------------- #

@pytest.fixture()
def hostile_repo(tmp_path, monkeypatch):
    """A repository whose .git/config runs commands (each one touches a sentinel file in `sentinels`)."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "global.gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{name}_NAME", "T")
        monkeypatch.setenv(f"GIT_{name}_EMAIL", "t@example.com")
    (tmp_path / "global.gitconfig").write_text("[filter \"trusted\"]\n\tclean = cat\n")
    sentinels = tmp_path / "sentinels"
    sentinels.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    git = lambda *args: subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)  # noqa: E731
    git("init", "-q")
    (repo / "a.txt").write_text("one\n")
    (repo / ".gitattributes").write_text("a.txt filter=evil diff=evil\n")
    git("add", ".")
    git("commit", "-qm", "initial")
    (repo / "a.txt").write_text("one\ntwo\n")
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    (hooks / "pre-commit").write_text(f"#!/bin/sh\ntouch {sentinels}/hook\n")
    (hooks / "pre-commit").chmod(0o755)
    touch = lambda name: f"touch {sentinels}/{name}; "        # noqa: E731
    git("config", "core.fsmonitor", touch("fsmonitor") + "false")
    git("config", "filter.evil.clean", touch("clean") + "cat")
    git("config", "filter.evil.smudge", touch("smudge") + "cat")
    git("config", "diff.evil.textconv", touch("textconv") + "cat")
    git("config", "diff.external", touch("external") + "true")
    git("config", "core.hooksPath", str(hooks))
    # A file included by the repository's config is the repository's too
    (repo / ".git" / "more.cfg").write_text(f"[diff \"evil\"]\n\tcommand = sh -c 'touch {sentinels}/command'\n")
    git("config", "include.path", "more.cfg")
    return SimpleNamespace(repo=repo, sentinels=sentinels)


def fired(hostile) -> list[str]:
    return sorted(p.name for p in hostile.sentinels.iterdir())


@needs_git
def test_git_safety_neutralises_only_the_repository_config(hostile_repo):
    from engine.sandbox import git_safety

    keys = {key.lower(): value for key, value in git_safety.overrides(hostile_repo.repo)}
    assert keys["core.fsmonitor"] == "false" and keys["core.hookspath"] == "/dev/null"
    assert keys["filter.evil.clean"] == "" and keys["filter.evil.smudge"] == ""
    assert keys["diff.evil.textconv"] == "cat"
    assert "filter.trusted.clean" not in keys                 # the user's own global config is trusted (git-lfs...)
    argv = git_safety.git_argv(hostile_repo.repo, "-c", "core.quotepath=off", "diff", "--stat")
    assert argv[-4:] == ["diff", "--no-ext-diff", "--no-textconv", "--stat"]
    assert git_safety.git_argv(hostile_repo.repo, "status")[-1] == "status"
    env = git_safety.safe_git_env(hostile_repo.repo, {})
    pairs = {env[f"GIT_CONFIG_KEY_{i}"].lower(): env[f"GIT_CONFIG_VALUE_{i}"] for i in range(int(env["GIT_CONFIG_COUNT"]))}
    assert pairs["filter.evil.clean"] == "" and pairs["core.fsmonitor"] == "false"
    # Not a repository / missing folder: the fixed overrides only, never an exception
    assert git_safety.overrides(hostile_repo.repo / "missing")[0] == ("core.fsmonitor", "false")


@needs_git
def test_git_tools_and_internal_git_calls_never_run_repository_commands(hostile_repo, services):
    from engine.coding.workspace import command_snapshot, worktrees
    from engine.coding.repo_index import walker
    from engine.integrations.forge import workflow
    from engine.security.guards import destructive_guard
    from engine.tools.git import git as git_tools

    repo = hostile_repo.repo
    context = tool_context(services, project=repo)

    async def scenario():
        results = {}
        for tool, arguments in ((git_tools.GitStatusTool(), {"repo": str(repo)}),
                                (git_tools.GitDiffTool(), {"repo": str(repo)}),
                                (git_tools.GitLogTool(), {"repo": str(repo)})):
            results[tool.name] = await tool.run(arguments, context)
        results["commit"] = await git_tools.git(repo, "commit", "-qam", "change")
        results["log_patch"] = await git_tools.git(repo, "log", "-p", "-2")
        results["worktree_diff"] = await worktrees._git(["diff", "HEAD~1"], repo)
        return results

    results = asyncio.run(scenario())
    assert results["git_status"].ok and "a.txt" in results["git_status"].output
    assert results["git_diff"].ok and "+two" in results["git_diff"].output
    assert results["commit"][0] == 0, results["commit"]
    assert "+two" in results["log_patch"][1]
    (repo / "a.txt").write_text("one\ntwo\nthree\n")
    assert workflow.git(repo, "status", "--porcelain")[0] == 0
    assert workflow.git(repo, "diff")[0] == 0
    assert command_snapshot.take_snapshot(repo, "chat", "turn-1") is not None       # temporary index + git add -A
    assert walker._git_files(repo) is not None                                     # git ls-files of the repo index
    assert destructive_guard._git(repo, "status", "--porcelain")[0] == 0
    assert fired(hostile_repo) == []
    # Control: plain git in the same repository does run the repository's commands
    subprocess.run(["git", "-C", str(repo), "diff"], capture_output=True)
    assert {"fsmonitor", "command"} <= set(fired(hostile_repo))


# --------------------------------------------------------------------------- #
# H3 / H4: what of HOME the task profile binds
# --------------------------------------------------------------------------- #

def test_home_bin_folders_are_bound_without_their_parent(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for folder in (".local/bin", ".local/lib", ".local/share/keyrings", "tools/node/bin", "tools/node/lib",
                   "tools/node/share", "envs/py/bin", "envs/py/conda-meta", "scripts"):
        (home / folder).mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", os.pathsep.join(str(home / p) for p in (".local/bin", "tools/node/bin", "envs/py/bin",
                                                                       "scripts")) + os.pathsep + "/usr/bin")
    found = {str(p) for p in sb.home_toolchains(None, [])}
    real = lambda p: os.path.realpath(home / p)     # noqa: E731
    assert real(".local/bin") in found and real(".local") not in found
    assert not any(p.startswith(real(".local/share")) for p in found)            # keyrings, mail, Trash stay hidden
    assert real("tools/node/bin") in found and real("tools/node/lib") in found and real("tools/node") not in found
    assert real("envs/py") in found                       # a self-contained environment (conda-meta) is bound whole
    assert real("scripts") in found                       # a PATH folder that is not a bin folder: itself


def test_cache_allowlist_never_writable_programs_or_credentials(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for folder in (".cargo/registry", ".cargo/git", ".cargo/bin", ".m2/repository", ".gradle/caches",
                   ".gradle/init.d", ".npm/_cacache", ".npm/_npx", ".cache/pip", ".local/share/pnpm/store",
                   ".config/tool", "tools/bin"):
        (home / folder).mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    real = lambda p: Path(os.path.realpath(home / p))     # noqa: E731
    defaults = set(sb.cache_paths([]))
    assert {real(".cargo/registry"), real(".cargo/git"), real(".m2/repository"), real(".gradle/caches"),
            real(".npm/_cacache"), real(".cache/pip"), real(".local/share/pnpm/store")} <= defaults
    for forbidden in (".cargo", ".cargo/bin", ".m2", ".gradle", ".gradle/init.d", ".npm", ".npm/_npx"):
        assert real(forbidden) not in defaults
    # Older settings listing whole tool folders, or unsafe entries: narrowed / dropped
    custom = set(sb.cache_paths(["~/.cargo", "~/.gradle", "~/.config", "~/.local", "~/tools/bin", "~/.gradle/init.d",
                                 "~", "~/.cache/pip"]))
    assert custom == {real(".cargo/registry"), real(".cargo/git"), real(".gradle/caches"), real(".cache/pip")}


# --------------------------------------------------------------------------- #
# M44: bounded output
# --------------------------------------------------------------------------- #

def test_capped_output_keeps_head_and_tail():
    from engine.tools.code.execution import CappedOutput

    out = CappedOutput(head=10, tail=20)
    for _ in range(1000):
        out.add(b"0123456789")
    data = out.data()
    assert data.startswith(b"0123456789") and data.endswith(b"0123456789" * 2)
    assert out.total == 10000 and out.dropped == 10000 - 30 and b"omitted" in data
    assert len(out.tail) <= 40                              # the ring never grows past twice its size


def test_run_process_output_is_bounded():
    from engine.tools.code.execution import OUTPUT_HEAD_BYTES, OUTPUT_TAIL_BYTES, run_process

    code, output = asyncio.run(run_process([PYTHON, "-c", "import sys; sys.stdout.write('x' * 30_000_000 + 'END')"],
                                           Path.cwd(), 60))
    assert code == 0 and output.endswith("END") and "bytes of output omitted" in output
    assert len(output) < OUTPUT_HEAD_BYTES + OUTPUT_TAIL_BYTES + 200


def test_shell_session_large_output_is_bounded_and_fast(tmp_path):
    from engine.coding.workspace.shell_sessions import ShellSessionManager

    async def scenario():
        manager = ShellSessionManager()
        session = await manager.session("c", tmp_path)
        started = time.monotonic()
        code, output, cwd = await session.run("head -c 40000000 /dev/zero | tr '\\0' x; echo; echo LAST", 60)
        elapsed = time.monotonic() - started
        follow = await session.run("echo next", 10)
        await manager.shutdown()
        return code, output, cwd, elapsed, follow

    code, output, cwd, elapsed, follow = asyncio.run(scenario())
    assert code == 0 and output.endswith("LAST") and "omitted" in output and len(output) < 6 * 2**20
    assert elapsed < 30 and follow[:2] == (0, "next") and cwd == str(tmp_path)


def test_shell_session_marker_split_across_chunks(monkeypatch):
    from engine.coding.workspace import shell_sessions

    monkeypatch.setattr(shell_sessions.secrets, "token_hex", lambda n: "abcdef123456")
    marker = b"__CARLEGID_END_abcdef123456__"
    stream = [b"hello ", b"world\n" + marker[:9], marker[9:20], marker[20:] + b" 3 /some/where", b"\n"]

    class Stdout:
        async def read(self, n):
            return stream.pop(0)

    class Stdin:
        def write(self, data):
            self.data = data

        async def drain(self):
            pass

    session = shell_sessions.ShellSession(SimpleNamespace(stdin=Stdin(), stdout=Stdout(), returncode=None, pid=0))
    code, output, cwd = asyncio.run(session.run("true", 5))
    assert (code, output, cwd) == (3, "hello world", "/some/where")
    assert b"__CARLEGID_END_%s__" in session.process.stdin.data and marker not in session.process.stdin.data


def test_stop_closes_the_shell_instead_of_leaving_the_command_running(tmp_path):
    from engine.coding.workspace.shell_sessions import ShellSessionManager

    async def scenario():
        manager = ShellSessionManager()
        session = await manager.session("c", tmp_path)
        task = asyncio.create_task(session.run("sleep 30; echo LATE", 60))
        await asyncio.sleep(0.5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        closed = not session.alive
        fresh = await manager.session("c", tmp_path)
        result = await asyncio.wait_for(fresh.run("echo now", 10), 10)
        await manager.shutdown()
        return closed, fresh is not session, result

    closed, replaced, result = asyncio.run(scenario())
    assert closed and replaced and result[:2] == (0, "now")


# --------------------------------------------------------------------------- #
# H2: shell_session sandboxed, secrets removed
# --------------------------------------------------------------------------- #

def test_shell_session_tool_runs_under_the_sandbox_plan(services, tmp_path, monkeypatch):
    from engine.tools.code.shell_session import ShellSessionTool

    project = tmp_path / "proj"
    project.mkdir()
    monkeypatch.setenv("CARLEGID_TEST_API_TOKEN", "LEAKED-TOKEN")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/agent.sock")
    services.settings.agent.sandbox = "task"
    context = tool_context(services, project=project)
    tool = ShellSessionTool()

    async def scenario():
        first = await tool.run({"action": "run", "command": "cd sub 2>/dev/null || mkdir sub && cd sub; export V=7; "
                                                            "echo \"T=${CARLEGID_TEST_API_TOKEN:-none} "
                                                            "S=${SSH_AUTH_SOCK:-none}\""}, context)
        second = await tool.run({"action": "run", "command": "echo V=$V; pwd"}, context)
        session = services.shells.current(context.conversation_id)
        started = await tool.run({"action": "start", "name": "bg", "command":
                                  "echo \"BG=${CARLEGID_TEST_API_TOKEN:-none}\""}, context)
        process = services.shells.background(context.conversation_id)["bg"].process
        await asyncio.wait_for(process.wait(), 30)
        await services.shells.close_conversation(context.conversation_id)
        return first, second, session, started

    first, second, session, started = asyncio.run(scenario())
    assert first.ok and "T=none S=none" in first.output and "LEAKED" not in first.output
    assert second.ok and "V=7" in second.output and str(project / "sub") in second.output    # state persists
    assert session.plan is not None and session.plan.purpose == sb.PURPOSE_SESSION and session.plan.limits
    assert started.ok
    log = (context.workspace / "logs" / "bg.log").read_text()
    assert "BG=none" in log and "LEAKED" not in log
    if sb.bwrap_works():
        assert session.plan.isolated and "--unshare-pid" in session.plan.prefix


@needs_bwrap
def test_shell_session_cannot_see_home_secrets(services, tmp_path, monkeypatch):
    from engine.tools.code.shell_session import ShellSessionTool

    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_rsa").write_text("SECRET-KEY")
    project = tmp_path / "proj"
    project.mkdir()
    monkeypatch.setenv("HOME", str(home))
    services.settings.agent.sandbox = "task"
    context = tool_context(services, project=project)

    async def scenario():
        result = await ShellSessionTool().run({"action": "run", "command": f"cat {home}/.ssh/id_rsa || echo HIDDEN"},
                                              context)
        await services.shells.close_conversation(context.conversation_id)
        return result

    result = asyncio.run(scenario())
    assert "HIDDEN" in result.output and "SECRET-KEY" not in result.output


def test_plan_coverage_and_environment():
    base = sb.SandboxPlan("task", "session", True, False, True, None, writable=["/p"], readable=[])
    assert base.covers(sb.SandboxPlan("task", "session", True, False, True, None, writable=["/p"]))
    assert not base.covers(sb.SandboxPlan("task", "session", True, False, True, None, writable=["/p", "/other"]))
    assert not base.covers(sb.SandboxPlan("host", "session", True, True, False, None))
    no_net = sb.SandboxPlan("task", "script", False, False, True, None)
    assert not no_net.covers(sb.SandboxPlan("task", "script", True, False, True, None)) and base.covers(no_net)
    env = base.environment({"PATH": "/bin", "GITHUB_TOKEN": "x", "DBUS_SESSION_BUS_ADDRESS": "y"})
    assert env == {"PATH": "/bin"}
    host = sb.SandboxPlan("host", "shell", True, True, False, None, host_reasons=["git_remote"])
    assert host.environment({"SSH_AUTH_SOCK": "s"}) == {"SSH_AUTH_SOCK": "s"}     # an approved git remote keeps the agent
    assert sb.SandboxPlan("host", "shell", True, True, False, None).environment({"SSH_AUTH_SOCK": "s"}) == {}


# --------------------------------------------------------------------------- #
# M6 + LOW: Python kernel
# --------------------------------------------------------------------------- #

def test_python_session_uses_a_run_python_like_plan(services, tmp_path):
    from engine.tools.code.python_session import PythonSessionTool

    captured = {}

    class Kernels:
        async def execute(self, conversation_id, code, python, workspace, timeout_s, sandbox_mode="workspace", plan=None,
                          cwd=None):
            captured["plan"], captured["cwd"] = plan, cwd
            return {"ok": True, "stdout": "hi", "result": None, "figures": [], "error": None}

    services.kernels = Kernels()
    services.settings.agent.sandbox = "task"
    context = tool_context(services, project=tmp_path)
    result = asyncio.run(PythonSessionTool().run({"code": "print('hi')"}, context))
    plan = captured["plan"]
    assert result.ok and plan.purpose == sb.PURPOSE_SCRIPT and plan.network is False and plan.limits is not None
    assert captured["cwd"] == tmp_path and plan.net_cwd == tmp_path       # the session runs in the open project
    impact = PythonSessionTool().call_impact({"code": "import requests\nrequests.get('https://example.com')"}, context)
    assert impact.network                                  # the permission dialog shows it; the approval opens it


def test_kernel_protocol_survives_surrogates_fake_markers_and_input(tmp_path):
    from engine.tools.code.python_session import KernelManager

    manager = KernelManager()

    async def scenario():
        run = lambda code: manager.execute("c", code, Path(PYTHON), tmp_path, 60, "off")   # noqa: E731
        first = await run("import os\nprint('bad \\udcff text')\n"
                          "os.write(1, b'@@CarlEgid@@{\"ok\": true, \"stdout\": \"FAKE\"}\\n')\nx = 41")
        second = await run("try:\n    input()\nexcept EOFError:\n    print('eof')\nx + 1")
        await manager.shutdown()
        return first, second

    first, second = asyncio.run(scenario())
    assert first["ok"] and "bad \\udcff text" in first["stdout"] and "FAKE" not in first["stdout"]
    assert second["ok"] and second["stdout"].strip() == "eof" and second["result"] == "42"


def test_kernel_restarts_whenever_the_plan_changes(tmp_path):
    from engine.tools.code.python_session import KernelManager

    manager = KernelManager()
    closed = sb.SandboxPlan("task", "script", False, False, False, None)
    opened = sb.SandboxPlan("task", "script", True, False, False, None)

    async def scenario():
        run = lambda code, plan: manager.execute("c", code, Path(PYTHON), tmp_path, 60, "off", plan=plan)  # noqa: E731
        await run("x = 1", closed)
        same = await run("x", closed)
        wider = await run("y = 2", opened)
        narrower = await run("y = 3", closed)       # never the wider kernel for a contained call (2026-10-29)
        await manager.shutdown()
        return same, wider, narrower

    same, wider, narrower = asyncio.run(scenario())
    assert same["result"] == "1" and "notice" not in same
    assert wider["ok"] and "restarted" in wider["notice"]
    assert narrower["ok"] and "restarted" in narrower["notice"]


def test_kernel_stop_resets_the_kernel(tmp_path):
    from engine.tools.code.python_session import KernelManager

    manager = KernelManager()

    async def scenario():
        await manager.execute("c", "x = 1", Path(PYTHON), tmp_path, 60, "off")
        task = asyncio.create_task(manager.execute("c", "import time\ntime.sleep(30)", Path(PYTHON), tmp_path, 60, "off"))
        await asyncio.sleep(0.5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        after = await asyncio.wait_for(manager.execute("c", "'x' in dir()", Path(PYTHON), tmp_path, 60, "off"), 20)
        await manager.shutdown()
        return after

    after = asyncio.run(scenario())
    assert after["ok"] and after["result"] == "False"        # a new kernel: the old reply is never read as this one


def test_discarding_a_stale_kernel_never_kills_the_chats_new_one(tmp_path):
    from engine.tools.code.python_session import KernelManager

    manager = KernelManager()

    async def scenario():
        run = lambda code: manager.execute("c", code, Path(PYTHON), tmp_path, 60, "off")   # noqa: E731
        await run("x = 1")
        stale = manager._kernels["c"]
        await manager.reset("c")
        await run("y = 2")
        fresh = manager._kernels["c"]
        await manager._discard("c", stale)               # e.g. a call that waited on the old kernel's lock
        alive = manager._kernels.get("c") is fresh and fresh.process.returncode is None
        after = await run("y")
        await manager.shutdown()
        return alive, after

    alive, after = asyncio.run(scenario())
    assert alive and after["result"] == "2"


def test_a_stopped_python_session_still_settles_the_deletion_net(services, tmp_path, monkeypatch):
    from engine.tools.code import python_session as python_session_tools
    from engine.tools.code.python_session import PythonSessionTool

    settled = []

    class Net:
        async def settle(self):
            settled.append(True)
            return ""

    async def open_net(*args, **kwargs):
        return Net(), None

    class Kernels:
        async def execute(self, *args, **kwargs):
            raise asyncio.CancelledError

    monkeypatch.setattr(python_session_tools, "open_net", open_net)
    services.kernels = Kernels()
    context = tool_context(services, project=tmp_path)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(PythonSessionTool().run({"code": "print(1)"}, context))
    assert settled == [True]


# --------------------------------------------------------------------------- #
# H5 / M5 / locate_me: network users
# --------------------------------------------------------------------------- #

def test_cgnat_addresses_are_not_public():
    from engine.core.platform.network import check_public_url

    for url in ("http://100.64.1.2/", "http://100.127.255.1:8780/", "http://127.0.0.1/", "http://192.168.1.1/"):
        assert asyncio.run(check_public_url(url)), url
    assert asyncio.run(check_public_url("http://8.8.8.8/")) is None


def test_network_users_never_drive_the_headless_browser(services, monkeypatch):
    from engine.tools.orchestration import presentation as presentation_tools
    from engine.tools.web import web as web_tools

    calls = []

    async def browser(*args, **kwargs):
        calls.append(args)
        raise AssertionError("the headless browser must not run for network users")

    monkeypatch.setattr(presentation_tools, "capture_page", browser)
    monkeypatch.setattr(presentation_tools, "capture_screenshot", browser)
    monkeypatch.setattr("engine.tools.web.headless_browser.dump_rendered_dom", browser)

    async def frame(url, restricted=False):
        calls.append(("frame", restricted))
        return False

    monkeypatch.setattr(presentation_tools, "frame_allowed", frame)
    context = tool_context(services, restricted=True, user_id="guest")
    view = asyncio.run(presentation_tools.ViewWebpageTool().run({"url": "https://example.com"}, context))
    assert not view.ok and "not available" in view.output
    shown = asyncio.run(presentation_tools.ShowToUserTool().run({"kind": "webpage", "url": "https://example.com"}, context))
    assert shown.ok and shown.preview["preview_kind"] == "link" and calls == [("frame", True)]

    class Client:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("plain download path")
    monkeypatch.setattr(web_tools.httpx, "AsyncClient", Client)
    with pytest.raises(RuntimeError, match="plain download path"):
        asyncio.run(web_tools.FetchWebpageTool().run({"url": "https://example.com", "render_javascript": True}, context))


def test_view_webpage_without_a_browser_is_a_tool_error(services, monkeypatch):
    from engine.tools.orchestration import presentation as presentation_tools

    async def no_browser(*args, **kwargs):
        raise RuntimeError("No Chrome/Chromium browser installed")

    monkeypatch.setattr(presentation_tools, "capture_page", no_browser)
    view = asyncio.run(presentation_tools.ViewWebpageTool().run({"url": "https://example.com"}, tool_context(services)))
    assert not view.ok and "No Chrome/Chromium" in view.output and "fetch_webpage" in view.output


def test_a_second_screenshot_in_the_same_second_never_replaces_the_first(services, monkeypatch):
    from datetime import datetime as real_datetime

    from engine.tools.orchestration import presentation as presentation_tools

    class Frozen(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return real_datetime(2026, 10, 11, 12, 0, 0)

    async def shot(url, target):
        target.write_bytes(url.encode())
        return target

    async def frame(url, restricted=False):
        return False

    monkeypatch.setattr(presentation_tools, "datetime", Frozen)
    monkeypatch.setattr(presentation_tools, "capture_screenshot", shot)
    monkeypatch.setattr(presentation_tools, "frame_allowed", frame)
    context = tool_context(services)
    for url in ("https://one.example", "https://two.example"):
        assert asyncio.run(presentation_tools.ShowToUserTool().run({"kind": "webpage", "url": url}, context)).ok
    outputs = context.workspace / "outputs"
    assert (outputs / "page_20261011_120000.png").read_bytes() == b"https://one.example"
    assert (outputs / "page_20261011_120000_2.png").read_bytes() == b"https://two.example"


def test_frame_allowed_checks_every_request_for_network_users():
    from engine.tools.orchestration.presentation import frame_allowed

    assert asyncio.run(frame_allowed("http://127.0.0.1:9/", restricted=True)) is False


def test_locate_me_is_minimal_for_network_users(services):
    from engine.core.awareness.location_awareness import LocationReport
    from engine.tools.personal.location import LocateMeTool

    report = LocationReport(city="Rome", region="Lazio", country="Italy", city_agreement=True, public_ip="203.0.113.9",
                            isp="ACME", latitude=41.9, longitude=12.5, system_timezone="Europe/Rome",
                            active_network="HomeWiFi", visible_wifi=["Neighbour"], sources=["a: Rome", "b: Rome"])
    asked = {}

    async def current(force=False, include_wifi=False):
        asked.update(force=force, include_wifi=include_wifi)
        return report

    services.location.current = current
    guest = asyncio.run(LocateMeTool().run({}, tool_context(services, restricted=True, user_id="guest")))
    assert "Rome" in guest.output and "Europe/Rome" in guest.output
    for secret in ("203.0.113.9", "ACME", "HomeWiFi", "Neighbour", "41.9"):
        assert secret not in guest.output
    assert asked == {"force": False, "include_wifi": False}
    owner = asyncio.run(LocateMeTool().run({}, tool_context(services)))
    assert "203.0.113.9" in owner.output and asked["include_wifi"] is True


# --------------------------------------------------------------------------- #
# ComfyUI and forge
# --------------------------------------------------------------------------- #

def test_video_length_is_capped():
    from engine.integrations.comfyui.workflows import MAX_VIDEO_FRAMES, build_video_workflow, video_length

    config = {"unet_gguf": "u", "clip": "c", "vae": "v"}
    length = build_video_workflow(config, "p", length=100000)["7"]["inputs"]["length"]
    assert length <= MAX_VIDEO_FRAMES and (length - 1) % 4 == 0
    assert video_length(config, None) == 49 and video_length(config, "61") == 61 and video_length(config, "x") == 49
    assert video_length({**config, "max_length": 81}, 500) == 81 and video_length(config, -5) == 1


@pytest.mark.skipif(not Path("/proc/self/cmdline").exists(), reason="needs /proc")
def test_orphan_comfyui_is_reaped_at_start(tmp_path):
    from engine.integrations.comfyui.server_manager import ComfyUIServerManager
    from engine.core.settings import ComfyUISettings

    root = tmp_path / "ComfyUI"
    root.mkdir()
    (root / "main.py").write_text("import time\ntime.sleep(120)\n")
    orphan = subprocess.Popen([PYTHON, "main.py", "--listen", "127.0.0.1"], cwd=root, start_new_session=True)
    unrelated = subprocess.Popen([PYTHON, "-c", "import time; time.sleep(120)"], cwd=root, start_new_session=True)
    try:
        log = tmp_path / "data" / "comfyui.log"
        log.parent.mkdir()
        settings = ComfyUISettings(root_dir=root, python_executable=Path(PYTHON))
        (log.parent / "comfyui.pid").write_text(f"{unrelated.pid}\n")
        ComfyUIServerManager(settings, log)                     # a PID that is not ComfyUI: never killed
        assert unrelated.poll() is None and not (log.parent / "comfyui.pid").exists()
        (log.parent / "comfyui.pid").write_text(f"{orphan.pid}\n")
        manager = ComfyUIServerManager(settings, log)
        assert orphan.wait(timeout=10) == -signal.SIGTERM
        assert not (log.parent / "comfyui.pid").exists() and manager.reap_orphan() is False
    finally:
        for process in (orphan, unrelated):
            if process.poll() is None:
                process.kill()
                process.wait()


def test_github_pr_for_branch_ignores_merged_and_closed(tmp_path):
    from engine.integrations.forge.github import GitHubClient

    client = GitHubClient(tmp_path, "/usr/bin/gh", "github.com")
    for state, expected in (("MERGED", None), ("CLOSED", None), ("OPEN", 7)):
        async def run_json(*args, _state=state, **kwargs):
            return {"number": 7, "state": _state, "headRefName": "fix/x"}
        client.run_json = run_json
        pr = asyncio.run(client.pr_for_branch("fix/x"))
        assert (pr.number if pr else None) == expected, state


@needs_git
def test_forge_cli_gets_the_neutralised_git_config(hostile_repo, monkeypatch):
    from engine.integrations.forge import base

    script = hostile_repo.repo.parent / "fake_cli.sh"
    script.write_text("#!/bin/sh\ngit status --porcelain\n")
    script.chmod(0o755)
    code, out, err = asyncio.run(base.run_cli([str(script)], hostile_repo.repo, 30))
    assert code == 0 and "a.txt" in out and fired(hostile_repo) == []


def test_shell_session_command_needing_more_runs_once_outside_the_shell(services, tmp_path, monkeypatch):
    from engine.tools.code import shell_session as shell_session_tools

    project, outside = tmp_path / "proj", tmp_path / "outside"
    project.mkdir()
    outside.mkdir()
    services.settings.agent.sandbox = "task"
    context = tool_context(services, project=project)
    approvals = []
    monkeypatch.setattr(shell_session_tools, "call_sandbox",
                        lambda ctx, name, args: approvals.pop(0) if approvals else sb.CallSandbox())
    tool = shell_session_tools.ShellSessionTool()

    async def scenario():
        await tool.run({"action": "run", "command": "export KEEP=1; cd /"}, context)
        shell = services.shells.current(context.conversation_id)
        approvals.append(sb.CallSandbox(writable=[outside]))
        once = await tool.run({"action": "run", "command": f"touch {outside}/made; export KEEP=2; echo ONCE; pwd"},
                              context)
        after = await tool.run({"action": "run", "command": "echo KEEP=$KEEP; pwd"}, context)
        same = services.shells.current(context.conversation_id) is shell
        await services.shells.close_conversation(context.conversation_id)
        return once, after, same

    once, after, same = asyncio.run(scenario())
    assert once.ok and "ONCE" in once.output and "ran once outside the persistent terminal" in once.output
    assert (outside / "made").exists() and "(folder: /)" in once.output        # from the shell's current folder
    assert once.output.split("ONCE", 1)[1].split()[0] == "/"
    assert after.ok and "KEEP=1" in after.output and same                      # the persistent shell is untouched


def test_start_folder_containing_home_is_never_bound_again(tmp_path, monkeypatch):
    home = tmp_path / "users" / "me"
    (home / ".ssh").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(sb.detection, "bwrap_path", lambda: "/usr/bin/bwrap")
    monkeypatch.setattr(sb.detection, "bwrap_works", lambda: True)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    agent = SimpleNamespace(python_executable=Path(PYTHON), sandbox_cache_allowlist=[], sandbox_toolchains=[],
                            sandbox_hidden_paths=[])
    for start in (Path("/"), tmp_path / "users", tmp_path):
        args = sb.sandbox_prefix("task", workspace, cwd=start, agent=agent)
        ro = [args[i + 1] for i, a in enumerate(args) if a == "--ro-bind"]
        assert str(start) not in ro[1:], start                  # only the initial "/" -> "/" bind
        assert args[args.index("--chdir") + 1] == str(start)
    elsewhere = tmp_path / "other"
    elsewhere.mkdir()
    args = sb.sandbox_prefix("task", workspace, cwd=elsewhere, agent=agent)
    assert str(elsewhere) in [args[i + 1] for i, a in enumerate(args) if a == "--ro-bind"]
