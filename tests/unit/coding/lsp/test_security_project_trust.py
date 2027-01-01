"""
Decision D4: programs found inside a project that looks cloned or downloaded (language servers in node_modules/.bin,
formatters in .venv/bin...) run outside the sandbox only after the user allowed them ONCE for that project; denied =
the program on PATH or none; the user's own projects are unchanged (engine/coding/workspace/project_trust.py,
engine/coding/lsp/servers.py + manager.py, engine/tools/code/intel.py, engine/coding/assist/auto_format.py).
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.workspace import project_trust
from engine.coding.lsp import servers

USER = ("Me Myself", "me@example.org")
OTHER = ("Someone Else", "other@example.net")
FAKE_LS = "carlegid-fake-ls"
CUSTOM = {"fakelang": {"command": [FAKE_LS, "--stdio"], "extensions": [".fake"], "language": "fakelang"}}


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """A HOME with a global git identity, an empty PATH bin folder (git kept reachable) and a data folder."""
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text(f"[user]\n\tname = {USER[0]}\n\temail = {USER[1]}\n")
    git = shutil.which("git")
    assert git, "git is needed by these tests"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.delenv("XDG_DOWNLOAD_DIR", raising=False)
    monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.path.dirname(git)}")
    project_trust.reset_cache()
    yield home
    project_trust.reset_cache()


def settings_for(tmp_path, mode="ask_downloaded"):
    return SimpleNamespace(agent=SimpleNamespace(project_local_tools=mode), paths=SimpleNamespace(data_dir=tmp_path / "data"))


def git(root: Path, *args: str, author=OTHER) -> None:
    env = {**os.environ, "GIT_AUTHOR_NAME": author[0], "GIT_AUTHOR_EMAIL": author[1], "GIT_COMMITTER_NAME": author[0],
           "GIT_COMMITTER_EMAIL": author[1]}
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, env=env)


def make_repo(root: Path, author=OTHER, remote=True) -> Path:
    root.mkdir(parents=True)
    (root / "README.md").write_text("hello")
    git(root, "init", "-q")
    git(root, "add", "README.md")
    git(root, "commit", "-q", "-m", "first", author=author)
    if remote:
        git(root, "remote", "add", "origin", "https://example.com/someone/project.git")
    return root


def fake_program(folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    program = folder / name
    program.write_text("#!/bin/sh\nexit 0\n")
    program.chmod(0o755)
    return program


class Permissions:
    def __init__(self, answer: bool):
        self.answer = answer
        self.requests = []

    async def request(self, conversation_id, tool_name, arguments, summary, emit, force_ask=False, always_ask=False, **kw):
        self.requests.append((tool_name, arguments, summary, always_ask))
        return self.answer


def context_for(tmp_path, answer=True, mode="ask_downloaded", restricted=False):
    async def emit(event):
        return None

    services = SimpleNamespace(permissions=Permissions(answer), settings=settings_for(tmp_path, mode))
    return SimpleNamespace(conversation_id="c1", services=services, emit=emit, restricted=restricted,
                           computer_access=True)


# --------------------------------------------------------------------------- #
# The rule
# --------------------------------------------------------------------------- #

def test_rule_cloned_downloaded_and_own(home, tmp_path):
    assert project_trust.foreign_reason(make_repo(tmp_path / "cloned")).startswith("cloned repository")
    assert project_trust.foreign_reason(make_repo(tmp_path / "mine", author=USER)) == ""        # started by the user
    assert project_trust.foreign_reason(make_repo(tmp_path / "local", remote=False)) == ""     # no remote
    plain = tmp_path / "plain"
    plain.mkdir()
    assert project_trust.foreign_reason(plain) == ""                                             # not a repository
    downloaded = home / "Downloads" / "tool-1.0"
    downloaded.mkdir(parents=True)
    assert "Downloads" in project_trust.foreign_reason(downloaded)                               # default XDG folder


def test_rule_reads_the_xdg_download_folder_and_the_global_identity_only(home, tmp_path):
    (home / ".config").mkdir()
    (home / ".config" / "user-dirs.dirs").write_text('XDG_DOWNLOAD_DIR="$HOME/Scaricati"\n')
    assert project_trust.download_dir() == Path(os.path.realpath(home / "Scaricati"))
    inside = home / "Scaricati" / "x"
    inside.mkdir(parents=True)
    assert project_trust.foreign_reason(inside)
    # A cloned repository cannot make itself "own" with its local config
    repo = make_repo(tmp_path / "tricky")
    git(repo, "config", "user.email", OTHER[1])
    git(repo, "config", "user.name", OTHER[0])
    assert project_trust.foreign_reason(repo)


# --------------------------------------------------------------------------- #
# Ask once, remember, denied = PATH or none
# --------------------------------------------------------------------------- #

def test_ask_once_and_remember(home, tmp_path):
    repo = make_repo(tmp_path / "cloned")
    program = fake_program(repo / "node_modules" / ".bin", FAKE_LS)
    context = context_for(tmp_path, answer=True)
    settings = context.services.settings
    assert not project_trust.local_tools_allowed(repo, settings)                 # not answered yet: not used
    assert asyncio.run(project_trust.ensure_local_tools(context, repo, program)) is True
    assert len(context.services.permissions.requests) == 1
    tool, arguments, summary, always_ask = context.services.permissions.requests[0]
    assert tool == "project_local_tools" and always_ask and str(program) in str(summary)
    assert asyncio.run(project_trust.ensure_local_tools(context, repo, program)) is True
    assert len(context.services.permissions.requests) == 1                       # remembered: no second dialog
    # Persisted: a fresh store on the same data folder reads the answer
    assert project_trust.TrustStore(Path(settings.paths.data_dir) / "project_trust.json").get(repo) is True
    assert project_trust.local_tools_allowed(repo, settings)


def test_denied_uses_path_or_nothing(home, tmp_path):
    repo = make_repo(tmp_path / "cloned")
    fake_program(repo / "node_modules" / ".bin", FAKE_LS)
    context = context_for(tmp_path, answer=False)
    assert asyncio.run(project_trust.ensure_local_tools(context, repo, FAKE_LS)) is False
    assert asyncio.run(project_trust.ensure_local_tools(context, repo, FAKE_LS)) is False
    assert len(context.services.permissions.requests) == 1                       # the denial is remembered too
    assert not project_trust.local_tools_allowed(repo, context.services.settings)
    assert servers.find_server("fakelang", repo, CUSTOM, local=False) is None    # never the project's own
    on_path = fake_program(tmp_path / "bin", FAKE_LS)
    found = servers.find_server("fakelang", repo, CUSTOM, local=False)
    assert found is not None and found[1][0] == str(on_path)                     # the global one


def test_restricted_or_unanswerable_contexts_are_never_asked(home, tmp_path):
    repo = make_repo(tmp_path / "cloned")
    context = context_for(tmp_path, restricted=True)
    assert asyncio.run(project_trust.ensure_local_tools(context, repo, FAKE_LS)) is False
    assert context.services.permissions.requests == []
    assert project_trust.store_for(context.services.settings).get(repo) is None  # nothing remembered


def test_own_project_unchanged_and_trust_mode(home, tmp_path):
    mine = make_repo(tmp_path / "mine", author=USER)
    program = fake_program(mine / "node_modules" / ".bin", FAKE_LS)
    context = context_for(tmp_path)
    assert asyncio.run(project_trust.ensure_local_tools(context, mine, program)) is True
    assert context.services.permissions.requests == []
    assert servers.find_server("fakelang", mine, CUSTOM)[1][0] == str(program)  # the project's own, as before
    cloned = make_repo(tmp_path / "cloned")
    trusting = context_for(tmp_path, mode="trust")
    assert asyncio.run(project_trust.ensure_local_tools(trusting, cloned, FAKE_LS)) is True
    assert trusting.services.permissions.requests == []
    assert project_trust.local_tools_allowed(cloned, trusting.services.settings)


# --------------------------------------------------------------------------- #
# Wiring: language servers and formatters
# --------------------------------------------------------------------------- #

def test_language_server_of_a_cloned_project_asks_through_client_for(home, tmp_path, monkeypatch):
    from engine.coding.lsp import manager as manager_module
    from engine.tools.code import intel as code_intel_tools

    repo = make_repo(tmp_path / "cloned")
    program = fake_program(repo / "node_modules" / ".bin", FAKE_LS)
    (repo / "a.fake").write_text("x")
    manager = manager_module.LspManager()
    manager.custom = CUSTOM
    settings = settings_for(tmp_path)
    monkeypatch.setattr("engine.coding.lsp.get_manager", lambda settings=None: manager)
    monkeypatch.setattr(project_trust, "store_for", lambda s=None, _store=project_trust.TrustStore(
        tmp_path / "data" / "project_trust.json"): _store)
    started = []

    async def fake_lsp_for(root, language, settings=None, start=True):
        started.append(servers.find_server(language, Path(root), CUSTOM, local=manager.local_allowed(root)))
        return None

    monkeypatch.setattr("engine.coding.lsp.lsp_for", fake_lsp_for)
    context = SimpleNamespace(conversation_id="c1", services=SimpleNamespace(permissions=Permissions(False),
                              settings=settings), emit=None, restricted=False, computer_access=True,
                              code_root=repo, project_root=repo)
    asyncio.run(code_intel_tools.client_for(repo / "a.fake", context, "fakelang"))
    asyncio.run(code_intel_tools.client_for(repo / "a.fake", context, "fakelang"))
    assert len(context.services.permissions.requests) == 1                       # asked once, denied, remembered
    assert started == [None, None]                                               # never the project's server
    assert not manager.available(repo, "fakelang")
    project_trust.store_for().set(repo, True)
    assert manager.available(repo, "fakelang")
    assert servers.find_server("fakelang", repo, CUSTOM, local=manager.local_allowed(repo))[1][0] == str(program)


def test_formatter_of_a_cloned_project(home, tmp_path, monkeypatch):
    from engine.coding.assist import auto_format

    repo = make_repo(tmp_path / "cloned")
    (repo / "pyproject.toml").write_text("[tool.black]\nline-length = 100\n")
    local_black = fake_program(repo / ".venv" / "bin", "black")
    seen = []
    monkeypatch.setattr(auto_format, "format_turn", lambda root, changes, **kw: seen.append(kw["formatters"]) or
                        auto_format.FormatReport())

    def run(answer):
        context = context_for(tmp_path, answer=answer)
        context.project_root = repo
        context.services.file_reads = SimpleNamespace(record=None, changed_since_read=None)
        context.services.checkpoints = None
        monkeypatch.setattr(project_trust, "store_for", lambda s=None: project_trust.TrustStore(
            tmp_path / f"data-{answer}" / "project_trust.json"))
        asyncio.run(auto_format.format_turn_for_context(context, [(repo / "a.py", None)]))
        return context

    denied = run(False)
    assert len(denied.services.permissions.requests) == 1 and seen[-1] == {}        # no black on PATH: none
    global_black = fake_program(tmp_path / "bin", "black")
    run(False)
    assert seen[-1][".py"].argv[0] == str(global_black)                              # denied: the one on PATH
    allowed = run(True)
    assert len(allowed.services.permissions.requests) == 1 and seen[-1][".py"].argv[0] == str(local_black)
    # Own project: the project's black, no question (unchanged)
    mine = make_repo(tmp_path / "mine", author=USER)
    (mine / "pyproject.toml").write_text("[tool.black]\n")
    own_black = fake_program(mine / ".venv" / "bin", "black")
    assert auto_format.detect_formatters(mine)[".py"].argv[0] == str(own_black)


# --------------------------------------------------------------------------- #
# No answer (expired / chat stopped): denied this once, never remembered
# --------------------------------------------------------------------------- #

def test_unanswered_dialog_is_not_remembered(home, tmp_path):
    repo = make_repo(tmp_path / "cloned")
    context = context_for(tmp_path, answer=False)
    fake = context.services.permissions

    async def unanswered(conversation_id, tool_name, arguments, summary, emit, report=None, **kw):
        fake.requests.append(tool_name)
        report.update(answered=False, decision="deny")
        return False

    fake.request = unanswered
    store = project_trust.store_for(context.services.settings)
    assert asyncio.run(project_trust.ensure_local_tools(context, repo, FAKE_LS)) is False
    assert store.get(repo) is None                                               # nothing remembered
    assert asyncio.run(project_trust.ensure_local_tools(context, repo, FAKE_LS)) is False
    assert len(fake.requests) == 2                                               # asked again next time
    fake.request = Permissions(True).request                                     # now an explicit allow
    assert asyncio.run(project_trust.ensure_local_tools(context, repo, FAKE_LS)) is True
    assert store.get(repo) is True


def test_permission_manager_reports_unanswered_dialogs(monkeypatch):
    from engine.security.permissions import permission_manager as pm

    manager = pm.PermissionManager({})
    events = []

    async def emit(event):
        events.append(event)

    async def scenario():
        monkeypatch.setattr(pm, "PERMISSION_TIMEOUT_S", 0.05)
        expired: dict = {}
        assert not await manager.request("c1", "project_local_tools", {"a": 1}, "s", emit, always_ask=True,
                                         report=expired)
        monkeypatch.setattr(pm, "PERMISSION_TIMEOUT_S", 5)
        stopped: dict = {}
        task = asyncio.create_task(manager.request("c1", "project_local_tools", {"a": 2}, "s", emit, always_ask=True,
                                                   report=stopped))
        await asyncio.sleep(0.05)
        manager.cancel_conversation("c1")
        assert not await task
        denied: dict = {}
        task = asyncio.create_task(manager.request("c1", "project_local_tools", {"a": 3}, "s", emit, always_ask=True,
                                                   report=denied))
        await asyncio.sleep(0.05)
        request_id = [e for e in events if e.type == "permission_request"][-1].data["request_id"]
        manager.resolve(request_id, pm.DENY)
        assert not await task
        return expired, stopped, denied

    expired, stopped, denied = asyncio.run(scenario())
    assert expired["answered"] is False and stopped["answered"] is False
    assert expired["by"] == "expired" and stopped["by"] == "stopped"               # the audit log's who (S2)
    assert denied == {"answered": True, "decision": "deny", "by": "user"}
