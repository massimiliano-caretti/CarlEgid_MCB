"""The SocialNetworkTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.operations import OperationSpec

from engine.domains.humanities.social_science.tools.common import OFFLINE_WRITE, _SocialTool, _existing, _json, _outputs


class SocialNetworkTool(_SocialTool):
    name = "social_network"
    module = "networks"
    description = ("Social network files (Gephi GEXF, GraphML, Pajek .net): action=metrics (nodes, edges, density, "
                   "components, top nodes by degree / weighted degree / betweenness / closeness, clustering; computed "
                   "by CarlEgid's code), convert (to gexf | graphml | net, a new file in the outputs folder; the "
                   "source is not changed).")
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["metrics", "convert"], "description": "What to do"},
        "path": {"type": "string", "description": "The network file (.gexf, .graphml, .net)"},
        "to": {"type": "string", "enum": ["gexf", "graphml", "net"], "description": "convert: the target format"},
        "top": {"type": "integer", "default": 15, "description": "metrics: how many top nodes per ranking"}},
        "required": ["action", "path"]}
    operations = {
        "metrics": OperationSpec("Network metrics", {"type": "object", "properties": {}}),
        "convert": OperationSpec("Convert to another format", {"type": "object", "properties": {
            "to": {"type": "string", "enum": ["gexf", "graphml", "net"], "description": "The target format"}},
            "required": ["to"]}),
    }
    operation_key = "action"
    annotations = OFFLINE_WRITE

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        import asyncio

        from engine.domains.humanities.social_science import formats

        source = _existing(arguments, context)
        graph = formats.read_graph(source)
        if str(arguments.get("action")) == "convert":
            kind = str(arguments.get("to") or "")
            out = _outputs(context, source.stem, f".{kind}")
            out.write_text(formats.write_graph(graph, kind), encoding="utf-8")
            return ToolResult(f"Written {out} ({len(graph.nodes)} nodes, {len(graph.edges)} edges).", files=[out])
        metrics = await asyncio.to_thread(formats.graph_metrics, graph, int(arguments.get("top") or 15))
        return ToolResult(_json(metrics))
