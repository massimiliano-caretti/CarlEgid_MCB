"""
Destructive command guard (engine/security/guards/destructive_guard.py) and learning from the user's
corrections (engine/memory/correction_learner.py).

Guard: shell-aware parsing of tricky command lines, previews computed on a real temporary git
repository, the confirmation that is asked even with full access, the refusal when nobody can
confirm (automations, bridges, API, CLI without a terminal), the single dialog of the tools.
Learning: multilingual detection, merge of similar rules, and a MULTI-TURN run through ChatRunner
with a fake model: a correction in one chat must be in the prompt of the first turn of a NEW chat.
"""

from __future__ import annotations

import asyncio
import io
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core import stream_events as ev
from engine.security.permissions.permission_manager import (ALLOW_ONCE, CONFIRM_DESTRUCTIVE, DENY, NOT_CONFIRMABLE,
                                                   PermissionManager)
from engine.security.guards import destructive_guard as dg

PROJECT_ROOT = Path(__file__).resolve().parents[4]


# --------------------------------------------------------------------------- #
# Parser: 30+ command lines
# --------------------------------------------------------------------------- #

PARSER_CASES = [
    ("rm -rf /", ["delete"]),
    ('echo "rm -rf /"', []),                                   # harmless look-alike: an argument of echo
    ("echo 'rm -rf / && git reset --hard'", []),
    ('printf "%s\\n" "git push --force"', []),
    ('grep -rn "rm -rf" .', []),
    ("ls # rm -rf /", []),                                      # a comment
    ("cat <<EOF\nrm -rf /\ngit clean -fdx\nEOF\nls", []),       # here-document body is data
    ("git reset --soft HEAD~1", []),
    ("git reset --hard", ["git_reset_hard"]),
    ("git -C /srv/repo reset --hard origin/main", ["git_reset_hard"]),
    ("ls && rm -rf build/", ["delete"]),
    ("make clean; rm -r dist || true", ["delete"]),
    ("sudo rm -rf /opt/app", ["delete"]),
    ("FOO=1 env BAR=2 nohup nice -n 5 timeout 30 rm -rf cache", ["delete"]),
    ('bash -c "cd /tmp && rm -rf ~/stuff"', ["delete"]),
    ("sh -ec 'git clean -fdx'", ["git_clean"]),
    ('eval "git push -f origin main"', ["git_push_force"]),
    ("echo $(rm -rf /tmp/a)", ["delete"]),                      # command substitution runs
    ('echo "$(git branch -D old)"', ["git_branch_delete"]),     # also inside double quotes
    ("echo `rm -rf /tmp/q`", ["delete"]),
    ("echo '$(rm -rf /tmp/q)'", []),                            # single quotes: plain text
    ("diff <(rm -rf /tmp/z) b.txt", ["delete"]),               # process substitution
    ("(cd /tmp && rm -rf foo)", ["delete"]),
    ("f() { rm -rf /x; }; f", ["delete"]),
    ('for f in *.log; do rm -rf "$f"; done', ["delete"]),
    ('find . -name "*.pyc" -delete', ["find_delete"]),
    ("find /var/log -type f -exec rm {} \\;", ["find_delete"]),
    ("find . -name '*.py' -exec grep -l TODO {} +", []),
    ("git clean -fdx", ["git_clean"]),
    ("git clean -n -d", []),
    ("git push --force origin main", ["git_push_force"]),
    ("git push origin +main", ["git_push_force"]),
    ("git push origin :old-branch", ["git_push_force"]),
    ("git push -u origin main", []),
    ("git branch -D feature", ["git_branch_delete"]),
    ("git branch -d feature", []),
    ("git checkout -- .", ["git_discard"]),
    ("git restore --staged app.py", []),
    ("git restore app.py", ["git_discard"]),
    ("git stash clear", ["git_stash_drop"]),
    ('sqlite3 app.db "DROP TABLE users"', ["sql"]),
    ('psql -c "DELETE FROM users WHERE id = 3"', []),
    ('mysql -e "TRUNCATE TABLE logs"', ["sql"]),
    ("mkfs.ext4 /dev/sdb1", ["disk"]),
    ("dd if=/dev/zero of=/dev/sda bs=1M", ["dd"]),
    ("chmod -R 777 /etc", ["chmod_recursive"]),
    ("chmod +x run.sh", []),
    ("echo hi > notes.txt", ["truncate"]),
    ("echo hi >> notes.txt", []),
    ("make 2>&1 | tee build.log", ["truncate"]),
    ("make 2>/dev/null", []),
    ("pip uninstall -y numpy", ["uninstall"]),
    ("python3 -m pip uninstall requests", ["uninstall"]),
    ("pip install numpy", []),
    ("sudo apt-get purge vim", ["uninstall"]),
    ("kill -9 1234", ["kill"]),
    ("pkill -f server.py", ["kill"]),
    ("kill -l", []),
    ("shutdown -h now", ["power"]),
    ("command -v rm", []),
    ("xargs rm -rf < list.txt", ["delete"]),
    ("python -c \"import shutil; shutil.rmtree('/home/x')\"", ["delete"]),
    ("git status && git diff --stat", []),
]


@pytest.mark.parametrize("command, kinds", PARSER_CASES)
def test_parser_classifies_command_lines(command, kinds):
    assert [c.kind for c in dg.shell_candidates(command)] == kinds


def test_parser_details():
    (candidate,) = dg.shell_candidates("cd build; rm -rf -- *.o 'my dir'")
    assert candidate.targets == ["*.o", "my dir"] and candidate.recursive and candidate.cwd_shift == "build"
    (sudo,) = dg.shell_candidates("sudo -u root rm -rf /opt/x")
    assert sudo.invocation.sudo and sudo.targets == ["/opt/x"]
    (env_dir,) = dg.shell_candidates("env -C /srv rm -r data")
    assert env_dir.cwd_shift == "/srv"
    assert not dg.is_candidate("run_shell", {"command": "ls -la"})
    assert dg.is_candidate("shell_session", {"action": "run", "command": "git reset --hard"})
    assert not dg.is_candidate("shell_session", {"action": "logs", "name": "x"})


def test_python_code_candidates():
    code = """
import subprocess as sp, os, shutil, sqlite3
from pathlib import Path
sp.run(["git", "push", "--force"])
os.system("rm -rf ~/old")
shutil.rmtree(Path("build"))
Path("/etc/hosts").unlink()
conn = sqlite3.connect("app.db")
conn.execute("DROP TABLE users")
conn.execute("DELETE FROM t WHERE id = 1")
subprocess_like = "rm -rf /"          # a plain string is not run
print("git reset --hard")
"""
    kinds = [c.kind for c in dg.python_candidates(code)]
    assert sorted(kinds) == sorted(["git_push_force", "delete", "delete", "delete", "sql"])
    assert dg.python_candidates("print('hello')") == []
    assert dg.python_candidates("this is not python (") == []


# --------------------------------------------------------------------------- #
# Previews on a real temporary git repository
# --------------------------------------------------------------------------- #

def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                               "GIT_COMMITTER_EMAIL": "t@t"}).stdout


@pytest.fixture()
def repo_env(tmp_path, monkeypatch):
    """A git project (tracked, modified, untracked, ignored build output) and a separate 'system' temp folder."""
    # tmp_path is itself in the temp folder: point the guard's temp folder elsewhere so paths count as "outside"
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "systemp"))
    (tmp_path / "systemp").mkdir()
    repo = tmp_path / "project"
    (repo / "src").mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    (repo / ".gitignore").write_text("build/\n*.log\n")
    (repo / "src" / "app.py").write_text("print('v1')\n")
    (repo / "src" / "util.py").write_text("X = 1\n")
    (repo / "README.md").write_text("hello\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "first")
    (repo / "src" / "app.py").write_text("print('v2 - uncommitted work')\n")     # modified, not committed
    (repo / "notes.txt").write_text("my untracked notes\n")                     # untracked
    (repo / "build" / "lib").mkdir(parents=True)
    for i in range(5):
        (repo / "build" / "lib" / f"m{i}.o").write_bytes(b"x" * 100)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    env = dg.GuardEnv(cwd=repo.resolve(), workspace=workspace.resolve(), project_root=repo.resolve())
    return SimpleNamespace(repo=repo.resolve(), workspace=workspace.resolve(), env=env, tmp=tmp_path)


def test_preview_reset_and_checkout_count_uncommitted_changes(repo_env):
    assessment = dg.assess_shell("git reset --hard", repo_env.env)
    (finding,) = assessment.blocking
    assert finding.count == 1 and any("src/app.py" in line for line in finding.lines)
    assert assessment.severity == dg.SEVERITY_FULL
    discard = dg.assess_shell("git checkout -- .", repo_env.env).blocking[0]
    assert discard.count == 1 and "src/app.py" in "\n".join(discard.lines)
    assert dg.assess_shell("git checkout -- README.md", repo_env.env).blocking == []      # clean file: nothing lost
    assert dg.assess_shell("git checkout -b feature", repo_env.env).blocking == []         # a branch, not a path
    # Nothing to lose: a clean repository needs no confirmation
    git(repo_env.repo, "stash", "-q")
    assert not dg.assess_shell("git reset --hard", repo_env.env).requires_confirmation
    git(repo_env.repo, "stash", "pop", "-q")


def test_preview_clean_lists_untracked_files(repo_env):
    (finding,) = dg.assess_shell("git clean -fd", repo_env.env).blocking
    assert finding.count == 1 and finding.lines == ["notes.txt"]
    with_ignored = dg.assess_shell("git clean -fdx", repo_env.env).blocking[0]
    assert with_ignored.count == 2 and "build/" in with_ignored.lines


def test_preview_delete_lists_files_with_size(repo_env):
    (finding,) = dg.assess_shell("rm -rf src", repo_env.env).blocking
    assert finding.severity == dg.SEVERITY_FULL
    assert finding.count == 3                                  # src/, app.py, util.py
    assert {"src", "src/app.py", "src/util.py"} <= set(finding.lines)
    assert finding.size and finding.size > 0
    preview = dg.assess_shell("rm -rf src", repo_env.env).preview()
    assert preview["items"][0]["key"] == dg.T_DELETE and preview["severity"] == "full"
    # Ignored build output inside the project: lighter confirmation, still asked
    light = dg.assess_shell("rm -rf build/", repo_env.env)
    assert light.requires_confirmation and light.severity == dg.SEVERITY_LIGHT
    assert light.blocking[0].count == 7 and light.blocking[0].title.key == dg.T_DELETE_LIGHT
    # Nothing to delete, or only CarlEgid's own scratch folder: no confirmation
    assert not dg.assess_shell("rm -rf does-not-exist/", repo_env.env).requires_confirmation
    (repo_env.workspace / "outputs").mkdir()
    (repo_env.workspace / "outputs" / "x.png").write_bytes(b"1")
    (repo_env.workspace / "scratch").mkdir()
    (repo_env.workspace / "scratch" / "probe.py").write_text("1")
    assert not dg.assess_shell(f"rm -rf {repo_env.workspace}/scratch", repo_env.env).requires_confirmation
    # Deletion guard (safety.deletion_guard): the chat's outputs and the project's files are the user's
    assert dg.assess_shell(f"rm -rf {repo_env.workspace}/outputs", repo_env.env).requires_confirmation
    assert dg.assess_shell("rm notes.txt", repo_env.env).requires_confirmation
    # Guard off (only the owner, in the configuration): the earlier rules
    import dataclasses
    old_rules = dataclasses.replace(repo_env.env, deletion_guard=False)
    assert not dg.assess_shell(f"rm -rf {repo_env.workspace}/outputs", old_rules).requires_confirmation
    assert not dg.assess_shell("rm notes.txt", old_rules).requires_confirmation
    # The project root itself or home: critical
    assert dg.assess_shell(f"rm -rf {repo_env.repo}", repo_env.env).severity == dg.SEVERITY_FULL
    assert dg.assess_shell("cd build && rm -rf lib", repo_env.env).severity == dg.SEVERITY_LIGHT


def test_preview_find_delete_dry_run(repo_env):
    (repo_env.repo / "a.log").write_text("log")
    (repo_env.repo / "src" / "b.log").write_text("log")
    finding = dg.assess_shell("find . -name '*.log' -delete", repo_env.env).blocking[0]
    assert finding.count == 2 and finding.severity == dg.SEVERITY_LIGHT          # all ignored by .gitignore
    full = dg.assess_shell("find src -name '*.py' -exec rm {} \\;", repo_env.env).blocking[0]
    assert full.count == 2 and full.severity == dg.SEVERITY_FULL
    assert not dg.assess_shell("find . -name '*.nothing' -delete", repo_env.env).requires_confirmation


def test_preview_branch_push_and_stash(repo_env):
    repo = repo_env.repo
    git(repo, "stash", "-q")
    git(repo, "checkout", "-q", "-b", "feature")
    (repo / "feature.py").write_text("f = 1\n")
    git(repo, "add", "feature.py")
    git(repo, "commit", "-q", "-m", "feature work")
    git(repo, "checkout", "-q", "main")
    branch = dg.assess_shell("git branch -D feature", repo_env.env).blocking[0]
    assert branch.count == 1 and "feature work" in branch.lines[0]
    git(repo, "branch", "-q", "merged")
    assert not dg.assess_shell("git branch -D merged", repo_env.env).requires_confirmation
    stash = dg.assess_shell("git stash clear", repo_env.env).blocking[0]
    assert stash.count == 1
    # Force push: a bare remote with a commit that the local branch does not have
    remote = repo_env.tmp / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-q", "origin", "main")
    (repo / "README.md").write_text("remote change\n")
    git(repo, "commit", "-q", "-am", "commit only on the remote")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    push = dg.assess_shell("git push --force origin main", repo_env.env).blocking[0]
    assert push.kind == "git_push_force" and push.count == 1
    assert any("commit only on the remote" in line for line in push.lines)


def test_preview_truncate_sql_kill(repo_env):
    env = repo_env.env
    assert dg.assess_shell("echo x > notes.txt", env).blocking[0].kind == "truncate"     # untracked, non-empty
    assert not dg.assess_shell("echo x > README.md", env).requires_confirmation          # tracked and clean
    assert not dg.assess_shell("echo x > new_file.txt", env).requires_confirmation       # does not exist
    database = repo_env.repo / "app.db"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE users (id INTEGER)")
        conn.executemany("INSERT INTO users VALUES (?)", [(i,) for i in range(4)])
    sql = dg.assess_shell('sqlite3 app.db "DROP TABLE users"', env).blocking[0]
    assert sql.kind == "sql" and "users: 4 rows" in sql.lines
    python_sql = dg.assess_python("import sqlite3\nc = sqlite3.connect('app.db')\nc.execute('DELETE FROM users')\n", env)
    assert "users: 4 rows" in python_sql.blocking[0].lines
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert not dg.assess_shell(f"kill {child.pid}", env).requires_confirmation       # started by us (CarlEgid)
    finally:
        child.kill()
        child.wait()
    assert dg.assess_shell("kill -9 1", env).blocking[0].kind == "kill"                    # init: not ours
    assert dg.assess_shell("pip uninstall -y requests", env).blocking[0].lines == ["requests"]


# --------------------------------------------------------------------------- #
# Confirmation: always asked, explicit only, refused when nobody can confirm
# --------------------------------------------------------------------------- #

def make_context(services, conversation_id, project_root, emit):
    from engine.tools.framework.base import ToolContext

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit,
                       project_root=project_root)


def run_shell_with(services, repo_env, command, answer, full_access=True, cwd=None):
    """Runs the real run_shell tool through the permission manager; `answer` resolves every dialog."""
    from engine.tools.code.execution import RunShellTool

    events = []
    manager = services.permissions
    manager.set_full_access("chat-g", full_access)

    async def emit(event):
        events.append(event)
        if event.type == "permission_request":
            manager.resolve(event.data["request_id"], answer(event))

    async def scenario():
        context = make_context(services, "chat-g", repo_env.repo, emit)
        tool = RunShellTool()
        arguments = {"command": command, **({"cwd": str(cwd)} if cwd else {})}
        allowed = await manager.request("chat-g", tool.name, arguments, tool.permission_summary(arguments), emit)
        if not allowed:
            return None
        return await tool.run(arguments, context)

    return asyncio.run(scenario()), events


def test_destructive_always_confirmed_even_with_full_access(services, repo_env):
    target = repo_env.tmp / "outside_data"
    (target / "deep").mkdir(parents=True)
    (target / "deep" / "f.txt").write_text("precious")
    # Full access + an automatic "allow once": NOT a confirmation -> refused, nothing deleted
    result, events = run_shell_with(services, repo_env, f"rm -rf {target}", lambda e: ALLOW_ONCE)
    requests = [e for e in events if e.type == "permission_request"]
    assert len(requests) == 1 and requests[0].data["destructive"]["items"][0]["count"] == 3
    assert not result.ok and "never approved automatically" in result.output and target.exists()
    assert events[-1].type == "permission_resolved" and events[-1].data["decision"] == DENY
    # "Always allow" does not stick either
    result, _ = run_shell_with(services, repo_env, f"rm -rf {target}", lambda e: "allow_always")
    assert not result.ok and target.exists()
    # Explicit denial
    result, _ = run_shell_with(services, repo_env, f"rm -rf {target}", lambda e: DENY)
    assert not result.ok and "DENIED this destructive action" in result.output and target.exists()
    # Only the explicit per-action "yes" runs it
    result, events = run_shell_with(services, repo_env, f"rm -rf {target}", lambda e: CONFIRM_DESTRUCTIVE)
    assert result.ok and not target.exists()
    assert [e.data.get("decision") for e in events if e.type == "permission_resolved"] == [CONFIRM_DESTRUCTIVE]


def test_one_dialog_per_call_without_full_access(services, repo_env):
    services.permissions.set_policy("run_shell", "ask")
    # Destructive: the normal dialog is left to the guard -> exactly one (destructive) dialog
    _, events = run_shell_with(services, repo_env, "git reset --hard", lambda e: DENY, full_access=False)
    requests = [e for e in events if e.type == "permission_request"]
    assert len(requests) == 1 and "destructive" in requests[0].data
    assert (repo_env.repo / "src" / "app.py").read_text().startswith("print('v2")         # work kept
    # Looked destructive but is not (a branch switch): the normal dialog is shown instead, once
    result, events = run_shell_with(services, repo_env, "git checkout -b topic", lambda e: ALLOW_ONCE, full_access=False)
    requests = [e for e in events if e.type == "permission_request"]
    assert len(requests) == 1 and "destructive" not in requests[0].data and result.ok
    # Harmless command: the usual dialog, the guard adds nothing
    result, events = run_shell_with(services, repo_env, "ls", lambda e: ALLOW_ONCE, full_access=False)
    assert len([e for e in events if e.type == "permission_request"]) == 1 and result.ok
    # Light confirmation for ignored build output
    result, events = run_shell_with(services, repo_env, "rm -rf build/", lambda e: CONFIRM_DESTRUCTIVE)
    request = next(e for e in events if e.type == "permission_request")
    assert request.data["destructive"]["severity"] == "light" and result.ok and not (repo_env.repo / "build").exists()


def test_run_python_and_shell_session_are_guarded(services, repo_env):
    from engine.tools.code.execution import RunPythonTool
    from engine.tools.code.shell_session import ShellSessionTool

    target = repo_env.tmp / "keep_me"
    target.mkdir()
    (target / "a.txt").write_text("a")
    events = []

    async def emit(event):
        events.append(event)
        if event.type == "permission_request":
            services.permissions.resolve(event.data["request_id"], DENY)

    async def scenario():
        context = make_context(services, "chat-p", repo_env.repo, emit)
        python = await RunPythonTool().run({"code": f"import shutil\nshutil.rmtree({str(target)!r})\n"}, context)
        shell = await ShellSessionTool().run({"action": "run", "command": f"rm -rf {target}"}, context)
        await services.shells.reset("chat-p")
        return python, shell

    python, shell = asyncio.run(scenario())
    assert not python.ok and not shell.ok and target.exists()
    assert len([e for e in events if e.type == "permission_request" and "destructive" in e.data]) == 2


def test_refused_in_non_interactive_contexts():
    """Automations answer allow_once for granted tools, bridges and the API answer deny: never a confirmation."""
    manager = PermissionManager({"run_shell": "auto"})

    def run(answer):
        async def emit(event):
            if event.type == "permission_request":
                manager.resolve(event.data["request_id"], answer)

        return asyncio.run(manager.confirm_destructive("c", "run_shell", {"command": "rm -rf /x"}, "Run",
                                                       {"severity": "full", "items": []}, emit))

    assert run(ALLOW_ONCE) == NOT_CONFIRMABLE                  # scheduler: tool granted to the automation
    assert run("allow_always") == NOT_CONFIRMABLE
    assert run(DENY) == "denied"                               # Telegram / OpenAI-compatible API
    assert run(CONFIRM_DESTRUCTIVE) == "confirmed"


def test_cli_never_auto_approves_destructive_actions():
    sys.path.insert(0, str(PROJECT_ROOT / "integrations" / "cli"))
    from carlegid_cli import turn

    sent = []
    client = SimpleNamespace(resolve_permission=lambda request_id, decision: sent.append(decision))
    event = {"type": "permission_request", "request_id": "r1", "tool": "run_shell", "summary": "Run: rm -rf /data",
             "warning": "careful", "destructive": {"severity": "full", "items": [
                 {"title": "Files and folders that would be deleted: 3 (1 KB)", "lines": ["a", "b"]}]}}

    def printer(**options):
        return turn.TurnPrinter(client, turn.TurnOptions(**options), io.StringIO(), io.StringIO(), turn.TurnResult())

    printer(auto_yes=True).permission(dict(event))                          # --yes: still refused
    printer().permission(dict(event))                                        # no terminal: refused
    printer(prompter=lambda q: "y").permission(dict(event))                  # "y" is not enough
    printer(prompter=lambda q: "yes").permission(dict(event))                # explicit
    assert sent == [DENY, DENY, DENY, CONFIRM_DESTRUCTIVE]


# --------------------------------------------------------------------------- #
# Learning from corrections
# --------------------------------------------------------------------------- #

from engine.memory import correction_learner as cl  # noqa: E402


@pytest.mark.parametrize("text, strong", [
    ("From now on, write code comments in English.", True),
    ("No, not like that: never use tabs for indentation.", True),
    ("Next time run the tests before telling me it works", True),
    ("Stop adding emojis to the commit messages.", True),
    ("D'ora in poi scrivi i commenti in inglese.", True),
    ("Ricordati di usare sempre le f-string.", True),
    ("Non usare mai print per il logging.", True),
    ("No, non così. Usa pathlib invece di os.path", False),   # no durable marker: proposed, not saved (curated)
    ("A partir de ahora responde en español.", True),
    ("Ab jetzt schreib die Kommentare auf Deutsch.", True),
    ("Désormais, utilise toujours des type hints.", True),
    ("从现在开始，代码注释用英文写。", True),
    ("これからは、コメントを英語で書いて。", True),
    ("Remember that I prefer short answers.", False),          # weak: needs the model's judgement
    ("Please undo that change.", False),                       # implicit: undo
    ("Annulla le modifiche che hai fatto.", False),
])
def test_correction_detection(text, strong):
    signal = cl.detect_correction(text)
    assert signal is not None and signal.strong is strong


@pytest.mark.parametrize("text", [
    "Write a function that parses a CSV file.", "Che tempo fa domani a Roma?", "How does git rebase work?",
    "Scrivi uno script che rinomina le foto.", "Is it always true that x > 0?", "",
])
def test_no_correction_in_normal_requests(text):
    signal = cl.detect_correction(text)
    assert signal is None or not signal.strong


def test_heuristic_rule_and_engine_notes():
    assert cl.heuristic_rule("From now on, write code comments in English") == "Write code comments in English."
    assert cl.heuristic_rule("d'ora in poi rispondi in italiano.") == "Rispondi in italiano."
    assert cl.clean_user_text("[Message sent from Telegram: x]\n\nfrom now on be brief") == "from now on be brief"


def fake_vector(text: str) -> list[float]:
    vector = [0.0] * 128
    for word in re.findall(r"\w+", text.lower()):
        vector[zlib.crc32(word.encode()) % 128] += 1.0
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


def offline_embeddings(services):
    async def embed(model, texts):
        return [fake_vector(t) for t in texts]

    services.ollama.embed = embed


def test_feedback_rules_are_merged(services):
    offline_embeddings(services)
    memory = services.long_term_memory

    async def scenario():
        first = await cl.save_feedback(memory, "Always write code comments in English.",
                                       cl.feedback_content("Always write code comments in English."), None, "c1")
        second = await cl.save_feedback(memory, "Write all code comments in English.",
                                        cl.feedback_content("Write all code comments in English.", "asked twice"), None, "c2")
        other = await cl.save_feedback(memory, "Never use tabs for indentation.",
                                       cl.feedback_content("Never use tabs for indentation."), None, "c3")
        return first, second, other

    first, second, other = asyncio.run(scenario())
    assert first.created and not second.created and other.created
    assert second.memory["id"] == first.memory["id"]
    assert second.previous["description"] == "Always write code comments in English."
    feedback = [m for m in memory.list_all(None) if m["type"] == "feedback"]
    assert len(feedback) == 2
    assert second.memory["description"] == "Write all code comments in English."
    assert "Why: asked twice" in second.memory["content"] and cl.LEARNED_MARK in second.memory["content"]


# --------------------------------------------------------------------------- #
# Multi-turn through ChatRunner with a fake model
# --------------------------------------------------------------------------- #

MODEL = "m-test"


def offline_runner(services, learned_json):
    from engine.agents.chat.runner import ChatRunner
    from engine.llm.catalogue.model_registry import ModelInfo

    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192)
    prompts: list[list[dict]] = []
    aux_prompts: list[str] = []

    def chat_stream(model_name, messages, tools=None, think=None, options=None):
        prompts.append(messages)

        async def stream():
            yield {"message": {"content": "Sure."}, "done": True}
        return stream()

    async def chat(model_name, messages, tools=None, think=None, options=None):
        aux_prompts.append(messages[-1]["content"])
        return {"content": json.dumps(learned_json)}

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def select(*args, **kwargs):
        return [services.tools.get("read_file")]

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    async def run_aux(aux_model, job, **kwargs):            # residency: the aux model "fits" (no Ollama here)
        return await job(SimpleNamespace(model=aux_model, options={}, runnable=True))

    services.models.get = get_model
    services.models.list_models = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.ollama.chat_stream = chat_stream
    services.ollama.chat = chat
    services.residency.run_aux = run_aux
    offline_embeddings(services)
    return ChatRunner(services), prompts, aux_prompts


async def drain(stream):
    return [json.loads(sse[6:]) for sse in [s async for s in stream]]


def test_correction_learned_in_one_chat_is_in_the_prompt_of_a_new_chat(services):
    from engine.agents.chat.runner import ChatTurnRequest

    learned = {"durable": True, "rule": "Write code comments in English.",
               "why": "The user corrected the assistant's Italian comments.",
               "how_to_apply": "Every time you write or edit code.", "scope": "user"}
    runner, prompts, aux_prompts = offline_runner(services, learned)

    async def scenario():
        first = await drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=None, message="From now on, comments in English please.", model=MODEL)))
        await asyncio.gather(*list(runner._background), return_exceptions=True)
        chat_a = first[0]["conversation"]["id"]
        # Second message of the SAME chat: the history (with the learned notice) must not break anything
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=chat_a, message="Thanks, now add a docstring.",
                                                                model=MODEL)))
        await asyncio.gather(*list(runner._background), return_exceptions=True)
        prompts.clear()
        new_chat = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=None,
                                                                  message="Write a function that adds two numbers.",
                                                                  model=MODEL)))
        await asyncio.gather(*list(runner._background), return_exceptions=True)
        return first, second, new_chat

    first, second, new_chat = asyncio.run(scenario())
    notices = [e for e in first if e["type"] == "memory_learned"]
    assert len(notices) == 1 and notices[0]["created"] is True and "comments in english" in notices[0]["rule"].lower()
    assert first[-1]["type"] == "done" and second[-1]["type"] == "done" and new_chat[-1]["type"] == "done"
    assert not [e for e in second + new_chat if e["type"] in ("error", "memory_learned")]
    assert len(aux_prompts) == 1 and "From now on, comments in English please." in aux_prompts[0]
    # One feedback memory, rewritten by the model (rule + Why + How to apply), for this user
    (rule,) = [m for m in services.long_term_memory.list_all(None) if m["type"] == "feedback"]
    assert rule["description"] == "Write code comments in English."
    assert "Why: The user corrected" in rule["content"] and "How to apply: Every time" in rule["content"]
    # The FIRST turn of a NEW chat carries the rule in its prompt
    first_call = prompts[0]
    system = "\n".join(m["content"] for m in first_call if isinstance(m.get("content"), str))
    assert "[feedback]" in system and "Write code comments in English." in system


def test_undo_of_a_learned_rule_is_respected(services):
    """The user pressed Undo before the background rewrite: the rule is not saved again."""
    offline_embeddings(services)
    learner = cl.CorrectionLearner(services)
    events, jobs = [], []

    async def emit(event):
        events.append(event)

    async def scenario():
        conversation = services.conversations.create_conversation(user_id=None)
        services.conversations.add_message(conversation["id"], "user", "From now on, answer in one sentence.")
        services.conversations.add_message(conversation["id"], "assistant", "OK.")
        handled = await learner.after_turn(conversation["id"], "From now on, answer in one sentence.", "OK.", emit, None,
                                           None, None, "", jobs.append)
        services.long_term_memory.delete(events[0].data["memory_id"])                 # Undo in the toast
        await learner._apply(_job_of(jobs[0]), {"durable": True, "rule": "Answer in one sentence."})
        return handled

    assert asyncio.run(scenario()) is True
    assert events[0].type == cl.EVENT_TYPE
    assert [m for m in services.long_term_memory.list_all(None) if m["type"] == "feedback"] == []
    for job in jobs:
        job.close()


def _job_of(coroutine):
    return coroutine.cr_frame.f_locals["job"]


def test_implicit_correction_plan_discarded(services):
    offline_embeddings(services)
    learner = cl.CorrectionLearner(services)
    conversation = services.conversations.create_conversation(user_id=None)
    services.conversations.add_message(conversation["id"], "user", "Refactor the parser")
    services.conversations.add_message(conversation["id"], "assistant", "## Goal\n...", attachments=[
        {"id": "p1", "kind": "plan", "name": "plan", "status": "discarded", "text": "1. Rewrite everything"}])
    services.conversations.add_message(conversation["id"], "user", "Just fix the bug in tokenize().")
    services.conversations.add_message(conversation["id"], "assistant", "Fixed.")
    jobs = []

    async def emit(event):
        pass

    handled = asyncio.run(learner.after_turn(conversation["id"], "Just fix the bug in tokenize().", "Fixed.", emit, None,
                                             None, None, "", jobs.append))
    assert handled and _job_of(jobs[0]).signal.kind == "implicit" and "discarded the plan" in _job_of(jobs[0]).signal.reason
    for job in jobs:
        job.close()
