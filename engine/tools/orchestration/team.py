"""
team_task and project_knowledge tools.

  team_task          minimal role-based team for large multi-file work (agents/team_mode.py): explorer ->
                     implementer(s) in isolated worktrees (file ownership per part) -> tester -> reviewer; the diff is
                     merged into the project only when the verification passes and the reviewer has no confirmed high
                     finding. Opt-in per task: the call asks for permission.
  project_knowledge  proposes the engineering knowledge of the open project (coding/project_knowledge.py): a generated
                     or refreshed knowledge file, a decision or an incident. It never writes: the user confirms the
                     diff on the card.
"""

from __future__ import annotations

from engine.core.i18n import msg
from engine.tools.framework.base import PROJECT_EDITS, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec
from engine.core.service_views import PermissionsSandbox

_ENTRY = {"type": "string", "description": "decision / incident: one line, what was decided or what broke and why "
                                           "(add the date if useful; cut to 400 characters)"}


class TeamTaskTool(Tool):
    name = "team_task"
    project_writes = PROJECT_EDITS        # merges the team's diff into the project (delegation/writers.py)
    group = "code"
    description = (
        "TEAM MODE for a LARGE multi-file task (only if the user asks or the work spans many files): an explorer, "
        "implementers in ISOLATED copies (each part OWNS its files), a tester and a reviewer, one after another (slow). "
        "The diff is merged (restore point) only if the tests passed and the review found nothing high. Asks first. "
        "Several attempts at one task: arena."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "goal": {"type": "string", "description": "Self-contained work description"},
            "parts": {"type": "array", "description": "Parts (max 3), disjoint files",
                      "items": {"type": "object", "required": ["files"], "properties": {
                          "name": {"type": "string", "description": "Name"},
                          "description": {"type": "string", "description": "Its job"},
                          "files": {"type": "array", "items": {"type": "string"},
                                    "description": "Paths, folders or globs"}}}},
            "test_command": {"type": "string", "description": "Test command (empty: detected)"},
        },
        "required": ["goal"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return True                                    # opt-in per task; it may write the merged diff into the project

    def permission_summary(self, arguments: dict) -> str:
        parts = arguments.get("parts") or []
        names = ", ".join(str(p.get("name") or "?") for p in parts if isinstance(p, dict))
        return msg("Run a team task (explorer, implementer{parts}, tester, reviewer in isolated copies of the project). "
                   "The result is merged into the project, with a restore point, only if the tests pass and the review "
                   "finds no confirmed high problem.\n\n{goal}",
                   parts=f" x{len(parts)}: {names}" if parts else "", goal=str(arguments.get("goal", ""))[:1500])

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.agents.specialists.team_mode import DEFAULT_MAX_PARTS, TeamError, parse_parts, run_team

        if context.restricted or not context.computer_access:
            return ToolResult.failure("the team mode needs access to the computer")
        if context.agent_label:
            return ToolResult.failure("a team task can be started only by the main agent")
        goal = str(arguments.get("goal") or "").strip()
        if not goal:
            return ToolResult.failure("empty goal")
        if context.project_root is None:
            return ToolResult.failure("no project open: open it with open_project first (the team works on copies of it)")
        from engine.agents.strategy.selector.gate import extra_agent_refusal
        refusal = extra_agent_refusal(context, "team")        # LAB-2c: only the lab's A/B arm "unused" refuses it
        if refusal:
            return ToolResult.failure(refusal)
        services: PermissionsSandbox = context.services
        limit = int(getattr(services.settings.agent, "team_max_parts", DEFAULT_MAX_PARTS) or DEFAULT_MAX_PARTS)
        try:
            parts = parse_parts(arguments.get("parts"), limit)
            outcome = await run_team(context, goal, parts, test_command=str(arguments.get("test_command") or "").strip())
        except TeamError as exc:
            return ToolResult.failure(str(exc))
        result = ToolResult(outcome.summary(), ok=outcome.merged or bool(outcome.changed) and not outcome.conflicts,
                            cards=[outcome.card()])
        if outcome.merged:
            services.file_reads.forget_conversation(context.conversation_id)
        return result


class ProjectKnowledgeTool(Tool):
    name = "project_knowledge"
    group = "code"
    description = (
        "Proposes (as a diff the user confirms) updates to the open project's knowledge base (.carlegid/knowledge.md):"
        " 'generate' rebuilds it from the code; 'decision' / 'incident' adds one entry. When the user asks to "
        "document the project, or after an important decision or regression."
    )
    operation_key = "action"
    operations = {
        "generate": OperationSpec("Build or refresh the whole knowledge base from the code and propose the diff"),
        "decision": OperationSpec("Propose one entry for the Decisions section", {
            "type": "object", "properties": {"text": _ENTRY}, "required": ["text"]}),
        "incident": OperationSpec("Propose one entry for the Incidents section", {
            "type": "object", "properties": {"text": _ENTRY}, "required": ["text"]}),
    }
    input_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(operations), "default": "generate", "description": "Action"},
            "text": {**_ENTRY, "description": "The entry, one line"},
        },
    }
    annotations = ToolAnnotations(destructive_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding.turn.project_knowledge import propose_entry, propose_generation

        if context.project_root is None:
            return ToolResult.failure("no project open")
        if context.restricted:
            return ToolResult.failure("not available from the network")
        action = str(arguments.get("action") or "generate")
        if action == "generate":
            proposal = await propose_generation(context.services, context.project_root, context.user_id,
                                                context.conversation_id, emit=None, model_name=context.model_name)
            if proposal is None:
                return ToolResult("The knowledge base is already up to date: nothing to propose.")
            from engine.memory.proposals import proposal_card
            return ToolResult(f"Proposed {proposal['target_label']} (NOT written yet: the user confirms the diff on the "
                              f"card).\n\n{proposal['diff'][:3000]}", cards=[proposal_card(proposal)])
        if action in ("decision", "incident"):
            text = str(arguments.get("text") or "").strip()
            if not text:
                return ToolResult.failure("empty text")
            proposal = await propose_entry(context.services, context.project_root,
                                           "Decisions" if action == "decision" else "Incidents", text, context.user_id,
                                           context.conversation_id, emit=None, reason=f"{action} proposed by the agent")
            if proposal is None:
                return ToolResult("Already in the knowledge base (or already proposed).")
            from engine.memory.proposals import proposal_card
            return ToolResult("Proposed (the user confirms it on the card).", cards=[proposal_card(proposal)])
        return ToolResult.failure(f"unknown action {action}")
