"""
Labelled trajectories for a future local critic (OFF by default, agent.trajectory_labels).

A critic model that picks the best of several coding attempts needs examples of BOTH outcomes: turns whose change was
verified and turns that failed or were undone. With agent.trajectory_labels on, every coding turn gets an outcome label
next to its run (task_state part "trajectory_label", engine/agents/runs/task_store/):

  pass        finished and verified: the tests passed after the last edit, no blocking finding, no contradicted claim
  fail        stuck / step limit / strategy stop / its model calls kept failing, or the tests failed after the last
              edit, or a blocking finding / contradicted claim was left
  reverted    the user undid the turn's file changes afterwards (restore point; set when it happens)
  unverified  finished without any test evidence (kept, but a critic should not learn from it)

Quality after delivery (EV-7, engine/agents/runs/delivery_outcome.py) joins a label as `after_delivery`: "accepted"
(the user's explicit approval) or "reopened" (the same problem came back within the window); the export writes
"unknown" when neither came, never a success.

Turns the user stopped, turns that asked a question and crashed turns get no label. Nothing is trained and nothing
leaves the computer: export_labelled() writes one JSON object per line (format FORMAT, version VERSION; the route
GET /api/runs/trajectories, owner only) with the turn's messages in the chat schema, a compact event timeline and the
label. Privacy: only the owner's chats (no network users' chats, no temporary chats), every string through the secret
scanner (mask_secrets), the home folder replaced by "~", long tool outputs cut. Retention: the labels live in the run,
so they follow the run's retention (task_store.MAX_RUNS_PER_CHAT, a deleted chat deletes its runs).
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any

from engine.core.ids import utc_now_iso
from engine.core.service_views import ConversationStorage, SettingsView

logger = logging.getLogger(__name__)

PART = "trajectory_label"
FORMAT = "carlegid-labelled-trajectory"
VERSION = 1
PASS, FAIL, REVERTED, UNVERIFIED = "pass", "fail", "reverted", "unverified"
LABELS = (PASS, FAIL, REVERTED, UNVERIFIED)
FAILED_STATUSES = ("stuck", "step_limit", "strategy_stop")
MAX_TOOL_CHARS = 4000
EVENT_KINDS = ("tool", "test", "patch", "decision", "stop")


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "trajectory_labels", False))


# --------------------------------------------------------------------------- #
# The label
# --------------------------------------------------------------------------- #

def tests_outcome(state: dict, events: list[dict]) -> bool | None:
    """True / False: the tests passed / failed after the last edit; None: no test evidence after it."""
    summary = ((state.get("verification") or {}).get("summary") or {})
    status = summary.get("tests_status")
    if status in ("passed", "failed"):
        return status == "passed"
    if status == "only_pre_existing_failures":             # run 9cb80432: 98 tests already red, labelled a failure
        return None
    last_patch = max((i for i, e in enumerate(events) if e.get("kind") == "patch"), default=-1)
    tests = [(i, e) for i, e in enumerate(events) if e.get("kind") == "test"]
    if not tests or tests[-1][0] < last_patch:
        return None
    return bool(tests[-1][1].get("ok"))


def label_for(status: str, state: dict, events: list[dict], loop_stop: str = "") -> tuple[str, str] | None:
    """(label, reason) of a finished run, None when it gets no label."""
    if status in FAILED_STATUSES:
        return FAIL, f"stopped: {status}"
    if status == "error":
        return (FAIL, "the model calls kept failing") if loop_stop == "error" else None
    if status != "finished":
        return None
    findings = (state.get("verification") or {}).get("findings") or []
    if any(isinstance(f, dict) and f.get("blocking") for f in findings):
        return FAIL, "blocking verification findings left"
    if (state.get("claims") or {}).get("contradicted"):
        return FAIL, "claims contradicted by the evidence"
    outcome = tests_outcome(state, events)
    if outcome is True:
        return PASS, "tests passed after the last edit"
    if outcome is False:
        return FAIL, "tests failed after the last edit"
    return UNVERIFIED, "no test evidence after the last edit"


def record_label(services: SettingsView, task_store: Any, run_id: str | None, status: str, loop: Any) -> dict | None:
    """End of a coding turn (setting on): the label joins the run. Never raises."""
    if not enabled(getattr(services, "settings", None)) or task_store is None or not run_id or loop is None:
        return None
    try:
        if not getattr(loop._config, "coding", False):
            return None
        found = label_for(status, task_store.state(run_id), task_store.events(run_id), getattr(loop, "stop_reason", ""))
        if found is None:
            return None
        part = {"label": found[0], "reason": found[1], "model": loop._config.model.name, "labelled_at": utc_now_iso(),
                "version": VERSION}
        task_store.write(run_id, parts={PART: part})
        return part
    except Exception as exc:
        logger.debug("Trajectory label not recorded: %s", exc)
        return None


def run_of_checkpoint(task_store: Any, conversation_id: str, number: int) -> dict | None:
    """The run whose restore point has this number (the latest one: numbers are reused after an undo)."""
    for run in reversed(task_store.runs(conversation_id)):
        if (task_store.state(run["id"]).get("checkpoint") or {}).get("id") == number:
            return run
    return None


def on_reverted(services: SettingsView, task_store: Any, conversation_id: str, undone: list[dict]) -> list[str]:
    """
    Restore points undone by the user (engine/coding/workspace/checkpoints.py): the turns become "reverted" (label, when the
    setting is on) and a counted success of their model becomes a failure (model x task table, and the outcome of
    its harness profile: engine/agents/strategy/harness_choice.py). Returns the run ids.
    """
    from engine.agents.runs import solution_cost
    from engine.agents.strategy import harness_choice
    from engine.llm.catalogue import model_tasks

    changed = []
    try:
        for item in undone or []:
            run = run_of_checkpoint(task_store, conversation_id, item.get("number"))
            if run is None:
                continue
            changed.append(run["id"])
            model_tasks.amend_run(services, task_store, run["id"], "reverted")
            harness_choice.amend_run(services, task_store, run["id"], "reverted")
            solution_cost.amend_run(services, run["id"], "reverted")
            label = task_store.state(run["id"]).get(PART)
            if label and label.get("label") != REVERTED:
                task_store.write(run["id"], parts={PART: {**label, "label": REVERTED, "previous": label.get("label"),
                                                          "reason": "the user undid the turn's changes",
                                                          "labelled_at": utc_now_iso()}})
    except Exception as exc:
        logger.debug("Reverted turns not labelled: %s", exc)
    return changed


def mark_after_delivery(task_store: Any, run_id: str, outcome: str | None, reason: str) -> bool:
    """The run's label gets its outcome after delivery (None: removed). A run without a label is left alone."""
    try:
        label = task_store.state(run_id).get(PART)
        if not label or label.get("after_delivery") == outcome:
            return False
        updated = {key: value for key, value in label.items() if key not in ("after_delivery", "after_reason")}
        if outcome is not None:
            updated.update(after_delivery=outcome, after_reason=reason)
        task_store.write(run_id, parts={PART: updated})
        return True
    except Exception as exc:
        logger.debug("Trajectory label not updated after delivery: %s", exc)
        return False


# --------------------------------------------------------------------------- #
# Export
# --------------------------------------------------------------------------- #

class _Scrubber:
    def __init__(self, home: str | None = None):
        self.home = home if home is not None else str(Path.home())
        self.hits = 0

    def any(self, value: Any) -> Any:
        from engine.coding.verification.security.secret_scan import mask_secrets

        if isinstance(value, str):
            masked, hits = mask_secrets(value)
            self.hits += len(hits)
            return masked.replace(self.home, "~") if self.home and len(self.home) > 1 else masked
        if isinstance(value, list):
            return [self.any(v) for v in value]
        if isinstance(value, dict):
            return {k: self.any(v) for k, v in value.items()}
        return value


def _cut(text: str, limit: int = MAX_TOOL_CHARS) -> str:
    if len(text) <= limit:
        return text
    head = limit * 2 // 3
    return f"{text[:head]}\n[... {len(text) - limit} characters omitted ...]\n{text[-(limit - head):]}"


def turn_messages(messages: list[dict], request_seq: int | None) -> list[dict]:
    """The turn's messages in the chat schema: the request and everything up to the next user message."""
    if request_seq is None:
        return []
    rows = [m for m in messages if m.get("seq") is not None and m["seq"] >= request_seq and not m.get("hidden")]
    if not rows or rows[0].get("role") != "user":
        return []
    turn = [rows[0]]
    for row in rows[1:]:
        if row.get("role") == "user":
            break
        turn.append(row)
    out: list[dict] = []
    for row in turn:
        role = row.get("role")
        if role == "user":
            out.append({"role": "user", "content": row.get("content") or ""})
        elif role == "assistant":
            message: dict[str, Any] = {"role": "assistant", "content": row.get("content") or ""}
            calls = row.get("tool_calls") or []
            if isinstance(calls, str):
                try:
                    calls = json.loads(calls)
                except ValueError:
                    calls = []
            if calls:
                message["tool_calls"] = [{"id": c.get("id") or "", "type": "function",
                                          "function": {"name": c.get("name") or "", "arguments": c.get("arguments") or {}}}
                                         for c in calls if isinstance(c, dict)]
            out.append(message)
        elif role == "tool":
            out.append({"role": "tool", "name": row.get("tool_name") or "", "tool_call_id": row.get("tool_call_id") or "",
                        "content": _cut(str(row.get("content") or ""))})
    return out


def _timeline(events: list[dict]) -> list[dict]:
    keep = ("kind", "step", "name", "ok", "denied", "type", "text", "passed", "failed", "command", "status", "path")
    return [{key: event[key] for key in keep if key in event} for event in events if event.get("kind") in EVENT_KINDS]


def _owner_accounts(database: Any) -> set[str]:
    try:
        return {row["id"] for row in database.query("SELECT id FROM users WHERE role = 'admin'")}
    except Exception:
        return set()


def export_labelled(services: ConversationStorage, task_store: Any, *, since: str | None = None,
                    labels: tuple[str, ...] = LABELS) -> tuple[list[dict], dict]:
    """(lines, summary): every labelled run of the owner's chats, scrubbed (see the module docstring)."""
    database = services.database
    owners = _owner_accounts(database)
    scrubber = _Scrubber()
    lines: list[dict] = []
    skipped: dict[str, int] = {}
    rows = database.query("SELECT run_id, data FROM task_state WHERE part = ?", (PART,))
    for row in rows:
        try:
            label = json.loads(row["data"])
        except (TypeError, ValueError):
            continue
        if label.get("label") not in labels:
            continue
        run = task_store.run(row["run_id"])
        if run is None or (since and str(run.get("started_at") or "") < since):
            continue
        chat = services.conversations.get_conversation(run["conversation_id"]) or {}
        reason = None
        if chat.get("temporary"):
            reason = "temporary_chat"
        elif any(user is not None and user not in owners for user in (run.get("user_id"), chat.get("user_id"))):
            reason = "not_owner"
        if reason:
            skipped[reason] = skipped.get(reason, 0) + 1
            continue
        messages = turn_messages(services.conversations.list_messages(run["conversation_id"]), run.get("request_seq"))
        state = task_store.state(run["id"])
        lines.append(scrubber.any({
            "format": FORMAT, "version": VERSION,
            "id": hashlib.sha256(run["id"].encode()).hexdigest()[:16],
            "conversation": hashlib.sha256(run["conversation_id"].encode()).hexdigest()[:12],
            "label": label.get("label"), "reason": label.get("reason", ""), "previous_label": label.get("previous", ""),
            "after_delivery": label.get("after_delivery") or "unknown",
            "model": label.get("model") or run.get("model"), "status": run.get("status"),
            "started_at": run.get("started_at"), "ended_at": run.get("ended_at"), "steps": run.get("steps"),
            "verification": (state.get("verification") or {}).get("summary") or {},
            "files_changed": state.get("files_changed") or [],
            "messages": messages, "events": _timeline(task_store.events(run["id"])),
        }))
    lines.sort(key=lambda line: str(line.get("started_at") or ""))
    summary = {"format": FORMAT, "version": VERSION, "lines": len(lines), "skipped": skipped,
               "secrets_masked": scrubber.hits,
               "labels": {name: sum(1 for line in lines if line["label"] == name) for name in LABELS},
               "after_delivery": {name: sum(1 for line in lines if line["after_delivery"] == name)
                                  for name in ("accepted", "reopened", "unknown")}}
    return lines, summary
