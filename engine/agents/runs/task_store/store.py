"""TaskStore: the durable task state and the run records of the chats."""

from __future__ import annotations

import json
from typing import Any

from engine.core.ids import new_id, utc_now_iso

from engine.agents.runs.task_store.common import (
    CRASH,
    IMPORTED,
    MAX_EVENTS_PER_RUN,
    MAX_RUNS_PER_CHAT,
    RESUMABLE,
    RUNNING,
    SCHEMA,
    STATE_FORMAT,
    STATE_VERSION,
    TRACE_MODES,
    _dumps,
    logger,
)
from engine.core.service_views import Scheduling


# --------------------------------------------------------------------------- #
# Store
# --------------------------------------------------------------------------- #

class TaskStore:
    def __init__(self, database):
        self._db = database
        self._generation: Any = object()
        self._ensure()

    def _ensure(self) -> None:
        """Tables created once (and again after a restore of the database replaced its content)."""
        generation = getattr(self._db, "generation", 0)
        if generation == self._generation:
            return
        with self._db.transaction() as conn:
            for statement in SCHEMA:
                conn.execute(statement)
        self._generation = generation

    # ------------------------------------------------------------------ runs
    def begin_run(self, conversation_id: str, user_id: str | None, *, request_text: str = "",
                  request_seq: int | None = None, request_message_id: str | None = None, options: dict | None = None,
                  model: str | None = None, resumed_from: str | None = None, status: str = RUNNING,
                  parts: dict | None = None) -> str:
        self._ensure()
        run_id = new_id()
        now = utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT INTO task_runs (id, conversation_id, user_id, request_message_id, request_seq, request_text,
                                          options, status, model, resumed_from, started_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (run_id, conversation_id, user_id, request_message_id, request_seq, request_text or "",
                 _dumps(options or {}), status, model, resumed_from, now, now))
            for part, data in (parts or {}).items():
                conn.execute("INSERT OR REPLACE INTO task_state (run_id, part, data, updated_at) VALUES (?, ?, ?, ?)",
                             (run_id, part, _dumps(data), now))
            old = conn.execute("SELECT id FROM task_runs WHERE conversation_id = ? ORDER BY started_at DESC, rowid DESC "
                               "LIMIT -1 OFFSET ?", (conversation_id, MAX_RUNS_PER_CHAT)).fetchall()
            for row in old:
                self._delete_run(conn, row[0])
        return run_id

    @staticmethod
    def _delete_run(conn, run_id: str) -> None:
        conn.execute("DELETE FROM task_events WHERE run_id = ?", (run_id,))
        conn.execute("DELETE FROM task_state WHERE run_id = ?", (run_id,))
        conn.execute("DELETE FROM task_runs WHERE id = ?", (run_id,))

    def write(self, run_id: str, parts: dict | None = None, events: list[dict] | None = None,
              meta: dict | None = None) -> None:
        """Changed parts + new events + run fields, in ONE transaction."""
        self._ensure()
        now = utc_now_iso()
        with self._db.transaction() as conn:
            for part, data in (parts or {}).items():
                if data is None:
                    conn.execute("DELETE FROM task_state WHERE run_id = ? AND part = ?", (run_id, part))
                else:
                    conn.execute("INSERT OR REPLACE INTO task_state (run_id, part, data, updated_at) VALUES (?, ?, ?, ?)",
                                 (run_id, part, _dumps(data), now))
            for event in events or []:
                if event["seq"] >= MAX_EVENTS_PER_RUN and event["kind"] != "stop":
                    continue
                conn.execute("INSERT OR REPLACE INTO task_events (run_id, seq, kind, at, step, data) VALUES (?, ?, ?, ?, ?, ?)",
                             (run_id, event["seq"], event["kind"], event["at"], event.get("step", 0),
                              _dumps(event.get("data") or {})))
            fields = {key: value for key, value in (meta or {}).items()
                      if key in ("status", "stop_detail", "model", "coding", "steps", "trace_files", "ended_at", "options")}
            fields["updated_at"] = now
            for key in ("trace_files", "options"):
                if key in fields and not isinstance(fields[key], str):
                    fields[key] = _dumps(fields[key])
            assignments = ", ".join(f"{key} = ?" for key in fields)
            conn.execute(f"UPDATE task_runs SET {assignments} WHERE id = ?", (*fields.values(), run_id))

    def finish(self, run_id: str, status: str, detail: str = "", **kwargs) -> None:
        meta = {**(kwargs.pop("meta", None) or {}), "status": status, "stop_detail": detail[:2000],
                "ended_at": utc_now_iso()}
        self.write(run_id, kwargs.get("parts"), kwargs.get("events"), meta)

    def mark(self, run_id: str, status: str, detail: str = "") -> None:
        self._ensure()
        with self._db.transaction() as conn:
            conn.execute("UPDATE task_runs SET status = ?, stop_detail = COALESCE(NULLIF(?, ''), stop_detail), "
                         "updated_at = ?, ended_at = COALESCE(ended_at, ?) WHERE id = ?",
                         (status, detail, utc_now_iso(), utc_now_iso(), run_id))

    def recover(self, live: set[str] | None = None) -> list[str]:
        """Runs left "running" by a dead engine become "crash". Returns their ids."""
        self._ensure()
        live = live or set()
        rows = [r["id"] for r in self._db.query("SELECT id FROM task_runs WHERE status = ?", (RUNNING,))
                if r["id"] not in live]
        if rows:
            now = utc_now_iso()
            with self._db.transaction() as conn:
                for run_id in rows:
                    conn.execute("UPDATE task_runs SET status = ?, stop_detail = ?, ended_at = COALESCE(ended_at, updated_at), "
                                 "updated_at = ? WHERE id = ? AND status = ?",
                                 (CRASH, "the engine stopped while the turn was running", now, run_id, RUNNING))
        return rows

    # ------------------------------------------------------------------ reading
    @staticmethod
    def _run_dict(row) -> dict:
        data = dict(row)
        data["options"] = json.loads(data.get("options") or "{}")
        data["trace_files"] = json.loads(data.get("trace_files") or "[]")
        data["coding"] = bool(data.get("coding"))
        return data

    def run(self, run_id: str) -> dict | None:
        self._ensure()
        rows = self._db.query("SELECT * FROM task_runs WHERE id = ?", (run_id,))
        return self._run_dict(rows[0]) if rows else None

    def runs(self, conversation_id: str) -> list[dict]:
        self._ensure()
        rows = self._db.query("SELECT * FROM task_runs WHERE conversation_id = ? ORDER BY started_at, rowid",
                              (conversation_id,))
        return [self._run_dict(r) for r in rows]

    def latest_run(self, conversation_id: str) -> dict | None:
        runs = self.runs(conversation_id)
        return runs[-1] if runs else None

    def run_for_seq(self, conversation_id: str, seq: int) -> dict | None:
        """The run whose turn contains the message with this seq (the last one starting at or before it)."""
        candidates = [r for r in self.runs(conversation_id) if r.get("request_seq") is not None and r["request_seq"] <= seq]
        return candidates[-1] if candidates else None

    def state(self, run_id: str) -> dict:
        self._ensure()
        return {r["part"]: json.loads(r["data"]) for r in
                self._db.query("SELECT part, data FROM task_state WHERE run_id = ?", (run_id,))}

    def events(self, run_id: str) -> list[dict]:
        self._ensure()
        return [{"seq": r["seq"], "kind": r["kind"], "at": r["at"], "step": r["step"], **json.loads(r["data"])}
                for r in self._db.query("SELECT * FROM task_events WHERE run_id = ? ORDER BY seq", (run_id,))]

    def resumable(self, conversation_id: str) -> dict | None:
        """The latest run of the chat when it was cut (crash, shutdown, handoff): its meta and state."""
        run = self.latest_run(conversation_id)
        if run is None or run["status"] not in RESUMABLE:
            return None
        return {"run": run, "state": self.state(run["id"])}

    # ------------------------------------------------------------------ handoff
    def export_state(self, run_id: str) -> dict | None:
        run = self.run(run_id)
        if run is None:
            return None
        return {
            "format": STATE_FORMAT, "version": STATE_VERSION, "exported_at": utc_now_iso(),
            "run": {key: run.get(key) for key in ("id", "status", "stop_detail", "model", "coding", "steps",
                                                   "started_at", "ended_at", "request_seq")},
            "request": run.get("request_text") or "", "options": run.get("options") or {},
            "state": self.state(run_id),
        }

    def import_state(self, conversation_id: str, user_id: str | None, data: dict) -> str:
        """A handoff JSON becomes a run of the chat in state "imported" (resumable with Continue)."""
        if not isinstance(data, dict) or data.get("format") != STATE_FORMAT:
            raise ValueError("not a CarlEgid task state")
        if int(data.get("version") or 0) > STATE_VERSION:
            raise ValueError("task state written by a newer version")
        state = data.get("state") if isinstance(data.get("state"), dict) else {}
        options = data.get("options") if isinstance(data.get("options"), dict) else {}
        return self.begin_run(conversation_id, user_id, request_text=str(data.get("request") or "")[:20000],
                              options=options, model=options.get("model"), status=IMPORTED,
                              resumed_from=(data.get("run") or {}).get("id"), parts=state)

    # ------------------------------------------------------------------ per-chat settings
    def trace_mode(self, conversation_id: str) -> str | None:
        self._ensure()
        rows = self._db.query("SELECT trace_mode FROM task_chat_settings WHERE conversation_id = ?", (conversation_id,))
        mode = rows[0]["trace_mode"] if rows else None
        return mode if mode in TRACE_MODES else None

    def set_trace_mode(self, conversation_id: str, mode: str | None) -> str | None:
        self._ensure()
        mode = mode if mode in TRACE_MODES else None
        with self._db.transaction() as conn:
            if mode is None:
                conn.execute("DELETE FROM task_chat_settings WHERE conversation_id = ?", (conversation_id,))
            else:
                conn.execute("INSERT OR REPLACE INTO task_chat_settings (conversation_id, trace_mode) VALUES (?, ?)",
                             (conversation_id, mode))
        return mode


def chat_trace_mode(services: Scheduling, conversation_id: str | None) -> str | None:
    """Per-chat override of agent.trace (None = use the setting). Never raises."""
    store = getattr(services, "task_store", None)
    if store is None or not conversation_id:
        return None
    try:
        return store.trace_mode(conversation_id)
    except Exception as exc:
        logger.debug("Trace override not read: %s", exc)
        return None
