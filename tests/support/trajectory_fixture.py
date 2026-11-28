"""
A conversation database with coding turns for the trajectory exporter's tests (scripts/training/export_trajectories.py):
a chat per turn (or a given one), its messages, its run in the task store with the events of a verified edit.
"""

from __future__ import annotations

import time
from pathlib import Path

from engine.agents.runs.task_store import TaskStore
from engine.coding.workspace.checkpoints import CheckpointStore
from engine.storage.conversation_store import ConversationStore
from engine.storage.database import Database

SECRET = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"            # GitHub token shape (built: no literal in the repo)


class Fixture:
    def __init__(self, tmp_path: Path):
        self.data_dir = tmp_path / "data"
        self.data_dir.mkdir()
        self.db = Database(self.data_dir / "chat_history.sqlite3")
        self.chats = ConversationStore(self.db)
        self.tasks = TaskStore(self.db)
        self.checkpoints = CheckpointStore(self.data_dir / "checkpoints")

    def turn(self, *, user_id=None, temporary=False, status="finished", tests_ok=True, verification=None,
             denied=False, coding=True, feedback=None, tool_output="2 passed", request="Fix average() on empty lists",
             answer="Fixed: average() returns 0.0 for an empty list; tests pass.", claims=None, checkpoint=None,
             conversation_id=None, with_tools=True) -> dict:
        chat = self.chats.get_conversation(conversation_id) if conversation_id else \
            self.chats.create_conversation(user_id=user_id, temporary=temporary)
        user = self.chats.add_message(chat["id"], "user", request)
        if with_tools:
            self.chats.add_message(chat["id"], "assistant", "", tool_calls=[
                {"id": "c1", "name": "read_file", "arguments": {"path": "/home/someone/project/stats.py"}}])
            self.chats.add_message(chat["id"], "tool", f"def average(v):\n    return sum(v) / len(v)\n# token {SECRET}",
                                   tool_call_id="c1", tool_name="read_file", tool_ok=True)
            self.chats.add_message(chat["id"], "assistant", "", tool_calls=[
                {"id": "c2", "name": "run_tests", "arguments": {}}])
            self.chats.add_message(chat["id"], "tool", tool_output, tool_call_id="c2", tool_name="run_tests", tool_ok=True)
        final = self.chats.add_message(chat["id"], "assistant", answer)
        if feedback:
            self.chats.set_feedback(final["id"], feedback, None)
        parts = {}
        if verification is not None:
            parts["verification"] = verification
        if claims is not None:
            parts["claims"] = claims
        if checkpoint is not None:
            parts["checkpoint"] = {"id": checkpoint}
        run_id = self.tasks.begin_run(chat["id"], user_id, request_text=request, request_seq=user["seq"],
                                      request_message_id=user["id"], parts=parts)
        events = [{"seq": 0, "kind": "patch", "at": time.time(), "data": {"path": "stats.py"}},
                  {"seq": 1, "kind": "tool", "at": time.time(), "data": {"name": "edit_file", "denied": denied}},
                  {"seq": 2, "kind": "test", "at": time.time(), "data": {"ok": tests_ok}}]
        self.tasks.write(run_id, None, events, {"coding": int(coding), "model": "qwen3:8b", "steps": 3})
        self.tasks.finish(run_id, status)
        return {"chat": chat, "run": run_id}
