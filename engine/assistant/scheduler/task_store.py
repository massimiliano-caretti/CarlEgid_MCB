"""
Store of the scheduled tasks and of the notifications.

  scheduled_tasks  reminders and tasks for the agent, with schedule and next run
  notifications    messages for the user (reminders fired, tasks completed...)

The user's last decision wins (CRIT-7): every change of the user (update, set_enabled) raises the task's revision. A
run carries the task as it read it; when it ends (mark_run, reschedule with revision=, schedule_next_check) it writes
its own fields (last run, status, chat, state) always, and the schedule's (next run, enabled) only when the revision
is still the one it read: a schedule paused or changed during the run stays as the user left it.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from engine.core.i18n import localization_fields, msg
from engine.core.ids import new_id, utc_now_iso
from engine.assistant.scheduler.schedule_rules import MANUAL_SCHEDULE, describe_schedule, next_run_after, validate_schedule
from engine.storage.database import Database

TASK_KINDS = ("reminder", "agent_task", "recipe", "loop",   # recipe: prompt = the recipe YAML (engine/agents/recipes)
              "callback")                                  # CarlEgid writes first in the chat (scheduler/callbacks.py)
# loop: a prompt repeated in its chat until a condition holds (engine/assistant/scheduler/loops.py)
MAX_ALLOWED_TOOLS = 12
COALESCE_HOURS = 12          # a notice like an unread one of the last hours updates it instead of adding another
# A run's write of the schedule's fields: only when the user changed nothing since the run read the task (CRIT-7).
# Parameters: revision, revision, next_run_at, revision, revision, enabled (revision None = unconditional)
SCHEDULE_IF_SAME = ("next_run_at = CASE WHEN ? IS NULL OR revision = ? THEN ? ELSE next_run_at END, "
                    "enabled = CASE WHEN ? IS NULL OR revision = ? THEN ? ELSE enabled END")


def to_utc_iso(moment: datetime | None) -> str | None:
    """Moments are saved in UTC: comparing the strings stays correct also when daylight saving time changes."""
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds") if moment else None


def _task_to_dict(row) -> dict[str, Any]:
    schedule = json.loads(row["schedule"])
    return {
        "id": row["id"], "user_id": row["user_id"], "title": row["title"], "kind": row["kind"],
        "prompt": row["prompt"], "schedule_type": row["schedule_type"], "schedule": schedule,
        "description": describe_schedule(row["schedule_type"], schedule),
        "next_run_at": row["next_run_at"], "last_run_at": row["last_run_at"], "last_status": row["last_status"],
        "enabled": bool(row["enabled"]), "conversation_id": row["conversation_id"], "created_at": row["created_at"],
        "revision": int(row["revision"]) if "revision" in row.keys() else 0,
        "state": json.loads(row["state"]) if row["state"] else {},
        "allowed_tools": schedule.get("allowed_tools") or [],
        # Automations ("turn this chat into an automation"): linked skill, parameters, delivery of the result
        "skill_id": row["skill_id"],
        **_automation_fields(row["automation"]),
    }


def _automation_fields(raw: str | None) -> dict[str, Any]:
    data = json.loads(raw) if raw else {}
    return {"parameters": data.get("parameters") or [], "delivery": data.get("delivery") or "push",
            "source_conversation_id": data.get("source_conversation_id"),
            # Signed outbound webhooks the automation opted in to (owner only) and the inbound trigger switch
            "webhooks": [str(i) for i in data.get("webhooks") or []],
            "inbound_trigger": bool(data.get("inbound_trigger")),
            # Scheduled recipes: the parameter values and the project folder of the runs
            "recipe_params": data.get("recipe_params") or {}, "recipe_folder": data.get("recipe_folder") or ""}


def _params_json(fields: dict[str, Any]) -> str | None:
    return json.dumps(fields["params"], ensure_ascii=False) if fields else None


def _notification(row) -> dict[str, Any]:
    """A notification for the interface: title_key/body_key (+ params) when the text is translatable (None for plain text)."""
    item = {**dict(row), "read": bool(row["read"])}
    for prefix in ("title_", "body_"):
        raw = item.get(f"{prefix}params")
        try:
            item[f"{prefix}params"] = json.loads(raw) if raw else {}
        except ValueError:                        # damaged value: the stored text is shown
            item[f"{prefix}key"], item[f"{prefix}params"] = None, {}
    return item


class TaskStore:
    def __init__(self, database: Database):
        self._db = database
        self.on_notify = None       # optional callback(user_id, title, body, conversation_id) for every new notification

    @property
    def database(self) -> Database:
        return self._db

    # ------------------------------------------------------------------ #
    # Tasks
    # ------------------------------------------------------------------ #

    def create(self, user_id: str | None, title: str, kind: str, prompt: str, schedule_type: str, schedule: dict,
               allowed_tools: list[str] | None = None, skill_id: str | None = None,
               automation: dict | None = None, allow_recipe: bool = False, allow_loop: bool = False,
               conversation_id: str | None = None) -> dict[str, Any]:
        """
        allowed_tools: tools the unattended task may use without asking (granted by the user when creating the
        task from the interface; never taken from the schedule itself, so the model cannot grant them to itself).
        skill_id / automation: for automations, the skill the task runs and {parameters, delivery, source_conversation_id}.
        conversation_id: the chat the task runs in (a loop runs in the chat it was started from).
        """
        if kind not in TASK_KINDS or (kind == "recipe" and not allow_recipe) or (kind == "loop" and not allow_loop):
            # Recipes (their checks run commands) are scheduled only by the owner's recipe route, loops only by the
            # loop route (engine/assistant/scheduler/loops.py): never by the generic task route or the model's schedule_task tool
            allowed = tuple(k for k in TASK_KINDS if (k != "recipe" or allow_recipe) and (k != "loop" or allow_loop))
            raise ValueError(msg("Invalid kind: {kind} (allowed: {allowed})", kind=kind, allowed=", ".join(allowed)))
        if kind == "callback" and not conversation_id:
            raise ValueError(msg("A callback needs the chat it was asked in"))
        schedule = validate_schedule(schedule_type, schedule)
        if allowed_tools:
            schedule["allowed_tools"] = [str(name) for name in allowed_tools][:MAX_ALLOWED_TOOLS]
        first = next_run_after(schedule_type, schedule, datetime.now().astimezone())
        if first is None and schedule_type != MANUAL_SCHEDULE:
            raise ValueError(msg("The given date has already passed"))
        task_id = new_id()
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT INTO scheduled_tasks (id, user_id, title, kind, prompt, schedule_type, schedule,
                                                next_run_at, enabled, created_at, skill_id, automation, conversation_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)""",
                (task_id, user_id, title.strip()[:120], kind, prompt.strip(), schedule_type, json.dumps(schedule),
                 to_utc_iso(first), utc_now_iso(), skill_id, json.dumps(automation) if automation else None,
                 conversation_id),
            )
        return self.get(task_id)

    def update(self, task_id: str, title: str, prompt: str, schedule_type: str, schedule: dict,
               allowed_tools: list[str] | None = None, automation: dict | None = None) -> dict[str, Any] | None:
        """Edits a task (used by the automations): the next run is recomputed, a paused task stays paused."""
        task = self.get(task_id)
        if not task:
            return None
        if task["kind"] == "recipe":                # its prompt is the recipe: replaced only by scheduling it again
            raise ValueError(msg("A scheduled recipe cannot be edited: delete it and schedule it again"))
        schedule = validate_schedule(schedule_type, schedule)
        if allowed_tools:
            schedule["allowed_tools"] = [str(name) for name in allowed_tools][:MAX_ALLOWED_TOOLS]
        following = next_run_after(schedule_type, schedule, datetime.now().astimezone()) if task["enabled"] else None
        if task["enabled"] and following is None and schedule_type != MANUAL_SCHEDULE:
            raise ValueError(msg("The given date has already passed"))
        with self._db.transaction() as conn:
            conn.execute(
                """UPDATE scheduled_tasks SET title = ?, prompt = ?, schedule_type = ?, schedule = ?, next_run_at = ?,
                       state = NULL, automation = COALESCE(?, automation), revision = revision + 1 WHERE id = ?""",
                (title.strip()[:120], prompt.strip(), schedule_type, json.dumps(schedule), to_utc_iso(following),
                 json.dumps(automation) if automation else None, task_id),
            )
        return self.get(task_id)

    def record_run(self, task_id: str, status: str, conversation_id: str | None = None) -> None:
        """A run started by hand ("Run now"): outcome and chat are saved, the schedule does not move."""
        with self._db.transaction() as conn:
            conn.execute(
                """UPDATE scheduled_tasks SET last_run_at = ?, last_status = ?, conversation_id = COALESCE(?, conversation_id)
                   WHERE id = ?""",
                (utc_now_iso(), status[:300], conversation_id, task_id),
            )

    def mark_started(self, task_id: str, status: str, conversation_id: str | None = None) -> None:
        """A run begins: its status and its chat, before anything is done (cut_runs.py); the schedule does not move."""
        with self._db.transaction() as conn:
            conn.execute("UPDATE scheduled_tasks SET last_status = ?, conversation_id = COALESCE(?, conversation_id) "
                         "WHERE id = ?", (status, conversation_id, task_id))

    def settle_cut_runs(self, running: str, status: str) -> None:
        """At start: the runs left `running` that are not due again (those are taken up by their next run)."""
        with self._db.transaction() as conn:
            conn.execute("UPDATE scheduled_tasks SET last_status = ? WHERE last_status = ? AND NOT "
                         "(enabled = 1 AND next_run_at IS NOT NULL AND next_run_at <= ?)",
                         (status, running, to_utc_iso(datetime.now().astimezone())))

    def get(self, task_id: str) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM scheduled_tasks WHERE id = ?", (task_id,))
        return _task_to_dict(rows[0]) if rows else None

    def list(self, user_id: str | None) -> list[dict[str, Any]]:
        rows = self._db.query("SELECT * FROM scheduled_tasks WHERE user_id IS ? ORDER BY enabled DESC, next_run_at", (user_id,))
        return [_task_to_dict(r) for r in rows]

    def due(self, now: datetime) -> list[dict[str, Any]]:
        rows = self._db.query(
            "SELECT * FROM scheduled_tasks WHERE enabled = 1 AND next_run_at IS NOT NULL AND next_run_at <= ?",
            (to_utc_iso(now),),
        )
        return [_task_to_dict(r) for r in rows]

    def mark_run(self, task: dict, status: str, conversation_id: str | None = None) -> None:
        """Records the run and computes the next one ('once' tasks are disabled)."""
        now = datetime.now().astimezone()
        # A "once" task never repeats, even if it ran before the scheduled time
        following = None if task["schedule_type"] == "once" else next_run_after(task["schedule_type"], task["schedule"], now)
        revision = task.get("revision")
        with self._db.transaction() as conn:
            conn.execute(
                f"""UPDATE scheduled_tasks SET last_run_at = ?, last_status = ?,
                        conversation_id = COALESCE(?, conversation_id), {SCHEDULE_IF_SAME} WHERE id = ?""",
                (to_utc_iso(now), status[:300], conversation_id, revision, revision, to_utc_iso(following), revision,
                 revision, 1 if following or task["schedule_type"] == MANUAL_SCHEDULE else 0, task["id"]),
            )

    def reschedule(self, task_id: str, moment: datetime | None, status: str, state: dict | None = None,
                   revision: int | None = None, user: bool = False) -> None:
        """A run that decides its own next time (loops): None = no more runs (the task is disabled). revision: the
        one the run read (its next time is not written over a newer change of the user); None = unconditional.
        user: the user's own decision (stop, pause, resume): it raises the revision."""
        bump = ", revision = revision + 1" if user else ""
        with self._db.transaction() as conn:
            conn.execute(
                f"""UPDATE scheduled_tasks SET last_run_at = ?, last_status = ?, state = COALESCE(?, state),
                        {SCHEDULE_IF_SAME}{bump} WHERE id = ?""",
                (utc_now_iso(), status[:300], json.dumps(state) if state is not None else None, revision, revision,
                 to_utc_iso(moment), revision, revision, 1 if moment else 0, task_id),
            )

    def set_state(self, task_id: str, state: dict) -> None:
        """Remembers what an event trigger has already seen."""
        with self._db.transaction() as conn:
            conn.execute("UPDATE scheduled_tasks SET state = ? WHERE id = ?", (json.dumps(state), task_id))

    def schedule_next_check(self, task: dict) -> None:
        """An event task that found nothing: only the time of the next check moves forward."""
        following = next_run_after(task["schedule_type"], task["schedule"], datetime.now().astimezone())
        revision = task.get("revision")
        with self._db.transaction() as conn:
            conn.execute("UPDATE scheduled_tasks SET next_run_at = ? WHERE id = ? AND (? IS NULL OR revision = ?)",
                         (to_utc_iso(following), task["id"], revision, revision))

    def set_enabled(self, task_id: str, enabled: bool) -> dict[str, Any] | None:
        task = self.get(task_id)
        if not task:
            return None
        following = next_run_after(task["schedule_type"], task["schedule"], datetime.now().astimezone()) if enabled else None
        with self._db.transaction() as conn:
            conn.execute("UPDATE scheduled_tasks SET enabled = ?, next_run_at = ?, revision = revision + 1 WHERE id = ?",
                         (1 if enabled and (following or task["schedule_type"] == MANUAL_SCHEDULE) else 0,
                          to_utc_iso(following), task_id))
        return self.get(task_id)

    def delete(self, task_id: str, user_id: str | None) -> bool:
        with self._db.transaction() as conn:
            return conn.execute("DELETE FROM scheduled_tasks WHERE id = ? AND user_id IS ?", (task_id, user_id)).rowcount > 0

    # ------------------------------------------------------------------ #
    # Notifications
    # ------------------------------------------------------------------ #

    def notify(self, user_id: str | None, title: str, body: str, conversation_id: str | None = None, push: bool = True,
               coalesce: bool = True) -> str:
        """
        push=False: only in the interface (an automation whose delivery is "notification").
        A msg() title or body also keeps its template and parameters, so the interface shows it in the language
        selected when it is read; free text (model output, task titles) is stored as it is.
        coalesce=False: always a notice of its own (one its owner removes later, delete_notification).
        Returns the notification's id (the one brought up to date, when coalesced).
        """
        title_i18n, body_i18n = localization_fields(title), localization_fields(body)
        now = utc_now_iso()
        since = (datetime.fromisoformat(now) - timedelta(hours=COALESCE_HOURS)).isoformat(timespec="seconds")
        with self._db.transaction() as conn:
            # The same notice still unread from the last hours is brought up to date, not repeated (measured: 59 unread,
            # most of them the same temperature warning: the bell said 9+ and the list buried the rest). Only the
            # engine's own notices (a msg() title with its template): an automation's report or another free-text result
            # is new content every time and is never folded into the previous one
            same = conn.execute(
                "SELECT id FROM notifications WHERE read = 0 AND title = ? AND title_key = ? AND user_id IS ? "
                "AND conversation_id IS ? AND created_at >= ? ORDER BY created_at DESC LIMIT 1",
                (title[:200], title_i18n.get("key"), user_id, conversation_id, since)).fetchone() \
                if coalesce and title_i18n.get("key") else None
            if same is not None:
                conn.execute("UPDATE notifications SET body = ?, created_at = ?, body_key = ?, body_params = ? WHERE id = ?",
                             (body[:2000], now, body_i18n.get("key"), _params_json(body_i18n), same[0]))
                return same[0]                                  # already told (and pushed) once
            notification_id = new_id()
            conn.execute(
                "INSERT INTO notifications (id, user_id, title, body, conversation_id, created_at, read, "
                "title_key, title_params, body_key, body_params) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)",
                (notification_id, user_id, title[:200], body[:2000], conversation_id, now,
                 title_i18n.get("key"), _params_json(title_i18n), body_i18n.get("key"), _params_json(body_i18n)),
            )
        if self.on_notify and push:            # e.g. Web Push to the user's devices
            self.on_notify(user_id, title, body, conversation_id)
        return notification_id

    def delete_notification(self, notification_id: str) -> None:
        """Removes a notice whose subject is over (a graph pause answered, expired or withdrawn)."""
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM notifications WHERE id = ?", (notification_id,))

    def delete_notices(self, title_key: str, keep: set[str] | frozenset[str] = frozenset()) -> int:
        """Removes the notices of one msg() title template but `keep` (notices left by an engine that stopped)."""
        with self._db.transaction() as conn:
            rows = conn.execute("SELECT id FROM notifications WHERE title_key = ?", (title_key,)).fetchall()
            stale = [(row[0],) for row in rows if row[0] not in keep]
            conn.executemany("DELETE FROM notifications WHERE id = ?", stale)
        return len(stale)

    def notifications(self, user_id: str | None, unread_only: bool = False, limit: int = 50) -> list[dict[str, Any]]:
        sql = "SELECT * FROM notifications WHERE user_id IS ?" + (" AND read = 0" if unread_only else "")
        rows = self._db.query(sql + " ORDER BY created_at DESC LIMIT ?", (user_id, limit))
        return [_notification(r) for r in rows]

    def mark_notifications_read(self, user_id: str | None, notification_ids: list[str] | None = None) -> None:
        with self._db.transaction() as conn:
            if notification_ids:
                conn.executemany("UPDATE notifications SET read = 1 WHERE id = ? AND user_id IS ?", [(i, user_id) for i in notification_ids])
            else:
                conn.execute("UPDATE notifications SET read = 1 WHERE user_id IS ?", (user_id,))
