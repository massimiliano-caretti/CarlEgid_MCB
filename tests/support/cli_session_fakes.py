"""
A fake engine client for the session commands of the terminal (carlegid_cli/session_commands.py) and of ACP
(carlegid_cli/acp_sessions.py): it answers the engine routes they call from memory and records every call. No HTTP,
no engine: the routes' own checks are tested with the engine (tests of engine/api/routes/chat).
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "integrations" / "cli"))

from carlegid_cli.client import EngineError  # noqa: E402

MESSAGES = [{"id": "m1", "role": "user", "content": "add a test"},
            {"id": "m2", "role": "assistant", "content": "Added tests/test_calc.py."},
            {"id": "m3", "role": "tool", "content": "not replayed"}]


class FakeClient:
    """The engine routes of the session commands, answered from memory; `calls` holds (method, path, body)."""

    def __init__(self, conversation_id: str = "c1", messages: list | None = None, code_folder: str = "",
                 commands: list | None = None, checkpoints: list | None = None, tasks: list | None = None,
                 worktree: dict | None = None, commands_error: bool = False):
        self.calls: list[tuple[str, str, Any]] = []
        self.conversation = {"id": conversation_id, "title": "Tests", "code_folder": code_folder,
                             "messages": list(MESSAGES if messages is None else messages)}
        self.commands = commands or []
        self.commands_error = commands_error
        self.checkpoints = checkpoints or []
        self.tasks = tasks or []
        self.worktree = worktree or {"active": False}
        self.created = 0

    # -- conversations ------------------------------------------------------------

    def create_conversation(self, model: str | None = None, project_id: str | None = None) -> dict:
        self.created += 1
        self.calls.append(("POST", "/api/conversations", {"project_id": project_id}))
        return {"id": f"new-{self.created}", "title": ""}

    def get_conversation(self, conversation_id: str) -> dict:
        self.calls.append(("GET", f"/api/conversations/{conversation_id}", None))
        if conversation_id != self.conversation["id"]:
            raise EngineError(404, "Conversation not found")
        return self.conversation

    def set_code_folder(self, conversation_id: str, folder: str) -> dict:
        self.calls.append(("PATCH", f"/api/conversations/{conversation_id}", {"code_folder": folder}))
        return {}

    def list_projects(self) -> list:
        return []

    def chat_body_fields(self) -> set[str]:
        return {"plan_mode"}

    def stream_chat(self, body: dict, path: str = "/api/chat"):
        self.calls.append(("POST", path, body))
        return iter([{"type": "token", "text": "ok"}, {"type": "done"}])

    # -- the routes ---------------------------------------------------------------

    def get(self, path: str) -> Any:
        self.calls.append(("GET", path, None))
        if path.endswith("/commands"):
            if self.commands_error:
                raise EngineError(404, "Not found")
            return {"commands": self.commands, "warnings": []}
        if path.endswith("/worktree"):
            return self.worktree
        if path.endswith("/checkpoints"):
            return self.checkpoints
        if path.endswith("/background-tasks"):
            return {"tasks": self.tasks}
        raise EngineError(404, f"no route {path}")

    def post(self, path: str, body: Any = None) -> Any:
        self.calls.append(("POST", path, body))
        if path.endswith("/fork"):
            return {"id": "fork-1", "title": "Tests (fork)", "copied": 2}
        if path.endswith("/worktree"):
            self.worktree = {"active": True, "branch": "carlegid/chat-1", "path": "/data/wt", "source": "/src",
                             "changes": [], "change_count": 0}
            return self.worktree
        if path.endswith("/worktree/merge"):
            return {"written": ["calc.py"], "checkpoint_id": 7, "state": {"active": True}}
        if path.endswith("/worktree/discard"):
            return {"branch_kept": False, "state": {"active": False}}
        if path.endswith("/restore"):
            return {"restored": ["calc.py", "test_calc.py"]}
        if path.endswith("/compact"):
            return {"compacted": True, "fallback": False, "model": "m", "folded": 4,
                    "message": "Summarised 4 messages."}
        if path.endswith("/stop"):
            return {"stopped": True, "task": None}
        raise EngineError(404, f"no route {path}")

    def posted(self, suffix: str) -> list:
        return [body for method, path, body in self.calls if method == "POST" and path.endswith(suffix)]


# --------------------------------------------------------------------------- #
# The terminal session and the ACP server around the fake
# --------------------------------------------------------------------------- #

def cli_session(client: FakeClient, *argv: str):
    """A carlegid_cli.app.Session for the command line argv, on the fake client; out / err are StringIO."""
    from carlegid_cli.app import Session
    from carlegid_cli.arguments import build_parser

    args = build_parser().parse_args(list(argv))
    session = Session(client=client, args=args, out=io.StringIO(), err=io.StringIO(), prompter=None)
    return session, args


def acp_server(client: FakeClient):
    """(server, lines): an ACP server on the fake client; `lines()` returns the JSON messages it wrote."""
    from carlegid_cli.acp import AcpServer

    written: list[str] = []
    server = AcpServer(lambda: client, write=written.append, err=io.StringIO())
    return server, lambda: [json.loads(line) for line in written]


def rpc(server, request_id: int, method: str, params: dict) -> None:
    """One request to the ACP server, waited for."""
    server.handle_message({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
    server.join()
