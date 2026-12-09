"""
PC-2.2, a worktree per task from the terminal: `--worktree` on ask / run / chat and `/worktree` in `carlegid chat`
(carlegid_cli/session_commands.py) over the engine's routes (engine/coding/workspace/chat_worktree.py); merge and
discard only after "yes" and always with confirm=true.
"""

from __future__ import annotations

from tests.support.cli_session_fakes import FakeClient, cli_session  # first: the CLI's path
from carlegid_cli.app import Repl
from carlegid_cli.session_commands import finish, prepare

ACTIVE = {"active": True, "branch": "carlegid/chat-1", "path": "/data/wt", "source": "/src/app",
          "changes": [{"path": "calc.py", "status": "modified"}, {"path": "test_calc.py", "status": "added"}],
          "change_count": 2}


def test_worktree_flag_starts_the_mode_before_the_first_turn_of_a_new_chat(tmp_path):
    client = FakeClient()
    session, args = cli_session(client, "run", "--project", str(tmp_path), "--worktree", "fix it")
    session.code_folder = str(tmp_path)
    assert prepare(session, args)
    assert session.conversation_id == "new-1"
    assert ("PATCH", "/api/conversations/new-1", {"code_folder": str(tmp_path)}) in client.calls
    assert client.posted("/api/conversations/new-1/worktree") == [{}]
    assert "working in an isolated worktree on branch carlegid/chat-1" in session.err.getvalue()


def test_the_engine_s_refusal_is_printed_and_the_run_stops():
    class NoFolder(FakeClient):
        def post(self, path, body=None):
            if path.endswith("/worktree"):
                from carlegid_cli.client import EngineError
                raise EngineError(400, "Open a code folder in this chat first")
            return super().post(path, body)

    session, args = cli_session(NoFolder(), "ask", "--worktree", "hello")
    assert not prepare(session, args)
    assert "Open a code folder in this chat first" in session.err.getvalue()


def test_the_end_of_the_run_says_the_branch_the_files_and_how_to_merge():
    client = FakeClient(worktree=ACTIVE)
    session, args = cli_session(client, "run", "--resume", "c1", "--worktree", "task")
    finish(session, args)
    text = session.err.getvalue()
    assert "branch carlegid/chat-1" in text and "2 files changed" in text and "modified  calc.py" in text
    assert "carlegid chat --resume c1, then /worktree merge (or /worktree discard)" in text


def test_without_the_flag_the_end_of_the_run_asks_nothing():
    client = FakeClient(worktree=ACTIVE)
    session, args = cli_session(client, "run", "--resume", "c1", "task")
    finish(session, args)
    assert client.calls == [] and session.err.getvalue() == ""


def _repl(client: FakeClient, answers: list[str]):
    session, _ = cli_session(client, "chat", "--chat", "c1")
    replies = iter(answers)
    return Repl(session, input_fn=lambda prompt: next(replies)), session


def test_merge_writes_only_after_yes_and_with_confirm():
    client = FakeClient(worktree=dict(ACTIVE))
    repl, session = _repl(client, ["no", "yes"])
    repl.command("/worktree merge")
    assert client.posted("/worktree/merge") == []
    repl.command("/worktree merge")
    assert client.posted("/worktree/merge") == [{"confirm": True}]
    assert "merged: 1 files written (undo: /rewind 7)" in session.err.getvalue()


def test_discard_asks_too_and_end_of_input_is_a_no():
    client = FakeClient(worktree=dict(ACTIVE))

    def closed(prompt):
        raise EOFError

    session, _ = cli_session(client, "chat", "--chat", "c1")
    Repl(session, input_fn=closed).command("/worktree discard")
    assert client.posted("/worktree/discard") == []
    repl, session = _repl(client, ["yes"])
    repl.command("/worktree discard")
    assert client.posted("/worktree/discard") == [{"confirm": True}]
    assert "the copy is in the trash; the branch is deleted" in session.err.getvalue()


def test_status_and_an_inactive_chat():
    repl, session = _repl(FakeClient(), [])
    repl.command("/worktree")
    assert "not working in a worktree" in session.err.getvalue()
    repl, session = _repl(FakeClient(worktree=dict(ACTIVE)), [])
    repl.command("/worktree status")
    assert "test_calc.py" in session.err.getvalue()
    repl.command("/worktree sideways")
    assert "usage: /worktree [start|status|merge|discard]" in session.err.getvalue()
