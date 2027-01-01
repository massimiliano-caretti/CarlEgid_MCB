"""
`carlegid project` (integrations/cli/carlegid_cli/project.py, PC-7.1) on a fake engine client: the same project and
task ids as the web board (the routes are tested in tests/unit/api/routes/chat/test_agent_projects_routes.py):
new with the user's plan and the ceiling, a short id, the board as text, run --wait following the tasks, stop of one
worker, reopen with a note, and apply that asks before writing.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "integrations" / "cli"))

from carlegid_cli import project  # noqa: E402
from carlegid_cli.app import main  # noqa: E402
from carlegid_cli.client import EngineError  # noqa: E402

PID = "3f2a9c0011223344"


def view(status="planned", running=False, tasks=None, integration=None):
    return {"id": PID, "title": "Strict parser", "goal": "Make the parser strict", "status": status, "note": "",
            "running": running, "counts": {"done": 1}, "total": 2,
            "budget": {"seconds": {"limit": 900, "used": 12.4, "left": 887}, "tokens": {"limit": 0, "used": 3100},
                       "attempts": {"limit": 0, "used": 2}},
            "integration": integration or {"status": "none"},
            "tasks": tasks or [
                {"id": "fix", "role": "implementer", "status": "done", "title": "Fix it", "files": ["src/"],
                 "assignee": "coder · fix-1", "note": "", "result": {"evidence": [{"kind": "test", "text": "ok"}]}},
                {"id": "test", "role": "tester", "status": "blocked", "title": "Test it", "files": [],
                 "assignee": "", "note": "which fixture?", "result": None}],
            "decisions": [{"at": "2026-12-10T10:15:00+00:00", "who": "tester", "kind": "blocked",
                           "text": "test is blocked", "why": "which fixture?"}]}


class FakeEngine:
    def __init__(self, views=None):
        self.calls: list[tuple[str, str, object]] = []
        self.views = list(views or [view()])

    def get(self, path):
        self.calls.append(("GET", path, None))
        if path == project.ROUTE:
            return {"projects": [{**view(), "id": PID}]}
        if path.endswith("/patch"):
            return {"integration": {"status": "ready"}, "diff": "+strict = True"}
        return self.views.pop(0) if len(self.views) > 1 else self.views[0]

    def post(self, path, body=None):
        self.calls.append(("POST", path, body))
        if path.endswith("/apply"):
            return {"written": ["src/parser.py"], "project": view("done")}
        if path.endswith("/stop") and "/tasks/nope/" in path:
            raise EngineError(409, "That task is not running")
        return view()


def run(engine, *argv, stdin=""):
    from carlegid_cli.arguments import build_parser

    out, err = io.StringIO(), io.StringIO()
    code = project.cmd_project(engine, build_parser().parse_args(["project", *argv]), out, err, io.StringIO(stdin))
    return code, out.getvalue(), err.getvalue()


def test_new_sends_the_goal_plan_ceiling_and_budget(tmp_path):
    plan = tmp_path / "plan.yaml"
    plan.write_text("- {id: fix, title: Fix it, role: implementer, files: [src/]}\n", encoding="utf-8")
    engine = FakeEngine()
    code, out, _ = run(engine, "new", "Make the parser strict", "--folder", str(tmp_path), "--plan", str(plan),
                       "--tools", "read_*, run_tests", "--budget-tokens", "50000", "--run")
    assert code == 0 and "Strict parser" in out
    method, path, body = engine.calls[0]
    assert (method, path) == ("POST", project.ROUTE) and body["run"] is True
    assert body["plan"] == [{"id": "fix", "title": "Fix it", "role": "implementer", "files": ["src/"]}]
    assert body["permissions"] == {"mode": "isolated", "tools": ["read_*", "run_tests"]}
    assert body["budget"]["tokens"] == 50000 and body["folder"] == str(tmp_path.resolve())
    run(engine, "new", "Keep it here", "--no-network", "--local-only")
    assert engine.calls[-1][2]["permissions"] == {"mode": "isolated", "tools": [], "network": "off",
                                                  "remote_model": "off"}          # PC-8 A5: the two rules


def test_show_renders_the_board_as_text_from_a_short_id():
    code, out, _ = run(FakeEngine(), "show", "3f2a", "--diff")
    assert code == 0
    assert "✓ fix" in out and "! test" in out and "which fixture?" in out and "1 evidence" in out
    assert "12/900 s" in out and "3100 tokens" in out and "tester: test is blocked" in out
    assert "+strict = True" in out


def test_show_names_the_fixed_base_every_worker_starts_from():
    shown = project.render({**view(), "base": "commit 1a2b3c4d5e + 2 local change(s) (app.py, new.txt)"})
    assert "  base: commit 1a2b3c4d5e + 2 local change(s) (app.py, new.txt)" in shown.splitlines()
    assert "base:" not in project.render(view())


def test_show_names_the_checks_to_run_again_once_they_no_longer_hold():
    stale = {**view(integration={"status": "applied", "file_count": 1}),
             "proof": {"state": "stale", "why": "files changed in the folder after the checks ran on them",
                       "changed": ["calc.py"], "rerun": ["combined change (pytest -q)"]}}
    lines = project.render(stale).splitlines()
    assert "    checks no longer hold: files changed in the folder after the checks ran on them (calc.py)" in lines
    assert "      run again: combined change (pytest -q)" in lines


def test_run_wait_follows_the_tasks_until_the_project_ends(monkeypatch):
    monkeypatch.setattr(project, "WAIT_EVERY_S", 0)
    running = view("running", True, [{"id": "fix", "role": "implementer", "status": "running", "title": "Fix",
                                      "files": [], "assignee": "coder · fix-1", "note": "", "result": None}])
    done = view("done", False, [{"id": "fix", "role": "implementer", "status": "done", "title": "Fix",
                                 "files": [], "assignee": "", "note": "", "result": None}])
    engine = FakeEngine([running, done])
    code, out, _ = run(engine, "run", PID, "--wait")
    assert code == 0 and "▶ fix running" in out and "✓ fix done" in out
    engine = FakeEngine([view("blocked")])
    assert run(engine, "run", PID, "--wait")[0] == 1


def test_stop_one_worker_reopen_and_errors():
    engine = FakeEngine()
    assert run(engine, "stop", PID, "--task", "fix")[0] == 0
    assert engine.calls[-1][1] == f"{project.ROUTE}/{PID}/tasks/fix/stop"
    assert run(engine, "reopen", PID, "test", "--note", "use the tmp fixture")[0] == 0
    assert engine.calls[-1][2] == {"note": "use the tmp fixture"}
    code, _, err = run(engine, "stop", PID, "--task", "nope")
    assert code == 1 and "not running" in err
    code, _, err = run(engine, "show", "zz")
    assert code == 1 and "no project zz" in err


def test_apply_asks_first_and_writes_only_on_yes():
    verified = {"status": "ready", "files": [{"path": "src/parser.py"}],
                "checks": {"state": "verified", "why": "4 passed on the combined change",
                           "runs": [{"what": "combined change", "ran": True, "passed": 4, "failed": 0, "errors": 0}]}}
    engine = FakeEngine([view("done", integration=verified)])
    code, _, err = run(engine, "apply", PID, stdin="n\n")
    assert code == 1 and "src/parser.py" in err and not [c for c in engine.calls if c[1].endswith("/apply")]
    assert "NOT verified" not in err
    code, out, _ = run(engine, "apply", PID, stdin="y\n")
    assert code == 0 and "src/parser.py" in out
    assert engine.calls[-1] == ("POST", f"{project.ROUTE}/{PID}/apply", {"confirm": True, "unverified": False})
    assert json.loads(run(engine, "apply", PID, "--yes", "--json")[1])["written"] == ["src/parser.py"]
    shown = run(engine, "show", PID)[1]
    assert "checks: VERIFIED — 4 passed" in shown and "combined change: 4 passed, 0 failing" in shown


def test_an_unverified_patch_is_applied_only_when_said_explicitly():
    unverified = {"status": "ready", "files": [{"path": "src/parser.py"}],
                  "checks": {"state": "unverified", "why": "the checks timed out: nothing is proven"}}
    engine = FakeEngine([view("done", integration=unverified)])
    code, _, err = run(engine, "apply", PID, "--yes")
    assert code == 1 and "--unverified" in err and not [c for c in engine.calls if c[1].endswith("/apply")]
    code, _, err = run(engine, "apply", PID, stdin="y\n")
    assert code == 0 and "NOT verified" in err and "timed out" in err
    assert engine.calls[-1][2] == {"confirm": True, "unverified": True}
    assert run(engine, "apply", PID, "--yes", "--unverified")[0] == 0
    assert f"apply {PID[:8]} --unverified" in run(engine, "show", PID)[1]
    assert run(engine, "check", PID)[0] == 0 and engine.calls[-1][1] == f"{project.ROUTE}/{PID}/checks"


def test_the_command_line_reaches_the_project_command(monkeypatch):
    seen = {}
    monkeypatch.setattr(project, "cmd_project", lambda client, args, out, err, stdin: seen.setdefault("a", args) and 0)
    assert main(["project", "list", "--engine", "http://127.0.0.1:9"], stdout=io.StringIO(),
                stderr=io.StringIO()) == 0
    assert seen["a"].action == "list"


def test_acp_and_the_terminal_chat_answer_slash_board_with_the_same_ids():
    from carlegid_cli import acp_sessions

    class Server:
        def __init__(self):
            self.client, self.sent = FakeEngine(), []

        def update(self, session, update):
            self.sent.append(update["content"]["text"])

    server = Server()
    assert acp_sessions.builtin(server, object(), "/board")
    assert server.sent[-1].startswith(PID[:8]) and "Strict parser" in server.sent[-1]
    assert acp_sessions.builtin(server, object(), "/board 3f2a")
    assert "! test" in server.sent[-1] and "which fixture?" in server.sent[-1]
    assert acp_sessions.builtin(server, object(), "/board nope") and server.sent[-1].startswith("No project")
    assert not acp_sessions.builtin(server, object(), "/boards")

    from carlegid_cli.session_commands import HELP, SessionCommands

    class Session:
        def __init__(self):
            self.client, self.lines = FakeEngine(), []

        def info(self, text, colour=""):
            self.lines.append(text)

    session = Session()
    commands = SessionCommands(session, ask=lambda question: "n")
    assert commands.handles("board") and commands.handles("agents-board") and "/agents-board [id]" in HELP
    commands.run("board", " 3f2a ")
    assert "! test" in "\n".join(session.lines) and "which fixture?" in "\n".join(session.lines)


class SkillEngine(FakeEngine):
    """The chat has a skill named "board" of its own."""

    def get(self, path):
        if path.endswith("/commands"):
            self.calls.append(("GET", path, None))
            return {"commands": [{"name": "board", "kind": "skill", "description": "Our kanban board"}]}
        return super().get(path)


def test_a_chat_skill_named_board_wins_and_the_projects_stay_at_agents_board():
    from carlegid_cli import acp_sessions

    class Server:
        def __init__(self, client):
            self.client, self.sent = client, []

        def update(self, session, update):
            self.sent.append(update["content"]["text"])

        def log(self, text):
            pass

    session = type("Session", (), {"session_id": "c1"})()
    plain, skilled = Server(FakeEngine()), Server(SkillEngine())
    names = [item["name"] for item in acp_sessions.available_commands(skilled, "c1")]
    assert names == ["board", "agents-board", "compact"]                 # the skill's own entry, then the projects
    assert acp_sessions.available_commands(skilled, "c1")[0]["description"] == "Our kanban board"
    assert not acp_sessions.builtin(skilled, session, "/board sprint 4"), "the skill was shadowed"
    assert acp_sessions.builtin(skilled, session, "/agents-board") and skilled.sent[-1].startswith(PID[:8])
    assert [item["name"] for item in acp_sessions.available_commands(plain, "c1")] == [
        "agents-board", "board", "compact"]
    assert acp_sessions.builtin(plain, session, "/board") and plain.sent[-1].startswith(PID[:8])

    from carlegid_cli.session_commands import SessionCommands

    class Chat:
        def __init__(self, client):
            self.client, self.lines, self.sent, self.conversation_id = client, [], [], "c1"

        def info(self, text, colour=""):
            self.lines.append(text)

        def ensure_conversation(self):
            return self.conversation_id

        def send(self, line):
            self.sent.append(line)

    chat = Chat(SkillEngine())
    SessionCommands(chat, ask=lambda question: "n").run("board", "sprint 4")
    assert chat.sent == ["/board sprint 4"] and not chat.lines
    SessionCommands(chat, ask=lambda question: "n").run("agents-board", "")
    assert chat.lines and chat.lines[0].startswith(PID[:8])


def test_reopen_rebase_asks_the_engine_to_rebase_and_show_names_the_action():
    engine = FakeEngine([view("done", integration={"status": "conflict", "file_count": 0,
                                                   "conflicts": ["a.py: changed by fix and test"],
                                                   "clashes": [{"path": "a.py", "earlier": "fix", "later": "test"}]})])
    code, out, _ = run(engine, "show", "3f2a")
    assert code == 0 and f"carlegid project reopen {PID[:8]} test --rebase" in out
    code, _, _ = run(engine, "reopen", "3f2a", "test", "--rebase", "--note", "keep fix's line")
    assert code == 0 and engine.calls[-1] == ("POST", f"{project.ROUTE}/{PID}/tasks/test/rebase",
                                              {"note": "keep fix's line"})
