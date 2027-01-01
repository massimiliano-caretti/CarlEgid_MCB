"""
The projects run by agents in CarlEgid's main database (tables of migration step 37, main_migrations_more.py):
agent_projects, agent_project_tasks, agent_project_decisions. Everything a project is lives here, so it survives a
closed chat and an engine restart; the coordinator writes every change of a task at once.

Every read is scoped to an account: `user_id` (None = this computer with nobody signed in) must match the project's,
so an account never sees, runs or changes another's projects.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from engine.agents.projects.model import Decision, Project, Task
from engine.core.ids import new_id, utc_now_iso

if TYPE_CHECKING:
    from engine.core.service_views import ConversationStorage

PROJECT_JSON = ("permissions", "budget", "spent", "integration")
TASK_JSON = {"depends": "depends", "files": "files", "tools": "tools", "budget": "budget", "success": "success",
             "brief": "brief", "result": "result", "spent": "spent"}
TASK_COLUMNS = ("project_id", "id", "seq", "title", "goal", "role", "depends_json", "files_json", "tools_json",
                "budget_json", "success_json", "side_effects", "status", "assignee", "note", "replans", "brief_json",
                "result_json", "spent_json", "created_at", "updated_at", "started_at", "ended_at")
MAX_DECISIONS = 200
MAX_LIST = 100


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _load(text: Any, default: Any) -> Any:
    try:
        value = json.loads(text) if text else default
    except (TypeError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


def _project(row: Any) -> Project:
    data = dict(row)
    for name in PROJECT_JSON:
        data[name] = _load(data.pop(f"{name}_json", ""), {})
    return Project.from_dict(data)


def _task(row: Any) -> Task:
    data = dict(row)
    for name in TASK_JSON:
        default: Any = {} if name in ("budget", "brief", "result", "spent") else []
        data[name] = _load(data.pop(f"{name}_json", ""), default)
    data["side_effects"] = bool(data.get("side_effects"))
    return Task.from_dict(data)


def _task_values(task: Task) -> tuple:
    data = task.to_dict()
    return (task.project_id, task.id, task.seq, task.title, task.goal, task.role, _dump(data["depends"]),
            _dump(data["files"]), _dump(data["tools"]), _dump(data["budget"]), _dump(data["success"]),
            int(task.side_effects), task.status, task.assignee, task.note[:1000], task.replans, _dump(data["brief"]),
            _dump(data["result"]), _dump(data["spent"]), task.created_at, task.updated_at, task.started_at,
            task.ended_at)


class ProjectStore:
    def __init__(self, database: Any):
        self.database = database
        self.long_runs: Any = None          # the long runs' rows (long_run.LongRunStore) when the switch is on: views

    # ------------------------------------------------------------------ projects
    def create(self, project: Project, tasks: list[Task]) -> Project:
        now = utc_now_iso()
        project.id = project.id or new_id()
        project.created_at = project.updated_at = now
        data = project.to_dict()
        with self.database.transaction() as connection:
            connection.execute(
                "INSERT INTO agent_projects (id, user_id, title, goal, folder, conversation_id, model, status, note, "
                "snapshot, permissions_json, budget_json, spent_json, integration_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (project.id, project.user_id, project.title, project.goal, project.folder, project.conversation_id,
                 project.model, project.status, project.note, project.snapshot, *(_dump(data[name])
                                                                                  for name in PROJECT_JSON),
                 now, now))
            for task in tasks:
                task.project_id, task.created_at, task.updated_at = project.id, now, now
                connection.execute(f"INSERT INTO agent_project_tasks ({', '.join(TASK_COLUMNS)}) VALUES "
                                   f"({', '.join('?' for _ in TASK_COLUMNS)})", _task_values(task))
        return project

    def get(self, project_id: str, user_id: str | None) -> Project | None:
        rows = self.database.query("SELECT * FROM agent_projects WHERE id = ? AND user_id IS ?",
                                   (str(project_id or ""), user_id))
        return _project(rows[0]) if rows else None

    def load(self, project_id: str) -> Project | None:
        """Unscoped (the coordinator, which a scoped route started)."""
        rows = self.database.query("SELECT * FROM agent_projects WHERE id = ?", (str(project_id or ""),))
        return _project(rows[0]) if rows else None

    def list(self, user_id: str | None, limit: int = MAX_LIST) -> list[Project]:
        rows = self.database.query("SELECT * FROM agent_projects WHERE user_id IS ? ORDER BY updated_at DESC LIMIT ?",
                                   (user_id, max(1, min(int(limit), MAX_LIST))))
        return [_project(row) for row in rows]

    def ids_of(self, user_id: str | None) -> list[str]:
        """Every project id of the account (unlimited: the account's deletion)."""
        return [row["id"] for row in self.database.query("SELECT id FROM agent_projects WHERE user_id IS ?",
                                                         (user_id,))]

    def save_project(self, project: Project) -> None:
        project.updated_at = utc_now_iso()
        data = project.to_dict()
        with self.database.transaction() as connection:
            connection.execute(
                "UPDATE agent_projects SET title = ?, goal = ?, folder = ?, conversation_id = ?, model = ?, "
                "status = ?, note = ?, snapshot = ?, permissions_json = ?, budget_json = ?, spent_json = ?, "
                "integration_json = ?, "
                "updated_at = ? WHERE id = ?",
                (project.title, project.goal, project.folder, project.conversation_id, project.model, project.status,
                 project.note[:1000], project.snapshot, *(_dump(data[name]) for name in PROJECT_JSON),
                 project.updated_at, project.id))

    def delete(self, project_id: str) -> None:
        with self.database.transaction() as connection:
            for table in ("agent_project_tasks", "agent_project_decisions"):
                connection.execute(f"DELETE FROM {table} WHERE project_id = ?", (project_id,))
            connection.execute("DELETE FROM agent_projects WHERE id = ?", (project_id,))
            from engine.agents.projects.long_run import forget

            forget(connection, project_id)                  # a long run's checkpoint (A63-01) goes with it

    # ------------------------------------------------------------------ tasks
    def tasks(self, project_id: str) -> list[Task]:
        rows = self.database.query("SELECT * FROM agent_project_tasks WHERE project_id = ? ORDER BY seq",
                                   (project_id,))
        return [_task(row) for row in rows]

    def task(self, project_id: str, task_id: str) -> Task | None:
        rows = self.database.query("SELECT * FROM agent_project_tasks WHERE project_id = ? AND id = ?",
                                   (project_id, task_id))
        return _task(rows[0]) if rows else None

    def save_task(self, task: Task) -> None:
        task.updated_at = utc_now_iso()
        names = [column for column in TASK_COLUMNS if column not in ("project_id", "id", "created_at")]
        values = dict(zip(TASK_COLUMNS, _task_values(task)))
        with self.database.transaction() as connection:
            connection.execute(f"UPDATE agent_project_tasks SET {', '.join(f'{n} = ?' for n in names)} "
                               "WHERE project_id = ? AND id = ?",
                               (*(values[name] for name in names), task.project_id, task.id))

    def replace_tasks(self, project_id: str, removed: list[str], changed: list[Task], added: list[Task]) -> None:
        """A replanned branch, in one transaction: the removed tasks go, the changed ones are saved, the new ones
        are added."""
        now = utc_now_iso()
        with self.database.transaction() as connection:
            for task_id in removed:
                connection.execute("DELETE FROM agent_project_tasks WHERE project_id = ? AND id = ?",
                                   (project_id, task_id))
            for task in [*changed, *added]:
                task.project_id, task.updated_at = project_id, now
                task.created_at = task.created_at or now
                connection.execute(f"INSERT OR REPLACE INTO agent_project_tasks ({', '.join(TASK_COLUMNS)}) VALUES "
                                   f"({', '.join('?' for _ in TASK_COLUMNS)})", _task_values(task))

    # ------------------------------------------------------------------ the decisions log
    def log(self, project_id: str, who: str, kind: str, text: str, why: str = "", task_id: str = "") -> Decision:
        decision = Decision(project_id, str(who)[:60], str(kind)[:30], " ".join(str(text).split())[:1000],
                            " ".join(str(why or "").split())[:1000], str(task_id or ""), utc_now_iso())
        with self.database.transaction() as connection:
            cursor = connection.execute(
                "INSERT INTO agent_project_decisions (project_id, at, who, kind, text, why, task_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (project_id, decision.at, decision.who, decision.kind, decision.text, decision.why, decision.task_id))
            decision.seq = int(cursor.lastrowid or 0)
        return decision

    def decisions(self, project_id: str, limit: int = MAX_DECISIONS) -> list[Decision]:
        rows = self.database.query("SELECT * FROM agent_project_decisions WHERE project_id = ? ORDER BY seq DESC "
                                   "LIMIT ?", (project_id, max(1, min(int(limit), MAX_DECISIONS))))
        return [Decision(**{key: row[key] for key in row.keys()}) for row in reversed(rows)]


def project_store(services: "ConversationStorage") -> ProjectStore:
    """The store over the engine's main database (no state of its own: one per call costs nothing)."""
    return ProjectStore(services.database)
