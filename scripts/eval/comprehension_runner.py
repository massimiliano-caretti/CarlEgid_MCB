"""
Live run of the comprehension evaluation (scripts/eval/run_comprehension_eval.py): the throw-away project of a case,
its command checks, and the runner that sends the turns to the engine and records them.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
for _folder in ("bench", "release"):          # run_coding_bench, bench_gate / bench_identity, smoke_live
    sys.path.insert(1, str(Path(__file__).resolve().parents[1] / _folder))
from run_coding_bench import snapshot_files  # noqa: E402
from smoke_live import ChatLedger, Transport, Turn, sweep_ledger  # noqa: E402
from comprehension_cases import public_case  # noqa: E402
from comprehension_grading import permission_decision  # noqa: E402

EVAL_TITLE = "CarlEgid comprehension eval"
FOLDER_PREFIX = "carlegid-comprehension-"
CHECK_TIMEOUT_S = 30
MAX_SAVED_FILE_CHARS = 20000

AUTONOMOUS_NOTE = ("(Unattended task: nobody is available to answer questions while it runs. Make reasonable "
                   "assumptions, state them, and complete the task.)")


def write_project(files: dict[str, str], parent: Path | None = None) -> Path:
    folder = Path(tempfile.mkdtemp(prefix=FOLDER_PREFIX, dir=str(parent) if parent else None))
    for name, content in files.items():
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return folder


def check_argv(command: str, python: str | None = None) -> list[str]:
    """The check command as argv; a leading python / python3 is this interpreter (deterministic, no PATH lookup)."""
    argv = shlex.split(command)
    if argv and argv[0] in ("python", "python3"):
        argv[0] = python or sys.executable
    return argv


def run_check(command: str, folder: Path, timeout: float = CHECK_TIMEOUT_S, python: str | None = None) -> dict:
    """Runs the check command in the folder; {command, exit_code, output, timed_out, seconds}."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "VIRTUAL_ENV"))}
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8", PYTHONPATH=str(folder))
    started = time.monotonic()
    try:
        done = subprocess.run(check_argv(command, python), cwd=folder, env=env, capture_output=True, text=True,
                              timeout=timeout, stdin=subprocess.DEVNULL)
        result = {"exit_code": done.returncode, "output": (done.stdout or "") + (done.stderr or ""), "timed_out": False}
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout or ""
        output = output.decode("utf-8", "replace") if isinstance(output, bytes) else output
        result = {"exit_code": None, "output": output, "timed_out": True}
    except OSError as exc:
        result = {"exit_code": None, "output": f"cannot run: {exc}", "timed_out": False}
    result.update(command=command, seconds=round(time.monotonic() - started, 2))
    result["output"] = result["output"][-MAX_SAVED_FILE_CHARS:]
    return result


def read_files(folder: Path, names: list[str]) -> dict[str, str | None]:
    """Content of the named project files after the turn (None = missing)."""
    contents: dict[str, str | None] = {}
    for name in names:
        path = folder / name
        try:
            contents[name] = path.read_text(encoding="utf-8", errors="replace")[:MAX_SAVED_FILE_CHARS]
        except OSError:
            contents[name] = None
    return contents


class Runner:
    """Runs cases through a live engine (one new chat per case) and records what is needed to grade them."""

    def __init__(self, transport: Transport, model: str | None = None, effort: str = "normal",
                 temporary: bool = True, keep: bool = False, ui_language: str = "case",
                 autonomous_note: bool = True, check_timeout: float = CHECK_TIMEOUT_S, ledger: ChatLedger | None = None):
        self.t = transport
        self.model = model
        self.effort = effort
        self.temporary = temporary
        self.keep = keep
        self.ui_language = ui_language
        self.autonomous_note = autonomous_note
        self.check_timeout = check_timeout
        self.chats: list[str] = []
        self.folders: list[Path] = []
        self.ledger = ledger or ChatLedger()                    # main() passes the ledger on disk

    def message(self, case: dict) -> str:
        if case.get("autonomous") and self.autonomous_note:
            return f"{case['prompt']}\n\n{AUTONOMOUS_NOTE}"
        return case["prompt"]

    def body(self, case: dict, conversation_id: str) -> dict:
        language = case.get("lang") if self.ui_language == "case" else (self.ui_language or None)
        payload = {"conversation_id": conversation_id, "message": self.message(case), "attachment_ids": [],
                   "think": False, "effort": self.effort, "language": language, "computer_access": True,
                   "full_access": False, "plan_mode": False, "regenerate": False, "edit_message_id": None,
                   "temporary": self.temporary, "freeze_memory": True, "self_note": False,
                   # Forward-compatible: the "autonomous" turn mode of the Intent Contract (TODO P8); ignored today
                   "autonomous": bool(case.get("autonomous"))}
        if self.model:
            payload["model"] = self.model
        return payload

    def run_case(self, case: dict) -> dict:
        started = time.monotonic()
        record: dict[str, Any] = {"type": "case", "id": case["id"], "case": public_case(case), "permissions": []}
        folder = write_project(case["project"]) if case.get("project") else None
        if folder:
            self.folders.append(folder)
            record["project_folder"] = str(folder)
            record["snapshot_before"] = snapshot_files(folder)
        try:
            create = {"title": EVAL_TITLE, "temporary": self.temporary, **({"model": self.model} if self.model else {})}
            status, chat = self.t.call("POST", "/api/conversations", create)
            if status != 200 or not isinstance(chat, dict) or not chat.get("id"):
                record.update(http_status=status, events=[], detail=f"create chat: HTTP {status} {chat}")
                return record
            conversation_id = chat["id"]
            self.chats.append(conversation_id)
            if not self.keep:
                self.ledger.add(conversation_id)
            if folder:
                status, body = self.t.call("PATCH", f"/api/conversations/{conversation_id}", {"code_folder": str(folder)})
                if status != 200:
                    record.update(http_status=status, events=[], detail=f"open project folder: HTTP {status} {body}")
                    return record

            def on_event(event: dict) -> None:
                if event.get("type") == "permission_request" and event.get("request_id"):
                    decision, reason = permission_decision(event, folder)
                    self.t.call("POST", f"/api/permissions/{event['request_id']}", {"decision": decision})
                    record["permissions"].append({"tool": event.get("tool"), "decision": decision, "reason": reason})

            status, events, detail = self.t.stream("POST", "/api/chat", self.body(case, conversation_id), on_event)
            turn = Turn(status, events, detail)
            record.update(http_status=status, detail=detail, answer=turn.answer,
                          model=next((e.get("model") for e in events if e.get("type") == "message_start"), self.model),
                          # tokens / thinking / activity are not needed to grade (the answer is saved above)
                          events=[e for e in events if e.get("type") not in ("token", "thinking", "activity")])
            if folder:
                record["snapshot_after"] = snapshot_files(folder)
                if case.get("file_forbid"):
                    record["files_after"] = read_files(folder, list(case["file_forbid"]))
                if case.get("check_command") and status == 200:
                    record["check"] = run_check(case["check_command"], folder, self.check_timeout)
            return record
        finally:
            record["seconds"] = round(time.monotonic() - started, 1)
            self.cleanup()

    def cleanup(self) -> None:
        if not self.keep:
            deleted = set()
            for conversation_id in self.chats:
                status, _ = self.t.call("DELETE", f"/api/conversations/{conversation_id}")
                if status in (200, 404):
                    deleted.add(conversation_id)
            self.ledger.forget(deleted)
            for folder in self.folders:
                shutil.rmtree(folder, ignore_errors=True)
        self.chats.clear()
        self.folders.clear()

    def sweep_leftovers(self) -> int:
        """
        Deletes the (non-temporary) eval chats of an earlier run that was cut short: only the ones this script
        created (by id, from the ledger), never a user's chat with the same title or folder name.
        """
        if self.keep:
            return 0
        return sweep_ledger(self.t, self.ledger)


def preflight(transport: Transport, model: str | None) -> str:
    """Problem text ('' = ready): the engine answers and the model, when given, exists."""
    status, health = transport.call("GET", "/api/health")
    if status != 200:
        return f"engine not reachable or unhealthy: HTTP {status} {health}"
    if model and model != "auto":
        status, models = transport.call("GET", "/api/models")
        if status == 200 and isinstance(models, list) and models and model not in {m.get("name") for m in models}:
            return f"model {model!r} not available on the engine"
    return ""
