"""
Real-shaped records of past turns for the self-diagnosis tests (engine/agents/runs/diagnosis, diagnose_turn): a chat
database with turns at chosen times (transcript, task-store run with its events, step notes), an engine log rendered
from tests/fixtures/self_diagnosis/engine.log.tmpl on those times, work files of a 3D job and trace files. Temp
folders only, never the live data/.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from engine.agents.runs.diagnosis.digest import Sources
from engine.agents.runs.task_store import TaskStore
from engine.storage.conversation_store import ConversationStore
from engine.storage.database import Database

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "self_diagnosis"
SECRET = "ghp_" + "Zx9Yw8Vu7Ts6Rq5Po4Nm3Lk2Ji1Hg0Fe9Dc8Ba7"      # GitHub token shape (built: no literal in the repo)


def noon_yesterday() -> float:
    """A base time far from midnight (the log keeps only a clock)."""
    today = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
    return today.timestamp() - 86400


def iso(moment: float) -> str:
    return datetime.fromtimestamp(moment, timezone.utc).isoformat(timespec="seconds")


class DiagnosisFixture:
    def __init__(self, tmp_path: Path):
        self.root = tmp_path
        self.data_dir = tmp_path / "data"
        (self.data_dir / "logs").mkdir(parents=True)
        self.db = Database(self.data_dir / "chat_history.sqlite3")
        self.chats = ConversationStore(self.db)
        self.tasks = TaskStore(self.db)
        self.workspaces = tmp_path / "workspaces"
        self.log_path = self.data_dir / "logs" / "engine.log"
        self.settings = SimpleNamespace(paths=SimpleNamespace(data_dir=str(self.data_dir),
                                                              workspace_dir=str(self.workspaces)))

    def chat(self, title: str = "Cavallo 3D", user_id: str | None = None) -> dict:
        chat = self.chats.create_conversation(user_id=user_id)
        self.chats.update_conversation(chat["id"], title=title)
        return self.chats.get_conversation(chat["id"])

    def _at(self, message: dict, moment: float) -> None:
        with self.db.transaction() as conn:
            conn.execute("UPDATE messages SET created_at = ? WHERE id = ?", (iso(moment), message["id"]))

    def turn(self, chat_id: str, request: str, calls: list[dict], answer: str, *, at: float, seconds: float = 60,
             model: str = "qwen3.5:9b", events: list[dict] | None = None, model_calls: list[dict] | None = None,
             status: str = "finished", notes: list[str] | None = None, store: bool = True) -> dict:
        """
        A turn: the request at `at`, each call {"name", "arguments", "output", "ok", "attachments", "denied",
        "duration_s"} as an assistant message and its result, the answer `seconds` later; its run in the task store.
        """
        user = self.chats.add_message(chat_id, "user", request)
        self._at(user, at)
        step = seconds / (len(calls) + 1)
        written: list[dict] = []
        for number, call in enumerate(calls, 1):
            call_id = f"call-{user['id'][:6]}-{number}"
            assistant = self.chats.add_message(chat_id, "assistant", "", tool_calls=[
                {"id": call_id, "name": call["name"], "arguments": call.get("arguments", {})}], model=model)
            result = self.chats.add_message(chat_id, "tool", call.get("output", ""), tool_call_id=call_id,
                                            tool_name=call["name"], tool_ok=call.get("ok", True),
                                            attachments=call.get("attachments"))
            self._at(assistant, at + number * step - 1)
            self._at(result, at + number * step)
            written.append({"call_id": call_id, **call, "result_id": result["id"]})
        final = self.chats.add_message(chat_id, "assistant", answer, model=model)
        self._at(final, at + seconds)
        for note in notes or []:
            with self.db.transaction() as conn:
                conn.execute("INSERT INTO step_notes (conversation_id, after_message_id, note, created_at) "
                             "VALUES (?, ?, ?, ?)", (chat_id, written[-1]["result_id"] if written else user["id"],
                                                     note, iso(at)))
        if not store:
            return {"user": user, "calls": written}
        run_id = self.tasks.begin_run(chat_id, None, request_text=request, request_seq=user["seq"],
                                      request_message_id=user["id"], model=model)
        rows, seq = [], 0
        for call in model_calls or [{"model": model, "prompt_tokens": 3000, "eval_tokens": 200, "duration_s": 4.0,
                                     "num_ctx": 16384, "done_reason": "stop"}]:
            rows.append({"seq": seq, "kind": "model_call", "at": at + 1, "data": call})
            seq += 1
        for call in written:
            rows.append({"seq": seq, "kind": "tool", "at": at + 2, "data": {
                "name": call["name"], "call_id": call["call_id"], "duration_s": call.get("duration_s", 1.5),
                "ok": call.get("ok", True), "denied": call.get("denied", False)}})
            seq += 1
        for event in events or []:
            rows.append({"seq": seq, "kind": event.get("kind", "decision"), "at": at + 3, "data": event["data"]})
            seq += 1
        self.tasks.write(run_id, None, rows, {"model": model, "steps": len(calls) + 1})
        self.tasks.finish(run_id, status)
        with self.db.transaction() as conn:
            conn.execute("UPDATE task_runs SET started_at = ?, ended_at = ? WHERE id = ?",
                         (iso(at), iso(at + seconds), run_id))
        return {"user": user, "calls": written, "run": run_id}

    def log(self, chat_id: str, base: float, other_chat: str = "zzzzzzzz") -> Path:
        """engine.log from the template, its clock times from `base`, its last change at the last line's time."""
        lines, last = [], base
        for raw in (FIXTURES / "engine.log.tmpl").read_text(encoding="utf-8").splitlines():
            if raw.startswith("{+"):
                offset = int(raw[2:raw.index("}")])
                last = base + offset
                raw = time.strftime("%H:%M:%S", time.localtime(last)) + raw[raw.index("}") + 1:]
            lines.append(raw.replace("{chat8}", chat_id[:8]).replace("{other8}", other_chat[:8]))
        self.log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.utime(self.log_path, (last, last))
        return self.log_path

    def workspace(self, chat_id: str) -> Path:
        return self.workspaces / chat_id

    def work_file(self, chat_id: str, relative: str, fixture: str, moment: float) -> Path:
        target = self.workspace(chat_id) / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(FIXTURES / fixture, target)
        os.utime(target, (moment, moment))
        return target

    def made_file(self, chat_id: str, name: str, size: int = 2048) -> dict:
        path = self.workspace(chat_id) / "outputs" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\0" * size)
        kind = "video" if name.endswith(".mp4") else "image" if name.endswith(".png") else "file"
        return {"id": name, "name": name, "path": str(path), "kind": kind, "mime": f"{kind}/x"}

    def trace(self, chat_id: str, moment: float) -> Path:
        folder = self.data_dir / "traces" / chat_id
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(moment))}_abcdef.jsonl"
        text = (FIXTURES / "trace.jsonl.tmpl").read_text(encoding="utf-8")
        for key, value in (("{t0}", moment), ("{t1}", moment + 1), ("{t2}", moment + 2)):
            text = text.replace(key, json.dumps(value))
        path.write_text(text, encoding="utf-8")
        return path

    def sources(self, tool_lookup=None, measure=None, task_store=True) -> Sources:
        return Sources(conversations=self.chats, settings=self.settings, database=self.db,
                       task_store=self.tasks if task_store else None, tool_lookup=tool_lookup,
                       measure=measure or (lambda path: None), log_path=self.log_path,
                       workspace_of=self.workspace)
