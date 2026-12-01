"""
Turn journal: crash-safe resume of the work in progress.

Every message of a turn is already saved as it happens (transcripts.py), but nothing
said that a turn was RUNNING: after a power cut the chat simply ended with a tool call
and no answer. The journal keeps one durable row per running turn (table turn_journal):

  begin     at the start of the turn: chat, user, original request, options of the request
  observe   while it runs (it wraps the emit of the turn): current step, last tool call,
            and the streamed-but-unfinished assistant text, written at most every
            FLUSH_INTERVAL_S seconds (a crash loses at most a few seconds of text; the pieces are kept
            as a list and joined only when written: no copy of the whole text per token, I218 P1-4)
  end       normal end, user stop or error: the row is deleted

At the next start (recover) a row still "running" means the engine died in the middle
of the turn: the row becomes "interrupted", the partial text is kept as an interrupted
message and every tool call left without a result gets a synthetic one, so the
transcript stays valid for the model. A clean shutdown with a turn running marks it
"interrupted" directly (mark_interrupted).

The interface shows a card "CarlEgid was interrupted ... [Continue] [Dismiss]";
Continue (or a message like "continue" / "continua" / "vai avanti") starts a resume turn
with the options of the interrupted one and a resume note for the model (prepare_resume).

Long jobs held in memory (video extension / soundtrack) are journaled too (record_job):
after a crash they are reported as interrupted on the same card.
"""

from __future__ import annotations

import json
import logging
import re
import time
import unicodedata
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from engine.core.ids import utc_now_iso
from engine.core.service_views import ChatAgenda
from engine.storage import space_routing
from engine.storage.chat_spaces import chat_space

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.core.stream_events import StreamEvent
    from engine.storage.database import Database

logger = logging.getLogger(__name__)

KIND_TURN = "turn"
KIND_JOB = "job"
STATE_RUNNING = "running"
STATE_INTERRUPTED = "interrupted"
REASON_CRASH = "crash"              # the engine died (power cut, kill): found "running" at the next start
REASON_SHUTDOWN = "shutdown"        # clean stop of the engine (SIGTERM, stop_carlegid.sh) with a turn running
REASON_HANDOFF = "handoff"          # a task state exported by another worker was imported (task_store.py)
REASON_FAILED = "failed"            # a background job failed after some of its steps were done (ComfyUI killed or
                                    # out of memory): resumable from its first missing step, never generated again

FLUSH_INTERVAL_S = 2.0              # partial text written at most this often (each write is the whole text so far:
                                    # time-bounded, never every few hundred characters of a fast model, I218 P1-4)
HEARTBEAT_INTERVAL_S = 30.0         # long tools (status events only): "last sign of life" refreshed this often
MAX_ARGUMENTS_CHARS = 600           # arguments of the last tool call kept in the journal
MAX_REQUEST_CHARS = 4000            # original request repeated in the resume note

# Options of the request restored by a resume turn (the security flags are always the current ones)
RESUMED_OPTIONS = ("model", "think", "profile", "effort", "language", "persona", "output_style", "voice_mode", "plan_mode", "hints",
                   "freeze_memory", "autonomous", "harness", "seed")

INTERRUPTED_MARK = "\n\n*[interrupted]*"
# Result given to the tool calls that never got one (text for the model, not translated)
SYNTHETIC_TOOL_RESULT = (
    "ERROR: interrupted by a shutdown before the result was recorded: the action may or may not have completed "
    "— check before repeating it."
)
RESUME_NOTE = (
    "[Resuming an interrupted task] Your previous turn was interrupted at {when} UTC ({cause}) while you were "
    "working on it. The original request of the user was:\n<<<\n{request}\n>>>\n"
    "Everything you did before the interruption is in the conversation above (your messages and the tool results).{last}\n"
    "The last action may be incomplete: a result saying it was interrupted means the action may or may not have "
    "completed. Before repeating any action with side effects (writing or editing files, running commands, sending "
    "messages, installing packages, generating media) verify the current state first (re-read the files, list the "
    "folder, check what already exists) and do not redo work that is already done. Then continue the original task "
    "from where it stopped and complete it."
)
CAUSES = {REASON_CRASH: "the computer shut down or the engine was killed",
          REASON_SHUTDOWN: "the engine was stopped",
          REASON_HANDOFF: "the task was handed over from another session"}

# Short messages that mean "go on" (normalised: lower case, no accents, no punctuation), many languages
CONTINUE_PHRASES = {
    "continue", "go on", "keep going", "carry on", "resume", "proceed", "go ahead", "continue please",
    "continue from where you stopped", "continue where you left off", "finish", "finish it",
    "continua", "vai avanti", "avanti", "prosegui", "riprendi", "vai", "continua pure", "procedi", "vai pure",
    "continua da dove eri rimasto", "riprendi da dove eri rimasto", "finisci",
    "continuar", "sigue", "segui", "continuad", "adelante", "prosigue",
    "continuer", "continue s'il te plait", "vas y", "poursuis", "reprends",
    "weiter", "mach weiter", "fortfahren", "weitermachen",
    "doorgaan", "ga door", "kontynuuj", "dalej", "продолжай", "продолжить", "继续", "続けて", "계속",
}
FILLER_WORDS = {"please", "pls", "ok", "okay", "now", "per", "favore", "pure", "dai", "ora", "adesso", "por", "favor",
                "bitte", "jetzt", "allora", "so", "yes", "si", "oui", "ja", "and", "e", "y", "et", "und", "grazie",
                "thanks", "thank", "you"}


def normalise(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^\w\s']", " ", plain).split())


def is_continue_message(text: str) -> bool:
    """True for a short message that only asks to go on ("continue", "continua", "vai avanti", ...)."""
    words = normalise(text or "").split()
    if not words or len(words) > 8:
        return False
    if " ".join(words) in CONTINUE_PHRASES:
        return True
    core = [w for w in words if w not in FILLER_WORDS]
    return bool(core) and " ".join(core) in CONTINUE_PHRASES


def _short_json(value: Any, limit: int = MAX_ARGUMENTS_CHARS) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def _nested_call(running: dict, data: dict) -> bool:
    """
    A tool call of another agent while the turn's own call still runs: a sub-agent's (delegate_parallel, arena...),
    whose events reach the turn's emit. The turn's last action stays its own call (T40: the resume note named a
    sub-agent's run_shell as "your last action"); the sub-agent's progress reaches the resume through its own record.
    """
    return bool(running) and not running.get("done") and data.get("agent") != running.get("agent")


@dataclass
class _LiveTurn:
    """In-memory state of a journaled turn (what is still to be written)."""
    owner: Any                                     # the request that started the turn (end() only from its owner)
    message_id: str | None = None
    model: str | None = None
    text: list[str] = field(default_factory=list)          # the streamed pieces, joined when written
    thinking: list[str] = field(default_factory=list)
    unflushed: int = 0
    last_flush: float = 0.0
    last_heartbeat: float = 0.0
    step: int = 0
    last_tool: dict = field(default_factory=dict)


class TurnJournal:
    def __init__(self, database: "Database", clock: Callable[[], float] = time.monotonic):
        self._db = database
        self._clock = clock
        self._live: dict[str, _LiveTurn] = {}
        self.task_store = None                      # durable task state (task_store.py), set by the ChatRunner

    # ------------------------------------------------------------------ #
    # Turn lifecycle
    # ------------------------------------------------------------------ #

    def begin(self, conversation_id: str, user_id: str | None, options: dict, owner: Any = None,
              request_text: str | None = None, request_seq: int | None = None) -> None:
        """Start of a turn (after the user message was saved). Replaces any interrupted state of the chat."""
        if request_seq is None or request_text is None:
            rows = self._db.query("SELECT seq, content FROM messages WHERE conversation_id = ? AND role = 'user' "
                                  "AND hidden = 0 ORDER BY seq DESC LIMIT 1", (conversation_id,))
            if rows:
                request_seq = rows[0]["seq"] if request_seq is None else request_seq
                request_text = rows[0]["content"] if request_text is None else request_text
        now = utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM turn_journal WHERE conversation_id = ? AND state = ?",
                         (conversation_id, STATE_INTERRUPTED))           # the user moved on: old cards go away
            conn.execute(
                """INSERT OR REPLACE INTO turn_journal (id, kind, conversation_id, user_id, state, started_at, updated_at,
                                                        request_seq, request_text, options, step)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)""",
                (conversation_id, KIND_TURN, conversation_id, user_id, STATE_RUNNING, now, now, request_seq,
                 request_text or "", json.dumps(options, ensure_ascii=False, default=str)),
            )
        self._live[conversation_id] = _LiveTurn(owner=owner, last_flush=self._clock(), last_heartbeat=self._clock())

    def end(self, conversation_id: str, owner: Any = None) -> None:
        """Normal end, stop by the user or error: nothing to resume."""
        live = self._live.get(conversation_id)
        if live is None or (owner is not None and live.owner is not owner):
            return                                   # not journaled, or a later turn already owns the chat
        self._live.pop(conversation_id, None)
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM turn_journal WHERE id = ? AND state = ?", (conversation_id, STATE_RUNNING))

    def mark_interrupted(self, conversation_id: str, reason: str = REASON_SHUTDOWN) -> None:
        """Clean shutdown with the turn running: flush what is pending and leave it for the next start."""
        live = self._live.pop(conversation_id, None)
        if live is not None:
            self._flush(conversation_id, live)
        now = utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute("UPDATE turn_journal SET state = ?, reason = ?, interrupted_at = ?, updated_at = ? "
                         "WHERE id = ? AND state = ?",
                         (STATE_INTERRUPTED, reason, now, now, conversation_id, STATE_RUNNING))

    def live_conversations(self) -> list[str]:
        return list(self._live)

    # ------------------------------------------------------------------ #
    # Progress of the turn (fed by the events of the turn)
    # ------------------------------------------------------------------ #

    def wrap(self, conversation_id: str, emit: Callable[["StreamEvent"], Awaitable[None]]):
        """The emit of the turn, recording its progress in the journal before forwarding each event."""
        async def journaled_emit(event: "StreamEvent") -> None:
            self.observe(conversation_id, event)
            await emit(event)
        return journaled_emit

    def observe(self, conversation_id: str, event: "StreamEvent") -> None:
        live = self._live.get(conversation_id)
        if live is None:
            return
        try:
            self._observe(conversation_id, live, event)
        except Exception as exc:                     # the journal must never break a turn
            logger.warning("Turn journal not updated: %s", exc)

    def _observe(self, conversation_id: str, live: _LiveTurn, event: "StreamEvent") -> None:
        kind, data = event.type, event.data
        if kind == "message_start":
            live.message_id, live.model, live.text, live.thinking, live.unflushed = (
                data.get("message_id"), data.get("model"), [], [], 0)
            live.step += 1
            self._flush(conversation_id, live)
        elif kind in ("token", "thinking"):
            piece = str(data.get("text") or "")
            (live.text if kind == "token" else live.thinking).append(piece)
            live.unflushed += len(piece)
            if self._clock() - live.last_flush >= FLUSH_INTERVAL_S:
                self._flush(conversation_id, live)
        elif kind == "message_end":
            live.message_id, live.text, live.thinking = None, [], []          # saved in the chat: nothing partial
            self._flush(conversation_id, live)
        elif kind == "tool_call" and not _nested_call(live.last_tool, data):
            live.last_tool = {"name": data.get("name"), "call_id": data.get("call_id"), "agent": data.get("agent"),
                              "arguments": _short_json(data.get("arguments") or {}), "done": False}
            self._flush(conversation_id, live)
        elif kind == "tool_result":
            if live.last_tool.get("call_id") == data.get("call_id"):
                live.last_tool = {**live.last_tool, "done": True, "ok": bool(data.get("ok"))}
                self._flush(conversation_id, live)
        elif self._clock() - live.last_heartbeat >= HEARTBEAT_INTERVAL_S:
            self._flush(conversation_id, live)       # status of a long tool: refresh the last sign of life

    def _flush(self, conversation_id: str, live: _LiveTurn) -> None:
        """Single-row update with the current state of the turn."""
        now = self._clock()
        live.last_flush = live.last_heartbeat = now
        live.unflushed = 0
        with self._db.transaction() as conn:
            conn.execute(
                """UPDATE turn_journal SET updated_at = ?, step = ?, last_tool = ?, partial_message_id = ?,
                          partial_model = ?, partial_text = ?, partial_thinking = ? WHERE id = ? AND state = ?""",
                (utc_now_iso(), live.step, json.dumps(live.last_tool, ensure_ascii=False) if live.last_tool else None,
                 live.message_id, live.model, "".join(live.text) or None, "".join(live.thinking) or None,
                 conversation_id, STATE_RUNNING),
            )

    # ------------------------------------------------------------------ #
    # Background jobs (video extension, soundtrack): interrupted or not, and what is needed to resume them
    # ------------------------------------------------------------------ #

    def record_job(self, job_id: str, conversation_id: str, user_id: str | None, job_kind: str,
                   spec: dict | None = None) -> None:
        """spec: the request of the job (what a resume needs: source file, prompts, options), JSON-serialisable."""
        now = utc_now_iso()
        options = {"job": job_kind, **({"spec": spec} if spec else {})}
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO turn_journal (id, kind, conversation_id, user_id, state, started_at, updated_at,
                                                        options) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (job_id, KIND_JOB, conversation_id, user_id, STATE_RUNNING, now, now,
                 json.dumps(options, ensure_ascii=False, default=str)),
            )

    def job_progress(self, job_id: str, done: list[str]) -> None:
        """The steps of the job already completed (paths of the files they produced): a resume starts after them."""
        rows = self._db.query("SELECT options FROM turn_journal WHERE id = ? AND kind = ?", (job_id, KIND_JOB))
        if not rows:
            return
        options = json.loads(rows[0]["options"] or "{}")
        options["done"] = list(done)
        with self._db.transaction() as conn:
            conn.execute("UPDATE turn_journal SET options = ?, updated_at = ? WHERE id = ? AND kind = ?",
                         (json.dumps(options, ensure_ascii=False, default=str), utc_now_iso(), job_id, KIND_JOB))

    def interrupted_job(self, job_id: str, user_id: str | None) -> dict | None:
        """An interrupted job of the user: {id, conversation_id, kind, spec, done}, or None."""
        rows = self._db.query("SELECT * FROM turn_journal WHERE id = ? AND kind = ? AND state = ? AND user_id IS ?",
                              (job_id, KIND_JOB, STATE_INTERRUPTED, user_id))
        if not rows:
            return None
        options = json.loads(rows[0]["options"] or "{}")
        return {"id": job_id, "conversation_id": rows[0]["conversation_id"], "kind": options.get("job") or "job",
                "spec": options.get("spec") or {}, "done": list(options.get("done") or [])}

    def record_handoff(self, conversation_id: str, user_id: str | None, request_text: str, options: dict) -> None:
        """An imported task state: the chat shows the "interrupted" card and Continue resumes from that state."""
        now = utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO turn_journal (id, kind, conversation_id, user_id, state, reason, started_at,
                                                        updated_at, interrupted_at, request_text, options, step, repaired)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 1)""",
                (conversation_id, KIND_TURN, conversation_id, user_id, STATE_INTERRUPTED, REASON_HANDOFF, now, now, now,
                 request_text or "", json.dumps(options or {}, ensure_ascii=False, default=str)))

    def finish_job(self, job_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM turn_journal WHERE id = ? AND kind = ?", (job_id, KIND_JOB))

    def fail_job(self, job_id: str, error: str = "") -> bool:
        """
        A job that failed. When some of its steps were done and its request is known it stays as an interrupted job
        (reason "failed", the error kept): the chat's card resumes it from its first missing step, so a ComfyUI that
        died in step 3 of 5 never costs steps 1-2 again. Otherwise it is removed like a finished one. True when kept.
        """
        rows = self._db.query("SELECT options FROM turn_journal WHERE id = ? AND kind = ?", (job_id, KIND_JOB))
        options = json.loads(rows[0]["options"] or "{}") if rows else {}
        if not (options.get("spec") and options.get("done")):
            self.finish_job(job_id)
            return False
        options["error"] = str(error or "")[-300:]
        now = utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute("UPDATE turn_journal SET state = ?, reason = ?, interrupted_at = ?, updated_at = ?, repaired = 1, "
                         "options = ? WHERE id = ? AND kind = ?",
                         (STATE_INTERRUPTED, REASON_FAILED, now, now, json.dumps(options, ensure_ascii=False, default=str),
                          job_id, KIND_JOB))
        return True

    # ------------------------------------------------------------------ #
    # Start of the engine: what was left running was interrupted
    # ------------------------------------------------------------------ #

    def recover(self, conversations, workspace_dir: Any = None) -> list[dict]:
        """
        Turns and jobs left "running" (crash) or marked at shutdown and not repaired yet become
        "interrupted"; the transcript of each turn is made valid again. Returns the recovered rows.
        workspace_dir: where the chats' working folders are (the progress saved by interrupted sub-agents is read
        from there and given to the interrupted delegation, engine/agents/delegation/progress.py).
        """
        rows = self._db.query("SELECT * FROM turn_journal WHERE repaired = 0 AND id NOT IN (%s)"
                              % ",".join("?" * len(self._live)), tuple(self._live)) if self._live else \
            self._db.query("SELECT * FROM turn_journal WHERE repaired = 0")
        recovered = []
        for row in rows:
            if conversations.get_conversation(row["conversation_id"]) is None:
                self._delete(row["id"])
                continue
            details: dict[str, Any] = {}
            if row["kind"] == KIND_TURN:
                try:
                    details = self._repair_transcript(conversations, row, workspace_dir)
                except Exception as exc:
                    logger.warning("Transcript of the interrupted turn not repaired (%s): %s", row["conversation_id"], exc)
            reason = row["reason"] or REASON_CRASH
            interrupted_at = row["interrupted_at"] or row["updated_at"]     # crash: the last sign of life
            with self._db.transaction() as conn:
                conn.execute("UPDATE turn_journal SET state = ?, reason = ?, interrupted_at = ?, repaired = 1, "
                             "partial_text = NULL, partial_thinking = NULL, details = ? WHERE id = ?",
                             (STATE_INTERRUPTED, reason, interrupted_at, json.dumps(details), row["id"]))
            recovered.append({"id": row["id"], "kind": row["kind"], "conversation_id": row["conversation_id"],
                              "user_id": row["user_id"], "reason": reason, "interrupted_at": interrupted_at, **details})
            logger.info("Interrupted %s found in chat %s (%s)", row["kind"], row["conversation_id"], reason)
        return recovered

    def _repair_transcript(self, conversations, row, workspace_dir: Any = None) -> dict:
        """
        Synthetic results for the calls without one (an interrupted delegation also gets the progress its
        sub-agents saved), then the partial text as an interrupted message.
        """
        from engine.agents.delegation import progress as subagent_progress

        conversation_id = row["conversation_id"]
        saved_progress: str | None = None              # read once, given to the first interrupted delegation
        messages = [m for m in conversations.list_messages(conversation_id) if m["seq"] >= (row["request_seq"] or 0)]
        answered = {m["tool_call_id"] for m in messages if m["role"] == "tool"}
        synthetic = 0
        for message in messages:
            if message["role"] != "assistant":
                continue
            for call in message.get("tool_calls") or []:
                if call.get("id") and call["id"] not in answered:
                    result = SYNTHETIC_TOOL_RESULT
                    if call.get("name") in subagent_progress.DELEGATION_TOOLS and saved_progress is None:
                        saved_progress = subagent_progress.take_report(workspace_dir, conversation_id,
                                                                      _epoch(row["started_at"]))
                        if saved_progress:
                            result = f"{SYNTHETIC_TOOL_RESULT}\n\n{saved_progress}"
                    conversations.add_message(conversation_id, "tool", result, tool_call_id=call["id"],
                                              tool_name=call.get("name"), tool_ok=False)
                    answered.add(call["id"])
                    synthetic += 1
        partial_saved = False
        text, thinking, message_id = row["partial_text"] or "", row["partial_thinking"] or "", row["partial_message_id"]
        if (text.strip() or thinking.strip()) and not (message_id and conversations.get_message(message_id)):
            conversations.add_message(conversation_id, "assistant", text + INTERRUPTED_MARK, thinking=thinking or None,
                                      model=row["partial_model"], message_id=message_id or None)
            partial_saved = True
        return {"synthetic_results": synthetic, "partial_saved": partial_saved}

    # ------------------------------------------------------------------ #
    # Reading and dismissing the interrupted state
    # ------------------------------------------------------------------ #

    def interrupted(self, conversation_id: str) -> dict | None:
        """What was interrupted in the chat (turn and/or jobs), or None."""
        rows = self._db.query("SELECT * FROM turn_journal WHERE conversation_id = ? AND state = ? ORDER BY started_at",
                              (conversation_id, STATE_INTERRUPTED))
        return self._describe(conversation_id, rows) if rows else None

    def interrupted_for_user(self, user_id: str | None) -> list[dict]:
        """The user's interrupted chats of every chat space (storage.chat_spaces), the latest cut first."""
        infos = [info for part in space_routing.gather(self._db, lambda: self._interrupted_here(user_id)) for info in part]
        return sorted(infos, key=lambda info: info["interrupted_at"] or "", reverse=True)

    def _interrupted_here(self, user_id: str | None) -> list[dict]:
        rows = self._db.query("SELECT * FROM turn_journal WHERE user_id IS ? AND state = ? ORDER BY started_at",
                              (user_id, STATE_INTERRUPTED))
        by_chat: dict[str, list] = {}
        for row in rows:
            by_chat.setdefault(row["conversation_id"], []).append(row)
        return [self._describe(cid, chat_rows) for cid, chat_rows in by_chat.items()]

    def interrupted_ids(self) -> set[str]:
        sql = "SELECT DISTINCT conversation_id FROM turn_journal WHERE state = ?"
        return {row["conversation_id"] for rows in space_routing.gather(
            self._db, lambda: self._db.query(sql, (STATE_INTERRUPTED,))) for row in rows}

    def dismiss(self, conversation_id: str) -> bool:
        with self._db.transaction() as conn:
            cursor = conn.execute("DELETE FROM turn_journal WHERE conversation_id = ? AND state = ?",
                                  (conversation_id, STATE_INTERRUPTED))
        return cursor.rowcount > 0

    def _delete(self, row_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM turn_journal WHERE id = ?", (row_id,))

    @staticmethod
    def _describe(conversation_id: str, rows) -> dict:
        turn = next((r for r in rows if r["kind"] == KIND_TURN), None)
        job_rows = [(r["id"], json.loads(r["options"] or "{}")) for r in rows if r["kind"] == KIND_JOB]
        jobs = [options.get("job") or "job" for _, options in job_rows]
        # A job can be resumed when its request was recorded (from its first missing step: done / total)
        job_details = [{"id": job_id, "kind": options.get("job") or "job", "resumable": bool(options.get("spec")),
                        "done": len(options.get("done") or []),
                        "total": len((options.get("spec") or {}).get("prompts") or []) or 1}
                       for job_id, options in job_rows]
        options = json.loads(turn["options"] or "{}") if turn else {}
        last_tool = json.loads(turn["last_tool"]) if turn and turn["last_tool"] else None
        reference = turn or rows[0]
        return {
            "conversation_id": conversation_id,
            "interrupted_at": reference["interrupted_at"] or reference["updated_at"],
            "started_at": reference["started_at"],
            "reason": reference["reason"] or REASON_CRASH,
            "turn": turn is not None,
            "request": (turn["request_text"] or "")[:300] if turn else "",
            "step": turn["step"] if turn else 0,
            "last_tool": {"name": last_tool.get("name"), "done": last_tool.get("done", False)} if last_tool else None,
            "options": {key: options.get(key) for key in ("model", "effort", "persona", "plan_mode", "voice_mode")},
            "jobs": jobs,
            "job_details": job_details,
            # reason "failed": why the job stopped (the card says it instead of a shutdown)
            "error": next((options.get("error") for _, options in job_rows if options.get("error")), ""),
        }

    def _turn_row(self, conversation_id: str):
        rows = self._db.query("SELECT * FROM turn_journal WHERE id = ? AND kind = ? AND state = ?",
                              (conversation_id, KIND_TURN, STATE_INTERRUPTED))
        return rows[0] if rows else None

    # ------------------------------------------------------------------ #
    # Resume turn
    # ------------------------------------------------------------------ #

    def prepare_resume(self, request: "ChatTurnRequest") -> "ChatTurnRequest":
        """
        A "Continue" (button, /continue, or a message like "continua") right after an interrupted turn:
        the same options as the interrupted turn, plus the resume note for the model.
        Any other request is returned unchanged.
        """
        wants_resume = getattr(request, "resume", False)
        if (not request.conversation_id or request.regenerate or request.edit_message_id or request.plan_approved
                or not (wants_resume or is_continue_message(request.message))):
            return request
        row = self._turn_row(request.conversation_id)
        if row is None:
            if wants_resume and not request.message.strip():
                return replace(request, message="Continue")          # nothing to resume: an ordinary "continue"
            return request
        options = json.loads(row["options"] or "{}")
        restored = {key: options[key] for key in RESUMED_OPTIONS if key in options and options[key] is not None}
        last_tool = json.loads(row["last_tool"]) if row["last_tool"] else None
        last = ""
        if last_tool and last_tool.get("name"):
            state = "its result was recorded" if last_tool.get("done") else "it had NOT finished"
            last = f" Your last action was the tool {last_tool['name']} with arguments {last_tool.get('arguments', '{}')} ({state})."
        original = (row["request_text"] or "")[:MAX_REQUEST_CHARS]
        note = RESUME_NOTE.format(when=(row["interrupted_at"] or row["updated_at"] or "")[:16].replace("T", " "),
                                  cause=CAUSES.get(row["reason"] or REASON_CRASH, CAUSES[REASON_CRASH]),
                                  request=original, last=last)
        saved = self._saved_task_state(request.conversation_id)
        if saved:
            from engine.agents.runs.task_store import resume_section
            try:
                note += resume_section(saved)
            except Exception as exc:                  # e.g. an imported state of the wrong shape: the note without it
                logger.warning("Saved task state not described in the resume note: %s", exc)
        extra = {"resume_state": saved} if saved and hasattr(request, "resume_state") else {}
        # Restrictions of a scoped API key (read-only, no memories) survive the resume: they can only tighten
        if hasattr(request, "read_only"):
            extra["read_only"] = bool(request.read_only or options.get("read_only"))
        if hasattr(request, "use_memory"):
            extra["use_memory"] = bool(request.use_memory and options.get("use_memory", True) is not False)
        return replace(
            request, **restored, message=request.message.strip() or "Continue", resume=True,
            computer_access=request.computer_access and options.get("computer_access", True),
            resume_note=note, resume_request=original, resume_request_seq=row["request_seq"], **extra,
        )

    def _saved_task_state(self, conversation_id: str) -> dict | None:
        """The durable task state of the interrupted turn (task_store.py), or None. Never raises."""
        if self.task_store is None:
            return None
        try:
            return self.task_store.resumable(conversation_id)
        except Exception as exc:
            logger.warning("Saved task state not read: %s", exc)
            return None


def turn_options(request: "ChatTurnRequest") -> dict:
    """The options of a request stored in the journal (restored by a resume turn)."""
    return {key: getattr(request, key, None) for key in (*RESUMED_OPTIONS, "computer_access", "project_id", "restricted",
                                                       "read_only", "use_memory")}


def recover_interrupted_work(services: ChatAgenda, journal: TurnJournal) -> list[dict]:
    """At engine start: interrupted turns/jobs are recovered; optional notification (interface.notify_interrupted_turns)."""
    try:
        paths = getattr(getattr(services, "settings", None), "paths", None)
        recovered = []
        # every chat space (storage.chat_spaces): each item keeps its space, for the notification and auto_resume
        for space, items in space_routing.each(getattr(services, "database", None), lambda _space: journal.recover(
                services.conversations, getattr(paths, "workspace_dir", None))):
            recovered += [{**item, "space": space} if space else item for item in items]
    except Exception as exc:
        logger.warning("Recovery of the interrupted turns failed: %s", exc)
        return []
    store = getattr(services, "task_store", None) or journal.task_store
    if store is not None:
        try:
            space_routing.gather(getattr(services, "database", None), store.recover)   # runs left "running": stop reason "crash"
        except Exception as exc:
            logger.warning("Recovery of the task runs failed: %s", exc)
    interface = getattr(services.settings, "interface", None)
    scheduler = getattr(services, "scheduler", None)
    if recovered and scheduler and getattr(interface, "notify_interrupted_turns", False):
        from engine.core.i18n import msg
        for item in recovered:
            if item["kind"] != KIND_TURN:
                continue
            with chat_space(item.get("space")):
                conversation = services.conversations.get_conversation(item["conversation_id"])
            try:
                scheduler.tasks.notify(item["user_id"], msg("CarlEgid was interrupted: tap to continue"),
                                       conversation["title"] if conversation else "", item["conversation_id"])
            except Exception as exc:
                logger.warning("Interrupted-turn notification not sent: %s", exc)
    return recovered


def _epoch(iso: str | None) -> float | None:
    """Epoch seconds of a stored ISO time (None when unreadable: every file is reported, as before)."""
    from datetime import datetime

    try:
        return datetime.fromisoformat(str(iso)).timestamp() if iso else None
    except ValueError:
        return None
