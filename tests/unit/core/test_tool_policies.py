"""Every registered tool must have an explicit permission policy in settings.yaml (missing = "ask" by surprise)."""

from engine.core.settings import get_settings
from engine.tools.framework.registry import default_tools


def test_every_tool_has_an_explicit_policy():
    policies = get_settings().agent.permissions
    missing = [tool.name for tool in default_tools() if tool.name not in policies]
    assert not missing, f"tools without a policy in config/settings.yaml (agent.permissions): {missing}"


def test_read_only_tools_never_ask():
    policies = get_settings().agent.permissions
    asking = [tool.name for tool in default_tools() if getattr(tool, "read_only", False) and policies.get(tool.name) == "ask"]
    assert not asking, f"read-only tools that would show a permission dialog: {asking}"
