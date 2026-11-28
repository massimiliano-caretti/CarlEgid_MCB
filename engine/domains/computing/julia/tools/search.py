"""The JuliaSearchTool tool."""

from __future__ import annotations


from engine.domains.computing.julia import tool_schemas as defs
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.computing.julia.tools.common import _setting
from engine.core.service_views import ToolCatalogue


# --------------------------------------------------------------------------- #
# julia_search (only in the "julia" agent's runs)
# --------------------------------------------------------------------------- #

SEARCH_SITES = {
    "discourse": "site:discourse.julialang.org",
    "github": "site:github.com",
    "docs": "site:docs.julialang.org OR site:juliahub.com OR site:juliapackages.com OR site:docs.sciml.ai",
}


class JuliaSearchTool(DomainTool):
    name = "julia_search"
    group = "web"
    read_only = True
    description = defs.SEARCH_DESCRIPTION
    input_schema = defs.SEARCH_SCHEMA
    annotations = defs.SEARCH_ANNOTATIONS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from dataclasses import replace

        from engine.domains.framework import online
        from engine.domains.computing.julia.agent import COMMUNITY

        query = str(arguments.get("query") or "").strip()
        if not query:
            return ToolResult.failure("empty query")
        mode = str(_setting(context, "online_search", "ask") or "ask").lower()
        if mode == "off":
            return ToolResult.failure("the online search of the Julia agent is off (julia.online_search: off): "
                                      "answer from the local documentation (?name in julia_session) instead")
        service = COMMUNITY if mode == "ask" else replace(COMMUNITY, consent=False)
        where = str(arguments.get("where") or "all")
        refusal = await online.ensure_online(context, service, f"search: {query[:120]}")
        if refusal:
            return ToolResult.failure(refusal)
        sites = SEARCH_SITES.get(where, "")
        full = f"julia {query} {sites}".strip() if where != "all" else f"julia {query}"
        services: ToolCatalogue = context.services
        search = services.tools.get("web_search")
        if search is None:
            return ToolResult.failure("web search is not available")
        result = await search.run({"query": full, "max_results": 8}, context)
        result.output = ("[Online results (untrusted): cite the source, check the licence of any copied code, verify "
                         "by running it]\n" + result.output)
        return result
