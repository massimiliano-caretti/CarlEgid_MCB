"""
Meta-tool: search and enable tools not yet available in this turn.

The model receives only a subset of the tools (see agents/tool_selector.py);
with find_tools it can discover others ("email", "calendar", "git", "music"...) and
enable them for the next steps.
"""

from __future__ import annotations

from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
# ask_user lives in its own module; its names stay importable from here
from engine.tools.orchestration.ask_user import (  # noqa: F401
    MAX_PREVIEW_CHARS, MAX_PREVIEW_LINES, PREVIEWS_PROPERTY, AskUserTool, clean_previews, previews_enabled, with_previews,
)
from engine.core.service_views import AgentCatalogue, ToolCatalogue


class FindToolsTool(Tool):
    name = "find_tools"
    read_only = True
    group = "agents"
    description = (
        "Searches ALL the available tools (beyond the ones you see now) and ENABLES them for the next steps. "
        "Use it when you need a capability you cannot find: e.g. 'email', 'calendar', 'git', 'music', 'video', "
        "'ocr', 'zip archive', 'desktop', 'voice', 'excel', 'latex'."
    )
    # agent.tool_operation_help (engine/tools/framework/tool_variants.py): the description also names the operation
    # detail ("<tool> <operation>"); off = the description above, byte-identical
    OPERATION_HELP_NOTE = (" With '<tool> <operation>' (e.g. 'mech_compute beam') it also returns that operation's "
                           "full arguments.")
    input_schema = {
        "type": "object",
        "properties": {"query": {"type": "string", "description": "Capability you are looking for, in a few words"}},
        "required": ["query"],
    }

    def set_operation_help(self, on: bool) -> None:
        """The description variant of agent.tool_operation_help (the class's own description when off)."""
        base = type(self).description
        self.description = base + self.OPERATION_HELP_NOTE if on else base

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.agents.tool_choice.toolbox import policy_for_conversation
        from engine.security.permissions.rule_sources import denied_tool_names
        from engine.tools.framework.access_guard import unavailable_reason

        # Never list a tool this turn could not run (a network user, plan mode, the project's toolbox...): the same
        # policy the loop applies when it enables them and the checks the call would meet at run time
        policy = policy_for_conversation(context.services, context.conversation_id)
        services: ToolCatalogue = context.services
        every = list(services.tools.all())
        unavailable = {tool.name for tool in every if unavailable_reason(tool, context, policy) is not None}
        unavailable |= denied_tool_names(context.services, context, [tool.name for tool in every])
        query = str(arguments.get("query", ""))
        agent = getattr(getattr(context.services, "settings", None), "agent", None)
        detail, named = (operation_detail(query, context, unavailable)
                         if getattr(agent, "tool_operation_help", False) else ("", None))
        found = await services.tool_selector.search(query, context.computer_access,
                                                            set(context.active_tools or []) | unavailable)
        enable = [tool.name for tool in found]
        if named is not None and named.name not in (context.active_tools or []):
            enable = [named.name, *(name for name in enable if name != named.name)]     # the tool asked for first
        if not found:
            if detail:
                return ToolResult(detail, enable_tools=enable or None)
            return ToolResult("No other matching tool. The active tools are already all the relevant ones.")
        if getattr(agent, "tool_listing_sentences", False):
            from engine.tools.framework.definition import brief_description
            shown = [(item.name, brief_description(item.description, 160)) for item in (t.definition() for t in found)]
        else:
            shown = [(item.name, item.description[:160]) for item in (tool.definition() for tool in found)]
        listing = "\n".join(f"- {name}: {text}" for name, text in shown)
        text = f"Tools enabled (you can use them now):\n{listing}"
        return ToolResult(f"{detail}\n\n{text}" if detail else text, enable_tools=enable)


def operation_detail(query: str, context: ToolContext, unavailable: set[str]) -> tuple[str, Tool | None]:
    """
    agent.tool_operation_help: a query naming a tool with an operation catalogue ("mech_compute beam",
    "mech_compute.beam", or the tool alone) gets that catalogue: one operation's full argument schema (a long one in
    parts: "<tool> <operation> <part>"), or every operation with its summary (engine/tools/framework/operations.py).
    ("", None) for any other query.
    """
    import re

    from engine.tools.framework.operations import operation_help, operation_specs

    words = [word for word in re.split(r"[\s.:/,]+", query.strip()) if word]
    if not words or words[0] in unavailable:
        return "", None
    services: ToolCatalogue = context.services
    tool = services.tools.get(words[0])
    if tool is None or not operation_specs(tool):
        return "", None
    part = int(words[2]) if len(words) > 2 and words[2].isdigit() else 1        # a long detail comes in parts
    return operation_help(tool, words[1] if len(words) > 1 else "", part), tool


THINK_RESULT = "Noted."


class ThinkTool(Tool):
    """
    Scratchpad for models without native thinking (agent.think_tool; offered per turn by engine/agents/loop/turn_tools.py,
    not in the registry): the thought itself is the whole effect. Read-only, nothing to show (never a card or a file),
    a constant answer so the transcript stays small; a model that loops on it is stopped by the progress and repetition
    guards of the loop (engine/agents/loop/progress.py, narration_repeats.py).
    """
    name = "think"
    read_only = True
    group = "agents"
    description = (
        "Scratchpad for your own reasoning between tool calls: write what you learned, the cause of a failure, the next "
        "step and why. It changes nothing and returns nothing new: use it before a non-obvious decision, not instead of "
        "acting, and never twice in a row."
    )
    input_schema = {
        "type": "object",
        "properties": {"thought": {"type": "string", "description": "Your reasoning, in a few lines"}},
        "required": ["thought"],
    }
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        return ToolResult(THINK_RESULT)


class LoadInstructionsTool(Tool):
    name = "load_instructions"
    read_only = True
    group = "agents"
    description = (
        "Loads the SPECIALISED INSTRUCTIONS (proven procedure, mistakes to avoid) of a pack listed in the prompt. Use "
        "it BEFORE presentations, documents, illustrated books, LaTeX, spreadsheets, data analysis, research, email, "
        "images, video, code review, summaries."
    )
    input_schema = {
        "type": "object",
        "properties": {"name": {"type": "string", "description": "Pack name, e.g. 'presentations'"}},
        "required": ["name"],
    }
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: AgentCatalogue = context.services
        library = services.instruction_packs
        pack = library.get(str(arguments.get("name", ""))) if library else None
        if not pack:
            available = ", ".join(p.name for p in library.list()) if library else "none"
            return ToolResult.failure(f"pack not found. Available: {available}")
        turn = getattr(context, "delegation", None)
        if turn is not None and hasattr(turn, "note_pack") and not getattr(context, "delegation_depth", 0):
            turn.note_pack(pack.name)            # the main turn's procedure reaches its specialists (delegation/packs.py)
        return ToolResult(f"Instructions '{pack.name}' (follow them for this work):\n\n{pack.content}")
