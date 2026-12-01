"""
Fault injection (T40 b): the engine crashes after a coding turn's side effects (a file written, a commit, a push to a
local bare remote), a new engine starts on the same database and "Continue" resumes the turn.

The scripted model of the resumed turn is the worst case: it repeats every action of the interrupted turn, exactly or
spelled differently ("./app.py" for "app.py", git_push without the branch it pushed). The engine must never repeat a
side effect silently: each repeat of an action done before the crash (or running when it happened) asks the user with
the "already done" / "outcome unknown" warning, even with full access, and the user (this test) refuses it; the actions
not done yet run normally. Afterwards:

  - the file was written once (same content, same mtime);
  - the remote has the one commit, received in one push (a post-receive hook counts the pushes);
  - every tool call of the chat has exactly one result and the journal holds nothing to resume.

Crash points: after the write, after the commit, after the push, and in the middle of the push (the remote already
took the commit, the engine never recorded the result: the outcome is unknown). The old engine is "dead": its
database connection is closed before the new one starts, so it writes nothing more.

With agent.resume_equivalent_actions off (only exact repeats recognised, the behaviour before T40) a respelled write
runs again: the last test keeps that measured difference.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

import pytest

from engine.agents.chat.request import ChatTurnRequest
from engine.agents.chat.runner import ChatRunner
from engine.agents.runs import turn_journal as tj
from tests.support.fault_turns import MODEL, messages, offline_turns, wait_until
from tests.unit.agents.runs.test_crash_resume import journal_rows, restart, tool_call_chunk

BRANCH = "feat/sum"
APP = "def add(a, b):\n    return a + b\n"
COMMIT = {"commits": [{"message": "fix(app): return the sum", "files": ["app.py"]}]}
CALLS = [("read_file", {"path": "app.py"}), ("write_file", {"path": "app.py", "content": APP}),
         ("git_commit_changes", COMMIT), ("git_push", {"branch": BRANCH})]
RESPELLED = [("read_file", {"path": "app.py"}), ("write_file", {"path": "./app.py", "content": APP}),
             ("git_commit_changes", COMMIT), ("git_push", {})]
TOOLS = tuple(name for name, _ in CALLS)
DONE, UNKNOWN = "already done before the interruption", "Outcome unknown"
POST_RECEIVE = """#!/bin/sh
cat >/dev/null
echo push >> "{log}"
while [ -e "{hold}" ]; do sleep 0.05; done
"""

# case -> (results recorded before the crash, a call running at the crash, the resumed calls, the dialogs expected:
# {tool: warning}; a push not done yet asks without a warning, as every push)
CASES = {
    "after_write": (2, False, CALLS, {"write_file": DONE, "git_push": None}),
    "after_commit": (3, False, CALLS, {"write_file": DONE, "git_commit_changes": DONE, "git_push": None}),
    "after_push": (4, False, CALLS, {"write_file": DONE, "git_commit_changes": DONE, "git_push": DONE}),
    "during_push": (3, True, CALLS, {"write_file": DONE, "git_commit_changes": DONE, "git_push": UNKNOWN}),
    "after_push_respelled": (4, False, RESPELLED, {"write_file": DONE, "git_commit_changes": DONE, "git_push": DONE}),
    "during_push_respelled": (3, True, RESPELLED, {"write_file": DONE, "git_commit_changes": DONE,
                                                   "git_push": UNKNOWN}),
}


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture()
def repo(tmp_path) -> Path:
    """A project on a work branch, its bare remote counting the pushes it receives (hooks/post-receive)."""
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    work = tmp_path / "proj"
    work.mkdir()
    for args in (("init", "-q", "-b", "main"), ("config", "user.name", "Test"), ("config", "user.email", "t@example.com"),
                 ("config", "commit.gpgsign", "false"), ("remote", "add", "origin", str(remote))):
        git(work, *args)
    (work / "app.py").write_text("def add(a, b):\n    return a - b\n")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "chore: initial commit")
    git(work, "push", "-q", "-u", "origin", "main")
    git(work, "remote", "set-head", "origin", "main")
    git(work, "checkout", "-q", "-b", BRANCH)
    hook = remote / "hooks" / "post-receive"
    hook.write_text(POST_RECEIVE.format(log=tmp_path / "pushes.log", hold=tmp_path / "hold"))
    hook.chmod(0o755)
    return work


def pushes(repo: Path) -> int:
    log = repo.parent / "pushes.log"
    return len(log.read_text().splitlines()) if log.exists() else 0


def remote_commits(repo: Path) -> int:
    """The commits of the work branch on the remote beyond main (0: the branch never arrived)."""
    try:
        return int(git(repo.parent / "remote.git", "rev-list", "--count", f"main..refs/heads/{BRANCH}"))
    except subprocess.CalledProcessError:
        return 0


def offline_coding(services, scripts) -> None:
    """The engine offline with `scripts` as the model, the git tools offered, git on the host (the bare remote)."""
    offline_turns(services, scripts, tools=TOOLS)
    services.settings.agent.sandbox = "off"
    services.settings.integrations["forge"] = {"provider": "github"}


def calls_of(calls) -> list[list[dict]]:
    return [[tool_call_chunk(name, arguments)] for name, arguments in calls]


def turn_request(conversation_id: str, message: str = "Fix add(), commit it and push the branch", **extra):
    return ChatTurnRequest(conversation_id=conversation_id, message=message, model=MODEL, effort="fast",
                           language="en", verification="off", full_access=True, **extra)


async def hang():
    await asyncio.Event().wait()                           # the model "never answers": the engine dies meanwhile


async def first_turn_until(services, stream, results: int, running: bool) -> None:
    """Reads the first turn, approving its dialogs (the push), until `results` results, or the push is running."""
    seen = 0
    while True:
        event = json.loads((await stream.__anext__())[6:])
        if event["type"] == "permission_request":
            services.permissions.resolve(event["request_id"], "allow_once")
        seen += event["type"] == "tool_result"
        if running and event["type"] == "status" and "Pushing" in json.dumps(event):
            return
        if not running and seen == results:
            return


async def resume(services, runner, conversation_id: str) -> tuple[list[dict], dict]:
    """
    "Continue": the user approves every dialog except the ones warning that the action was done already or that its
    outcome is unknown (as anyone reading the warning would). Returns (events, {tool: warning shown or None}).
    """
    events: list[dict] = []
    dialogs: dict[str, str | None] = {}
    async for sse in runner.stream_turn(turn_request(conversation_id, "", resume=True)):
        event = json.loads(sse[6:])
        events.append(event)
        if event["type"] == "permission_request":
            text = json.dumps(event)
            dialogs[event["tool"]] = next((warning for warning in (DONE, UNKNOWN) if warning in text), None)
            services.permissions.resolve(event["request_id"], "deny" if dialogs[event["tool"]] else "allow_once")
    return events, dialogs


def crash_and_resume(services, isolated_settings, repo: Path, results: int, running: bool, resumed):
    """The first turn up to the crash point, a new engine on the same database, then "Continue"."""
    first = calls_of(CALLS[:results + running]) + [[hang]]
    offline_coding(services, first)
    conversation_id = services.conversations.create_conversation(model=MODEL)["id"]
    services.conversations.update_conversation(conversation_id, code_folder=str(repo))
    hold = repo.parent / "hold"
    if running:
        hold.write_text("")                                # the remote takes the push, then its hook waits
    runner = ChatRunner(services)

    async def scenario():
        stream = runner.stream_turn(turn_request(conversation_id))
        await first_turn_until(services, stream, results, running)
        if running:
            assert await asyncio.to_thread(wait_until, lambda: pushes(repo) == 1)
        assert (repo / "app.py").read_text() == APP
        written = (repo / "app.py").stat().st_mtime_ns
        services.database.close()                          # the old engine is "dead": it writes nothing more
        services2, runner2, recovered = restart(isolated_settings)
        try:
            assert [r["conversation_id"] for r in recovered] == [conversation_id]
            assert runner2.journal.interrupted(conversation_id)["reason"] == tj.REASON_CRASH
            offline_coding(services2, calls_of(resumed) + [[{"message": {"content": "Done."}, "done": True}]])
            events, dialogs = await resume(services2, runner2, conversation_id)
            assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"], events[-3:]
            return conversation_id, written, events, dialogs, services2, runner2
        except BaseException:
            services2.database.close()
            raise
        finally:
            for task in list(runner._active.values()):     # the old process's leftovers (test hygiene)
                task.cancel()
            hold.unlink(missing_ok=True)
            await asyncio.sleep(0.2)
            await stream.aclose()

    return asyncio.run(scenario())


@pytest.mark.parametrize("case", list(CASES))
def test_a_resumed_turn_never_repeats_a_side_effect(services, isolated_settings, repo, case):
    results, running, resumed, expected = CASES[case]
    conversation_id, written, events, dialogs, services2, runner2 = crash_and_resume(
        services, isolated_settings, repo, results, running, resumed)
    try:
        assert dialogs == expected                       # every repeat asked, even with full access; the rest ran
        outcomes = {e["name"]: e["ok"] for e in events if e["type"] == "tool_result"}
        assert outcomes["write_file"] is False and outcomes["read_file"] is True
        assert (repo / "app.py").read_text() == APP and (repo / "app.py").stat().st_mtime_ns == written
        assert git(repo, "log", "--format=%s", "main..HEAD").splitlines() == ["fix(app): return the sum"]
        assert git(repo, "status", "--porcelain") == ""
        assert remote_commits(repo) == 1 and pushes(repo) == 1
        rows = messages(services2, conversation_id)
        calls = [call["id"] for m in rows if m["role"] == "assistant" for call in (m.get("tool_calls") or [])]
        answers = [m["tool_call_id"] for m in rows if m["role"] == "tool"]
        assert sorted(calls) == sorted(answers) and len(set(answers)) == len(answers)
        assert runner2.journal.interrupted(conversation_id) is None and journal_rows(services2) == []
    finally:
        services2.database.close()


def test_without_equivalent_actions_a_respelled_write_runs_again(services, isolated_settings, repo):
    """agent.resume_equivalent_actions off (exact repeats only, as before T40): "./app.py" is written a second time."""
    services.settings.agent.resume_equivalent_actions = False         # the settings object the new engine reads too
    conversation_id, written, events, dialogs, services2, runner2 = crash_and_resume(
        services, isolated_settings, repo, 4, False, RESPELLED)
    try:
        assert services2.settings.agent.resume_equivalent_actions is False
        assert "write_file" not in dialogs and dialogs["git_push"] is None      # neither recognised as done
        outcomes = {e["name"]: e["ok"] for e in events if e["type"] == "tool_result"}
        assert outcomes["write_file"] is True
        assert (repo / "app.py").stat().st_mtime_ns != written                  # the side effect ran again
        assert remote_commits(repo) == 1 and pushes(repo) == 1                  # git itself: an up-to-date push
    finally:
        services2.database.close()
