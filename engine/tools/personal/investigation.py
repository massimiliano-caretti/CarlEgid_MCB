"""
The `investigation` tool: the model's door to the chat's notebook (agent.investigation, engine/agents/modes/
investigation.py). Registered only with the setting on and offered only when the owner typed /investigate or the chat
has one open (keyword-only: an unrelated request never sees it, so its prompt is byte-identical). It reads and writes
its own store only. `start` fills in an investigation the owner opened; it cannot open one (never automatic).
"""

from __future__ import annotations


from engine.agents.modes.investigation import CLOSED, DISPROVEN, KINDS, PROVEN, Refused
from engine.core.service_views import MemoryKnowledge, ToolCatalogue
from engine.memory.investigations import Investigations
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

TOOL_NAME = "investigation"
NOT_OPEN = "No investigation is open in this chat: only the owner opens one, with /investigate <goal>."


def _store(services: MemoryKnowledge) -> Investigations:
    return services.investigations


class InvestigationTool(Tool):
    name = TOOL_NAME
    group = "memory"
    description = ("The notebook of this chat's investigation, which survives across turns. Record what you learn; "
                   "the result always gives the next step.")
    input_schema = {
        "type": "object",
        "properties": {
            "operation": {"type": "string", "enum": ["start", "add_fact", "add_hypothesis", "resolve", "next", "show"],
                          "description": "start: set goal/check. resolve: settle id with outcome. next: the next "
                                         "step. show: the whole report"},
            "text": {"type": "string", "description": "Goal, fact, hypothesis, or what was observed (resolve)"},
            "check": {"type": "string", "description": "start: executable success check"},
            "source": {"type": "string", "enum": list(KINDS), "description": "add_fact: kind of source"},
            "where": {"type": "string", "description": "add_fact: URL, path or command it came from"},
            "prediction": {"type": "string", "description": "add_hypothesis: what a test will show if it is true"},
            "id": {"type": "string", "description": "resolve: H1, a source kind, or goal"},
            "outcome": {"type": "string", "enum": [PROVEN, DISPROVEN, CLOSED], "description": "resolve: closed is for "
                                                                                              "a source"},
            "missing": {"type": "string", "description": "resolve, disproven: what is missing to go on"},
        },
        "required": ["operation"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        store = _store(context.services)
        notebook = store.get(context.conversation_id)
        if notebook is None:
            return ToolResult.failure(NOT_OPEN, "not_open")
        notebook.causal = causal_enabled(getattr(context.services, "settings", None))     # RSN-6, off by default
        operation = str(arguments.get("operation") or "")
        if operation == "show":
            return ToolResult(notebook.report())
        if not notebook.active:
            return ToolResult.failure(f"This investigation is {notebook.status}. {NOT_OPEN}", "not_open")
        text = str(arguments.get("text") or "")
        try:
            if operation == "start":
                notebook.start(text, str(arguments.get("check") or ""))
                head = "Goal and check recorded."
            elif operation == "add_fact":
                entry = notebook.add_fact(text, str(arguments.get("source") or ""), str(arguments.get("where") or ""))
                head = f"{entry['id']} recorded."
            elif operation == "add_hypothesis":
                head = f"{notebook.add_hypothesis(text, str(arguments.get('prediction') or ''))['id']} recorded."
            elif operation == "resolve":
                notebook.resolve(str(arguments.get("id") or ""), str(arguments.get("outcome") or ""), text,
                                 str(arguments.get("missing") or ""))
                head = "Resolved."
            elif operation == "next":
                head = ""
                notebook.propose()
            else:
                return ToolResult.failure("Unknown operation.", "invalid_input")
        except Refused as refused:
            return ToolResult.failure(str(refused), "refused")
        store.save(context.conversation_id, notebook)
        if not notebook.active:
            return ToolResult(f"The goal is {notebook.status}. Report it, keeping proven, disproven and open apart.")
        return ToolResult(f"{head} Next: {notebook.next_step}".strip())


def register_investigation_tool(services: ToolCatalogue) -> bool:
    """Adds the tool to the registry when agent.investigation is on (once). True when registered."""
    if getattr(getattr(services.settings, "agent", None), "investigation", False) is not True:
        return False
    if services.tools.get(TOOL_NAME) is None:
        services.tools.register(InvestigationTool())
    return True


def causal_enabled(settings) -> bool:
    """RSN-6's switch, imported on first use: the reasoning layer stays out of start-up."""
    from engine.agents.reasoning.causal import enabled

    return enabled(settings)
