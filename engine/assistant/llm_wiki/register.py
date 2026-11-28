"""
The wiki's two connections to the rest of CarlEgid, both only with llm_wiki.enabled on (off: nothing is imported,
registered or offered, so the registry, the tool selection, the prompts and the MCP server's list stay as before):

  register_llm_wiki_tools(services)   the four tools in the registry (once, when the chat runner starts), offered
                                      when a request names the wiki (KEYWORDS), with their default permissions
                                      (a policy the owner set in settings.yaml wins)
  mcp_tools(services)                 the tools `carlegid mcp-serve` offers to MCP clients (llm_wiki.mcp_serve,
                                      llm_wiki.mcp_add), through its own permission path
"""

from __future__ import annotations

from typing import Any

from engine.core.service_views import McpTools, PermissionsSandbox, ToolCatalogue

# The words that offer the tools (lower-cased request; English and Italian first, then the interface languages)
KEYWORDS = (r"\bwiki\b|\bllm[ _-]?wiki\b|\bknowledge base\b|\bbase di conoscenz[ae]\b|\bbase de connaissances?\b"
            r"|\bbase de conocimientos?\b|\bwissensdatenbank\b|\bbase de conhecimentos?\b|\bбаз[аеуы] знаний\b"
            r"|知识库|ナレッジベース")
READ_TOOLS = ("wiki_read", "wiki_search", "wiki_check")
ADD_TOOL = "wiki_add"
# Default permissions: reading runs; adding runs too (it only adds files inside the wiki's folder and a revision
# keeps the earlier one), the owner may set "ask" in agent.permissions
POLICIES = {"wiki_read": "auto", "wiki_search": "auto", "wiki_check": "auto", "wiki_add": "auto"}


def enabled(settings: Any) -> bool:
    return getattr(getattr(settings, "llm_wiki", None), "enabled", False) is True


def tools() -> list:
    from engine.assistant.llm_wiki.tools.wiki_add import WikiAddTool
    from engine.assistant.llm_wiki.tools.wiki_check import WikiCheckTool
    from engine.assistant.llm_wiki.tools.wiki_read import WikiReadTool
    from engine.assistant.llm_wiki.tools.wiki_search import WikiSearchTool

    return [WikiReadTool(), WikiSearchTool(), WikiAddTool(), WikiCheckTool()]


def _set_policies(services: PermissionsSandbox) -> None:
    permissions = getattr(services, "permissions", None)
    if permissions is not None and hasattr(permissions, "set_default_policy"):
        for name, policy in POLICIES.items():
            permissions.set_default_policy(name, policy)


def register_llm_wiki_tools(services: ToolCatalogue) -> bool:
    """Adds the tools when llm_wiki.enabled is on (once). True when registered."""
    if not enabled(services.settings):
        return False
    names = []
    for tool in tools():
        if services.tools.get(tool.name) is None:
            services.tools.register(tool)
        names.append(tool.name)
    _set_policies(services)
    selector = getattr(services, "tool_selector", None)
    if selector is not None and hasattr(selector, "add_keyword_tools"):
        selector.add_keyword_tools(KEYWORDS, tuple(names))
    return True


def mcp_tools(services: McpTools) -> dict:
    """name -> tool for `carlegid mcp-serve` (empty when the wiki or its MCP exposure is off)."""
    options = getattr(services.settings, "llm_wiki", None)
    if not enabled(services.settings) or getattr(options, "mcp_serve", True) is not True:
        return {}
    wanted = list(READ_TOOLS) + ([ADD_TOOL] if getattr(options, "mcp_add", True) is True else [])
    registry = getattr(services, "tools", None)
    built = {tool.name: tool for tool in tools()}
    _set_policies(services)
    return {name: (registry.get(name) if registry is not None and registry.get(name) is not None else built[name])
            for name in wanted}
