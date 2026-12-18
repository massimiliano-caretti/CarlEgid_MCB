"""
arena tool: several complete attempts at a coding task, each in an isolated copy of the project.

  run      N attempts (2-4) of a coder agent, one after another, each in its own worktree with a
           different approach; every attempt is scored (tests, lint, diff size, judge) and the
           ranked list with the diffs is returned. NOTHING is applied: the user picks one from
           the Arena card in the chat (or asks the agent to apply it)
  apply    applies an attempt to the real project, with a restore point (undo_changes reverts it);
           always asks for permission
  discard  forgets the attempts of an arena
  status   shows the ranked attempts again
  integrate  the patch integrator's real integration in its own turn (engine/agents/roles/integrate_turn.py): the
           workers' patches of the user's ```patches``` block combined in the open project by code (ownership, git
           apply in order, the checks, everything rolled back on a conflict or a failing check), with a restore
           point; always asks for permission, like any edit
  merge    the chat's isolated runs ready for its project merged into it one at a time (engine/agents/delegation/
           run_merge.py, SG-7): conflicts resolved keeping both intents, the touched files' tests after each run, a
           run that breaks them rolled back; one restore point; always asks for permission

See agents/arena_runner.py and coding/arena.py.
"""

from __future__ import annotations

from engine.coding.strategies.arena import ArenaError, arena_card, arena_store
from engine.core.i18n import msg
from engine.tools.framework.base import PROJECT_EDITS, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, brief_properties
from engine.core.service_views import SettingsView

_TASK = {"type": "string", "description": "run: the complete, self-contained coding task (goal, files, constraints)"}
_ATTEMPTS = {"type": "integer", "default": 3, "description": "run: number of attempts, 2-4 (other values are clamped; "
                                                             "fewer, or none, when the turn's time budget is short)"}
_TEST_COMMAND = {"type": "string", "description": "run: shell command that runs the tests in each copy (sandboxed); "
                                                  "empty: the project's tests are detected"}
_TEST_TARGET = {"type": "string", "description": "run, only without test_command: which detected tests to run, e.g. "
                                                 "'tests/test_api.py'"}
_ARENA_ID = {"type": "string", "description": "apply/discard/status: the arena id from the run's result (same chat)"}
_ATTEMPT = {"type": "integer", "description": "apply: the attempt's number as the result shows it ('Attempt 2')"}
_MERGE_IDS = {"type": "string", "description": "merge: the ids of the isolated runs to merge, comma-separated, in "
                                               "that order (empty: every ready run of this chat, those sharing no "
                                               "file first)"}


class ArenaTool(Tool):
    name = "arena"
    project_writes = PROJECT_EDITS        # apply: writes an attempt's diff into the project (delegation/writers.py)
    group = "code"
    description = (
        "Tries one coding task 2-4 times, each by a coder in an ISOLATED project copy with its own approach, then "
        "ranks the attempts (tests, lint, diff size, judgement) with their diffs. Nothing is applied: the user picks "
        "one, or action='apply' writes it (asks; undoable). When asked for several attempts, or for a hard task; "
        "large multi-file work: team_task. Slow: minutes per attempt."
    )
    operation_key = "action"
    operations = {
        "run": OperationSpec("Run the attempts and return the ranked list (nothing applied)", {
            "type": "object", "required": ["task"],
            "properties": {"task": _TASK, "attempts": _ATTEMPTS, "test_command": _TEST_COMMAND,
                           "test_target": _TEST_TARGET}}),
        "apply": OperationSpec("Write one attempt into the project (permission dialog, restore point)", {
            "type": "object", "properties": {"arena_id": _ARENA_ID, "attempt": _ATTEMPT},
            "required": ["arena_id", "attempt"]}),
        "discard": OperationSpec("Drop every attempt of the arena (the project is unchanged)", {
            "type": "object", "properties": {"arena_id": _ARENA_ID}, "required": ["arena_id"]}),
        "status": OperationSpec("Show the ranked attempts again", {
            "type": "object", "properties": {"arena_id": _ARENA_ID}, "required": ["arena_id"]}),
        "integrate": OperationSpec(
            "Patch integrator: combine the workers' patches of the user's ```patches``` block in the project by code "
            "(ownership, git apply in order, the checks, rollback on a conflict or a failing check); asks first", {
                "type": "object", "properties": {"test_command": {
                    "type": "string", "description": "integrate: the check to run on the combined tree (empty: the "
                                                     "project's tests)"}}}),
        "merge": OperationSpec(
            "Merge the chat's isolated runs into the project one at a time: conflicts resolved keeping both intents, "
            "the touched files' tests after each, a run that breaks them undone; asks first", {
                "type": "object", "properties": {"arena_id": _MERGE_IDS}}),
    }
    input_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(operations), "default": "run", "description": "Action"},
            # short descriptions here; the catalogue keeps the detailed ones (find_tools 'arena <action>')
            **brief_properties({"task": _TASK, "attempts": _ATTEMPTS, "test_command": _TEST_COMMAND,
                                "test_target": _TEST_TARGET, "arena_id": _ARENA_ID, "attempt": _ATTEMPT}, {
                "task": "Self-contained coding task", "attempts": "2-4, clamped", "test_command": "Test command",
                "test_target": "Detected tests to run", "arena_id": "From the run", "attempt": "Attempt number"}),
        },
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return str(arguments.get("action") or "run") in ("apply", "integrate", "merge")   # writes into the project

    def permission_summary(self, arguments: dict) -> str:
        action = str(arguments.get("action") or "run")
        if action == "apply":
            return msg("Apply attempt {attempt} of the arena to the project (a restore point is created, "
                       "undo_changes can revert it)", attempt=arguments.get("attempt"))
        if action == "run":
            return msg("Run an arena: several attempts of the task, each in an isolated copy of the project.\n\n{task}",
                       task=str(arguments.get("task", ""))[:1500])
        if action == "integrate":
            return msg("Combine the workers' patches in the project (restore point first, all undone if a check fails)")
        if action == "merge":
            return msg("Merge the isolated runs of this chat into the project one at a time (a restore point first; a "
                       "run whose merge breaks the tests is undone)")
        return msg("Arena: {action}", action=action)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        if context.restricted or not context.computer_access:
            return ToolResult.failure("the arena needs access to the computer")
        action = str(arguments.get("action") or "run")
        if action == "run":
            return await self._run(arguments, context)
        if action == "integrate":
            return await self._integrate(arguments, context)
        if action == "merge":
            return await self._merge(arguments, context)
        if action not in self.operations:                # never a silent status for a mistyped action
            return ToolResult.failure(f"unknown action {action!r}: one of {', '.join(self.operations)}")
        store = arena_store(context.services)
        record = store.get(str(arguments.get("arena_id") or "").strip())
        if not record or record.conversation_id != context.conversation_id:
            return ToolResult.failure("arena not found in this chat (arena_id from the result of the run)")
        from engine.agents.specialists.arena_runner import arena_summary

        services: SettingsView = context.services
        limit = services.settings.agent.max_tool_output_chars
        try:
            if action == "apply":
                if not context.project_root or str(context.project_root.resolve()) != record.project_root:
                    return ToolResult.failure(f"the project open in this chat is not the one of the arena ({record.project_root})")
                number = int(arguments.get("attempt") or 0)
                written = store.apply(context.services, record, number)
                return ToolResult(f"Attempt {number} applied to {record.project_root} (restore point "
                                  f"{record.checkpoint_id}, undo_changes reverts it). Changed files:\n"
                                  + "\n".join(f"- {path}" for path in written))
            if action == "discard":
                store.discard(record)
                return ToolResult("All the attempts of the arena were discarded: the project is unchanged.")
        except ArenaError as exc:
            return ToolResult.failure(str(exc))
        except (TypeError, ValueError) as exc:
            return ToolResult.failure(f"invalid arguments: {exc}")
        return ToolResult(f"Status: {record.status}\n" + arena_summary(record, limit), cards=[arena_card(record)])

    async def _merge(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.agents.delegation.run_merge import NothingToMerge, merge_in_chat

        chosen = [part.strip() for part in str(arguments.get("arena_id") or "").split(",") if part.strip()]
        try:
            report = await merge_in_chat(context, chosen or None)
        except NothingToMerge as exc:
            return ToolResult.failure(str(exc))
        return ToolResult(report.text(), ok=bool(report.merged))

    async def _integrate(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.agents.roles.integrate_turn import IntegrationRefused, integrate_in_turn, report_text

        try:
            report = await integrate_in_turn(context, str(arguments.get("test_command") or ""))
        except IntegrationRefused as exc:
            return ToolResult.failure(str(exc))
        return ToolResult(report_text(report), ok=report.ok)

    async def _run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.agents.specialists.arena_runner import arena_summary, clamp_attempts, run_arena

        task = str(arguments.get("task", "")).strip()
        if not task:
            return ToolResult.failure("empty task")
        if context.project_root is None:
            return ToolResult.failure("no project open: open it with open_project first (the arena works on copies of it)")
        if context.agent_label:
            return ToolResult.failure("the arena can be started only by the main agent")
        from engine.agents.strategy.selector.gate import extra_agent_refusal
        refusal = extra_agent_refusal(context, "arena")       # LAB-2: measured not to pay its cost on this model
        if refusal:
            return ToolResult.failure(refusal)
        count = clamp_attempts(arguments.get("attempts"))
        budget = getattr(context, "strategy_budget", None)
        if budget is not None and hasattr(budget, "arena"):
            # Gated like best-of-N and the tree search: several full attempts must fit in the time left of the turn
            count = budget.arena(count)
            if count < 2:
                return ToolResult("Arena skipped: not enough time left in this turn for several full attempts "
                                  "(strategy budget). Continue with a single attempt in the project.")
        await context.status(msg("Arena: preparing {count} isolated copies of the project", count=count))
        record = await run_arena(context, task, count, str(arguments.get("test_command") or "").strip(),
                                 str(arguments.get("test_target") or "").strip())
        services: SettingsView = context.services
        limit = services.settings.agent.max_tool_output_chars
        return ToolResult(arena_summary(record, limit), ok=record.status == "ready", cards=[arena_card(record)])
