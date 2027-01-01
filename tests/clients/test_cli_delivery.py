"""
PC-8.13 in the terminal: `carlegid delivery` (show / recheck / undo of a coding turn, from the Run view's "delivery")
and `carlegid project show --hunks / apply --hunks / undo` on a fake engine client (the routes are tested in
tests/unit/api/routes/chat/test_agent_projects_delivery_routes.py). Nothing is undone or run without a "y" or --yes;
part of a patch is applied only as unverified.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "integrations" / "cli"))

from carlegid_cli import delivery, project  # noqa: E402
from carlegid_cli.arguments import build_parser  # noqa: E402
from tests.clients.test_cli_project import PID, view  # noqa: E402

DELIVERY = {"kind": "turn", "id": "run-2", "conversation_id": "chat-1", "status": "applied", "state": "stale",
            "why": "the files changed after the checks ran", "changed": [], "rerun": ["pytest -q"],
            "files": [{"path": "calc.py", "status": "modified"}], "hunks": False, "partial": {},
            "recheck": {"kind": "environment", "id": "env-1"}, "undo": {"checkpoint": 5}}


class FakeEngine:
    def __init__(self, found=None):
        self.calls: list[tuple] = []
        self.delivery = found if found is not None else DELIVERY

    def get(self, path):
        self.calls.append(("GET", path))
        if path == "/api/runs/chat-1":
            return [{"id": "run-1"}, {"id": "run-2"}]
        return {"run": {"id": "run-2", "request": "fix add"}, "delivery": self.delivery}

    def post(self, path, body=None):
        self.calls.append(("POST", path, body))
        if path.endswith("/undo"):
            return {"restored": ["/w/calc.py"]}
        return {"ok": True, "results": [{"command": "pytest -q", "exit_code": 0}]}


def run(engine, *argv, stdin=""):
    out, err = io.StringIO(), io.StringIO()
    args = build_parser().parse_args(["delivery", *argv])
    return delivery.cmd_delivery(engine, args, out, err, io.StringIO(stdin)), out.getvalue(), err.getvalue()


def test_show_prints_the_delivery_of_the_last_turn():
    engine = FakeEngine()
    code, out, _ = run(engine, "--chat", "chat-1")
    assert code == 0 and engine.calls[-1] == ("GET", "/api/runs/chat-1/run/run-2")
    assert "The files changed after the checks: run them again before relying on them" in out
    assert "    pytest -q" in out and "Undo puts the files back from restore point #5" in out
    assert "M calc.py" in out and "carlegid delivery undo --chat chat-1" in out
    assert json.loads(run(engine, "show", "--chat", "chat-1", "--json")[1]) == DELIVERY


def test_undo_and_recheck_ask_first():
    engine = FakeEngine()
    code, _, err = run(engine, "undo", "--chat", "chat-1", stdin="n\n")
    assert code == 1 and "Nothing undone" in err and not [c for c in engine.calls if c[0] == "POST"]
    code, out, _ = run(engine, "undo", "--chat", "chat-1", stdin="y\n")
    assert code == 0 and engine.calls[-1] == ("POST", "/api/editor/changes/chat-1/undo", {"checkpoint": 5})
    assert "Restored: /w/calc.py" in out
    code, out, _ = run(engine, "recheck", "--chat", "chat-1", "--yes")
    assert code == 0 and engine.calls[-1] == ("POST", "/api/chat/chat-1/environment-records/env-1/rerun",
                                              {"confirm": True})
    assert "Passed again in the same environment" in out
    bare = FakeEngine({**DELIVERY, "undo": {"checkpoint": None}, "recheck": {"kind": "", "id": ""}})
    assert run(bare, "undo", "--chat", "chat-1", "--yes")[0] == 1
    assert "ask CarlEgid" in run(bare, "recheck", "--chat", "chat-1", "--yes")[2]


FILES = [{"path": "src/parser.py", "status": "modified", "hunks": [
    {"id": "aaaa1111", "old_start": 3, "old_lines": 1, "new_start": 3, "new_lines": 1, "removed": ["x = 1\n"],
     "added": ["x = 2\n"]},
    {"id": "bbbb2222", "old_start": 9, "old_lines": 0, "new_start": 9, "new_lines": 1, "removed": [],
     "added": ["strict = True\n"]}]}]


class ProjectEngine:
    def __init__(self, integration):
        self.calls: list[tuple] = []
        self.integration = integration

    def get(self, path):
        self.calls.append(("GET", path, None))
        if path == project.ROUTE:
            return {"projects": [{**view(), "id": PID}]}
        if path.endswith("/patch"):
            return {"integration": self.integration, "diff": "", "files": FILES}
        return view("done", integration=self.integration)

    def post(self, path, body=None):
        self.calls.append(("POST", path, body))
        if path.endswith("/undo"):
            return {"restored": ["src/parser.py"], "project": view("done")}
        return {"written": ["src/parser.py"], "project": view("done")}


def run_project(engine, *argv, stdin=""):
    out, err = io.StringIO(), io.StringIO()
    args = build_parser().parse_args(["project", *argv])
    return project.cmd_project(engine, args, out, err, io.StringIO(stdin)), out.getvalue(), err.getvalue()


def test_project_hunks_apply_only_part_as_unverified_and_undo():
    verified = {"status": "ready", "files": [{"path": "src/parser.py"}], "checks": {"state": "verified"}}
    engine = ProjectEngine(verified)
    shown = run_project(engine, "show", PID, "--hunks")[1]
    assert "[aaaa1111] @@ -3,1 +3,1 @@" in shown and "    +strict = True" in shown
    assert "only some hunks: carlegid project show" in shown
    code, _, err = run_project(engine, "apply", PID, "--hunks", "aaaa1111", "--yes")
    assert code == 1 and "NOT verified" in err and not [c for c in engine.calls if c[1].endswith("/apply")]
    code, _, _ = run_project(engine, "apply", PID, "--hunks", "aaaa1111", "--yes", "--unverified")
    assert code == 0 and engine.calls[-1][2] == {"confirm": True, "hunks": {"src/parser.py": ["aaaa1111"]},
                                                 "unverified": True}
    code, _, _ = run_project(engine, "apply", PID, "--hunks", "aaaa1111,bbbb2222", "--yes")
    assert code == 0 and engine.calls[-1][2]["unverified"] is False, "every hunk of a verified patch is verified"
    assert run_project(engine, "apply", PID, "--hunks", "nope", "--yes")[0] == 1
    applied = {"status": "applied", "checkpoint": 12, "written": ["src/parser.py"],
               "partial": {"hunks": 1, "of": 2, "files": ["src/parser.py"]}}
    engine = ProjectEngine(applied)
    shown = run_project(engine, "show", PID)[1]
    assert "applied in part: 1 of 2 hunks (unverified)" in shown and f"undo: carlegid project undo {PID[:8]}" in shown
    code, _, err = run_project(engine, "undo", PID, stdin="n\n")
    assert code == 1 and "Nothing undone" in err and "#12" in err
    code, out, _ = run_project(engine, "undo", PID, "--yes")
    assert code == 0 and engine.calls[-1] == ("POST", f"{project.ROUTE}/{PID}/undo", {"confirm": True})
    assert "Restored: src/parser.py" in out
