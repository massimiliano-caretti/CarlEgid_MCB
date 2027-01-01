"""
Diagrams (engine/formats/diagrams): create_diagram, and the reading used by inspect_file / summarize_document
(inspect_diagram) and by uploads (a one-line description).

create_diagram takes a diagram from ONE of: a JSON graph (nodes, edges, groups; or participants and messages for a
sequence diagram), a diagram text (Mermaid, PlantUML, Graphviz DOT, draw.io XML; a ```mermaid fence is accepted),
or a file (a diagram file, or a Markdown file whose ```mermaid block is used). It writes the requested formats into
the chat's outputs folder (never overwriting): Mermaid .mmd, PlantUML .puml, Graphviz .dot, draw.io .drawio (laid out,
editable in draw.io), JSON, and an SVG + PNG preview — so converting between the syntaxes is creating from one and
asking for another. The preview is CarlEgid's own layered layout, or the real program of the diagram's syntax when
installed (Graphviz dot, PlantUML, mermaid-cli, diagrams.renderer). With diagrams.open_canvas the SVG
opens in the right canvas panel (interface/js/components/diagram_view.js).

The tool is NOT a core tool: engine/agents/tool_choice/tool_selector/ offers it only when the request names diagrams,
flowcharts, Mermaid, PlantUML, Graphviz, draw.io, UML, ER / sequence / state diagrams or the file extensions
(several languages), never through the semantic extras, so the prompt of unrelated turns stays byte-identical.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView

OUTPUT_FORMATS = ("mermaid", "plantuml", "dot", "drawio", "json", "svg", "png")
MARKDOWN_SUFFIXES = (".md", ".markdown", ".mdown", ".mkd")
MAX_PAGES_DESCRIBED = 5
# engine/formats/diagrams/formats.py FORMAT_ALIASES (normal_formats maps them)
FORMAT_ALIASES = ("mmd", "puml", "uml", "graphviz", "gv", "draw.io", "diagrams.net", "dio", "xml")

# The JSON graph (engine/formats/diagrams/model.py graph_from_json), declared tersely: the schema travels in every
# request offering the tool. graph_from_json also reads notes, fragments, directed, stereotype, tail, head_label...
# and falls back on unknown shapes / styles, so the objects never set additionalProperties false. A sequence's
# participants / messages have the shapes of nodes / edges: named in the description only (each costs every turn).
_NODE = {"type": ["string", "object"], "description": "id or {id, label, shape, group}",
         "properties": {"id": {"type": "string", "description": "Id"}}}
_LINK = {"type": ["object", "array"], "description": "{from, to, label, style, head} or [from, to, label]",
         "items": {"type": "string"}, "properties": {"from": {"type": "string", "description": "Node id"}}}
GRAPH_SCHEMA = {
    "type": ["object", "string"],
    "description": "Diagram JSON (or its text); a sequence: participants, messages shaped as nodes, edges",
    "properties": {
        "kind": {"type": "string", "description": "flowchart, sequence, class, er, state"},
        "nodes": {"type": "array", "items": _NODE, "description": "Nodes"},
        "edges": {"type": "array", "items": _LINK, "description": "Edges"},
        "groups": {"type": "array", "description": "{id, label}", "items": {
            "type": "object", "required": ["id"], "properties": {"id": {"type": "string", "description": "Id"}}}},
    },
}


def _stem(text: str) -> str:
    return re.sub(r"[^\w\-]+", "_", text).strip("_")[:80] or "diagram"


def diagram_preview(context: ToolContext, produced, title: str) -> dict | None:
    """The canvas panel preview of a diagram (its SVG by file id, the PNG and the source files to download)."""
    from engine.core.ids import new_id

    store = getattr(context.services, "files", None)
    if store is None or produced.svg is None or not produced.svg.is_file():
        return None
    preview = {"id": new_id(), "kind": "preview", "preview_kind": "diagram", "title": title,
               "svg_id": store.register(context.conversation_id, produced.svg, origin="generated")["id"],
               "files": []}
    if produced.png is not None and produced.png.is_file():
        preview["png_id"] = store.register(context.conversation_id, produced.png, origin="generated")["id"]
    for fmt, path in produced.sources.items():
        info = store.register(context.conversation_id, path, origin="generated")
        preview["files"].append({"id": info["id"], "name": path.name, "format": fmt})
    return preview


def _with_preview(result: ToolResult, context: ToolContext, produced, title: str) -> ToolResult:
    from engine.formats.diagrams.produce import settings_of

    services: SettingsView = context.services
    if settings_of(services.settings).open_canvas:
        result.preview = diagram_preview(context, produced, title)
    return result


async def inspect_diagram(path: Path, context: ToolContext, preview: bool = True) -> ToolResult:
    """Structure of a diagram file (every page) + a preview of its first page (inspect_file, summarize_document)."""
    from engine.formats.diagrams.formats import describe, read_file
    from engine.formats.diagrams.model import DiagramError
    from engine.formats.diagrams.produce import produce, renderer_line

    try:
        fmt, graphs = await asyncio.to_thread(read_file, path)
    except (DiagramError, OSError, UnicodeError) as exc:
        return ToolResult.failure(f"diagram not read: {exc}")
    parts = [f"Diagram file {path.name}" + (f": {len(graphs)} pages" if len(graphs) > 1 else "")]
    for number, graph in enumerate(graphs[:MAX_PAGES_DESCRIBED]):
        parts.append(describe(graph, fmt, graph.attrs.get("page", "") if len(graphs) > 1 else ""))
    if len(graphs) > MAX_PAGES_DESCRIBED:
        parts.append(f"... {len(graphs) - MAX_PAGES_DESCRIBED} more pages (create_diagram with page=N draws one)")
    result = ToolResult("")
    services: SettingsView = context.services
    if preview:
        source_text = ""
        if fmt != "drawio":
            source_text = path.read_text(encoding="utf-8", errors="replace")
        try:
            produced = await asyncio.to_thread(produce, graphs[0], context.workspace / "outputs",
                                               f"{_stem(path.stem)}_diagram", ["svg", "png"],
                                               services.settings, fmt, source_text)
            result.files = list(produced.files)
            parts.append(f"Preview ({produced.drawn_by}): " + ", ".join(str(f) for f in produced.files))
            parts += produced.notes
            _with_preview(result, context, produced, path.name)
        except (DiagramError, OSError, ValueError, MemoryError) as exc:
            parts.append(f"(No preview: {exc})")
        parts.append(renderer_line(services.settings))
    result.output = truncate("\n".join(parts), services.settings.agent.max_tool_output_chars)
    return result


class CreateDiagramTool(Tool):
    name = "create_diagram"
    visual_output = "image"                     # looked at before it is told (loop/visual_check.py)
    visual_repair = True
    group = "documents"
    path_scope = PATH_SCOPE_READ            # a source file is only read: the results go into the chat's outputs folder
    path_arguments = ("path",)
    description = (
        "Creates or converts a diagram: new files in the outputs folder plus an SVG + PNG preview. ONE source: graph "
        "(JSON), text (Mermaid, PlantUML, DOT, draw.io XML) or path (a "
        "diagram file, or Markdown with ```mermaid). formats: mermaid, plantuml, dot, drawio, json, svg, png. Class "
        "edges: head triangle (inheritance), diamond (composition), odiamond (aggregation). The preview is drawn by "
        "CarlEgid or Graphviz / PlantUML / mermaid-cli when installed: say which. Free drawings: create_svg."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "graph": GRAPH_SCHEMA,
            "text": {"type": "string", "description": "Diagram source text"},
            "path": {"type": "string", "description": "A diagram or Markdown file"},
            # aliases (mmd, puml, gv...) accepted; normal_formats refuses an unknown one naming the valid ones
            "formats": {"type": ["array", "string"], "items": {"type": "string"},
                        "description": "Omitted: the source's syntax or mermaid, + drawio"},
            "title": {"type": "string", "description": "Title"},
            "direction": {"type": "string", "description": "TB, LR, BT or RL (else TB)"},
            "filename": {"type": "string", "description": "Output name"},
            "page": {"type": "string",
                     "description": "draw.io page or ```mermaid block (from 1)"},
        },
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        source = "graph" if arguments.get("graph") is not None else "text" if arguments.get("text") else \
            arguments.get("path") or "?"
        formats = arguments.get("formats") or []
        return f"create_diagram: {arguments.get('filename') or arguments.get('title') or 'diagram'} from {source}" + (
            f" -> {', '.join(str(f) for f in formats)}" if formats else "")

    def _load(self, arguments: dict, context: ToolContext):
        """(graph, source syntax, source text, name) from the one given source."""
        from engine.formats.diagrams.formats import markdown_blocks, parse_text, read_file, text_format
        from engine.formats.diagrams.mermaid import fenced_blocks
        from engine.formats.diagrams.model import DiagramError, graph_from_json

        given = [key for key in ("graph", "text", "path") if arguments.get(key)]
        if len(given) != 1:
            raise DiagramError("give exactly one source: graph (JSON), text (diagram source) or path (a file)")
        page = str(arguments.get("page") or "").strip()
        if given[0] == "graph":
            graph = arguments["graph"]
            if isinstance(graph, str):
                import json

                try:
                    graph = json.loads(graph)
                except ValueError as exc:
                    raise DiagramError(f"graph is not valid JSON: {exc}") from exc
            return graph_from_json(graph), "json", "", "diagram"
        if given[0] == "text":
            text = str(arguments["text"])
            fmt = text_format(text)
            blocks = fenced_blocks(text)
            if blocks:
                text = blocks[_index(page, len(blocks))]
            return parse_text(text, fmt), fmt or "", text, "diagram"
        path = resolve_target(str(arguments["path"]), self.path_base(context))
        if not path.is_file():
            raise DiagramError(f"file not found: {path}")
        if path.suffix.lower() in MARKDOWN_SUFFIXES:
            blocks = markdown_blocks(path.read_text(encoding="utf-8", errors="replace"))
            if not blocks:
                raise DiagramError(f"{path.name} has no ```mermaid block")
            text = blocks[_index(page, len(blocks))]
            return parse_text(text, "mermaid"), "mermaid", text, path.stem
        fmt, graphs = read_file(path)
        if fmt == "drawio":
            names = [g.attrs.get("page", "") for g in graphs]
            chosen = names.index(page) if page in names else _index(page, len(graphs))
            return graphs[chosen], fmt, "", path.stem
        return graphs[0], fmt, path.read_text(encoding="utf-8", errors="replace"), path.stem

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.diagrams.formats import FORMAT_NAMES, describe, normal_formats
        from engine.formats.diagrams.model import DiagramError, normal_direction
        from engine.formats.diagrams.produce import produce, renderer_line

        try:
            graph, source_format, source_text, name = await asyncio.to_thread(self._load, arguments, context)
            if arguments.get("title"):
                graph.title = str(arguments["title"])[:200]
            if arguments.get("direction"):
                graph.direction = normal_direction(arguments["direction"])
                source_text = ""                     # the source no longer says what is drawn: not given to a program
            formats = normal_formats(arguments.get("formats"), source_format, from_file=bool(arguments.get("path")))
        except (DiagramError, OSError, UnicodeError) as exc:
            return ToolResult.failure(str(exc))
        stem = _stem(str(arguments.get("filename") or arguments.get("title") or graph.title or name))
        await context.status(msg("Drawing the diagram {name}", name=stem))
        services: SettingsView = context.services
        try:
            produced = await asyncio.to_thread(produce, graph, context.workspace / "outputs", stem, formats,
                                               services.settings, source_format, source_text)
        except (DiagramError, OSError, ValueError, MemoryError) as exc:
            return ToolResult.failure(f"diagram not written: {exc}")
        source = FORMAT_NAMES.get(source_format, source_format) or "text"
        lines = [f"Diagram written from {source}: " + ", ".join(str(f) for f in produced.files),
                 f"Preview drawn by {produced.drawn_by}."]
        lines += produced.notes
        lines.append(describe(graph, source_format))
        lines.append(renderer_line(services.settings))
        result = ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars),
                            files=list(produced.files))
        return _with_preview(result, context, produced, graph.title or stem)


def _index(page: str, count: int) -> int:
    """A 1-based page / block number (default the first), bounded."""
    from engine.formats.diagrams.model import DiagramError

    if not page:
        return 0
    if not page.isdigit() or not 1 <= int(page) <= count:
        raise DiagramError(f"page {page!r} does not exist (1-{count})")
    return int(page) - 1
