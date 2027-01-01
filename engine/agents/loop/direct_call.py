"""
DirectCall: the state the loop's permission path (ToolExecutionMixin._run_tool_safely, engine/agents/loop/tools.py)
reads, for one call that does not come from a model's turn but has somebody to answer its dialogs: the MCP server
mode (engine/integrations/mcp_server.py, agent label "mcp") and the commands the person types in the shared terminal
panel (engine/agents/runs/user_terminal.py, agent label "terminal").
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop.argument_check import STRICT
from engine.agents.loop.tools import ToolExecutionMixin
from engine.tools.framework.base import Tool, ToolContext
from engine.tools.framework.validation import OUTPUT_STRICT
from engine.core.service_views import ToolTurn


class DirectCall(ToolExecutionMixin):
    """
    No task recorder (nothing to resume), no interrupted actions, no hidden tools. A protocol boundary: its checks are
    always strict, whatever the agent.tool_argument_validation / tool_output_validation of the model's own turns.
    """
    argument_validation = STRICT
    output_validation = OUTPUT_STRICT

    def __init__(self, services: ToolTurn, context: ToolContext, tools: dict[str, Tool], agent_label: str = "mcp"):
        self._services = services
        self._ctx = context
        self._tools = dict(tools)
        self._hidden_tools: dict[str, Tool] = {}
        self._config = SimpleNamespace(agent_label=agent_label)
        self.completed_actions: dict[str, dict] = {}
        self.unknown_outcome_actions: dict[str, dict] = {}
        self.task_recorder = None
