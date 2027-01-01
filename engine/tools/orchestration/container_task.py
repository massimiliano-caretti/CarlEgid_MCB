"""
container_task: a coding task in N parallel isolated copies of the project, each in a container (or the host sandbox) of
a reusable environment of the project (.carlegid/environment.yaml), run in the background (T46; the runs:
engine/agents/delegation/container_tasks.py, the environments: engine/sandbox/environments).

The tool answers at once; the chat is told when the copies are done (a woken turn with the comparison card: the owner
compares the diffs and test results and applies one, with a restore point). Keyword-only (offered when the request
speaks of containers or environments) and owner-only; asks every time (the dialog names the environment). Refused for
network users, without an open project, in a delegated run and in plan mode; the environment must be valid, its
secrets in the secret store and its isolation available here (detected, never installed).
"""

from __future__ import annotations

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView


class ContainerTaskTool(Tool):
    name = "container_task"
    group = "agents"
    owner_only = True
    keyword_only = True
    description = (
        "Runs a coding task in the background in N isolated copies of the project at once, each in a container of the "
        "project's environment (.carlegid/environment.yaml): best-of-N attempts or independent sub-tasks. You are told "
        "when they finish; the user compares the diffs and applies one."
    )
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True)
    input_schema = {
        "type": "object",
        "properties": {
            "task": {"type": "string", "description": "Self-contained coding task"},
            "attempts": {"type": "integer", "description": "Parallel attempts, 1-4"},
            "tasks": {"type": "array", "items": {"type": "string"}, "description": "Independent sub-tasks, one copy each"},
            "environment": {"type": "string", "default": "default", "description": "Environment name"},
        },
    }

    def permission_summary(self, arguments: dict) -> str:
        subtasks = [str(text) for text in arguments.get("tasks") or [] if str(text).strip()]
        count = len(subtasks) or _attempts(arguments)
        return msg("Run the task in {count} isolated copies of the project at once, in the environment {name} (its "
                   "setup runs once, sandboxed, then cached). Nothing is applied until you choose.\n\n{task}",
                   count=count, name=str(arguments.get("environment") or "default"),
                   task=("\n".join(subtasks) or str(arguments.get("task") or ""))[:1500])

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.agents.delegation import container_tasks
        from engine.agents.delegation.background import controller
        from engine.agents.runs.agent_runs import short_task
        from engine.sandbox.environments import spec as environments
        from engine.tools.orchestration.delegation import isolation_refusal, start_background

        if context.plan_mode:
            return ToolResult.failure("not in plan mode or a read-only turn: the copies write files")
        refusal = isolation_refusal(context) or controller(context.services).refusal("coder", context)
        if refusal:
            return ToolResult.failure(refusal.removeprefix("ERROR: "))
        subtasks = [str(text).strip() for text in arguments.get("tasks") or [] if str(text).strip()]
        task = str(arguments.get("task") or "").strip()
        if not task and not subtasks:
            return ToolResult.failure("empty task: give task (best of N) or tasks (independent sub-tasks)")
        if len(subtasks) > container_tasks.MAX_COPIES:
            return ToolResult.failure(f"at most {container_tasks.MAX_COPIES} sub-tasks at once")
        attempts = _attempts(arguments)
        services: SettingsView = context.services
        try:
            spec = environments.find(context.project_root, str(arguments.get("environment") or "").strip())
            secrets = container_tasks.resolve_secrets(services, spec)
        except environments.EnvironmentUnusable as exc:
            return ToolResult.failure(f"{exc}. The user defines environments in Code project > Environments.")
        problem = container_tasks.isolation_problem(spec, services.settings.agent)
        if problem:
            return ToolResult.failure(problem)
        count = len(subtasks) or attempts
        label = f"containers ({spec.name}) x{count}: {short_task(task or subtasks[0])}"

        async def work(own):
            return await container_tasks.run_container_task(own, spec, secrets, task, attempts, subtasks)

        result = await start_background("coder", task or subtasks[0], context, work, label=label)
        if result.ok:
            result.output += (f" {count} isolated cop{'ies' if count > 1 else 'y'} in environment {spec.name} "
                              f"({'image ' + spec.base if spec.uses_container else 'host sandbox'}, network "
                              f"{spec.network}); the user can stop them from the background tasks.")
        return result


def _attempts(arguments: dict) -> int:
    from engine.agents.delegation.container_tasks import MAX_COPIES

    try:
        value = int(arguments.get("attempts") or 2)
    except (TypeError, ValueError):
        value = 2
    return min(max(value, 1), MAX_COPIES)
