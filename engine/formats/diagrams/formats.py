"""
Diagram files and texts: which syntax a file or a text is, reading it into Graphs, writing a Graph in any syntax,
and the descriptions the tools return.

  .drawio .dio (.xml with an mxfile)     draw.io, every page; also .drawio.svg / .drawio.png exports
  .mmd .mermaid                          Mermaid (a Markdown file's ```mermaid blocks through markdown_blocks)
  .puml .plantuml .pu .iuml .wsd         PlantUML
  .gv (.dot when it really is DOT)       Graphviz; .dot is also Word 97's template extension: decided by content
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.formats.diagrams import dot, drawio, mermaid, plantuml
from engine.formats.diagrams.model import MAX_SOURCE_BYTES, DiagramError, Graph, graph_to_json

FORMATS = ("mermaid", "plantuml", "dot", "drawio")
SUFFIX_FORMATS = {".drawio": "drawio", ".dio": "drawio", ".mmd": "mermaid", ".mermaid": "mermaid",
                  ".puml": "plantuml", ".plantuml": "plantuml", ".pu": "plantuml", ".iuml": "plantuml",
                  ".wsd": "plantuml", ".gv": "dot", ".dot": "dot"}
TEXT_SUFFIXES = tuple(s for s in SUFFIX_FORMATS if s != ".dot")       # the knowledge index reads these as diagrams
EXTENSIONS = {"mermaid": ".mmd", "plantuml": ".puml", "dot": ".dot", "drawio": ".drawio"}
FORMAT_NAMES = {"mermaid": "Mermaid", "plantuml": "PlantUML", "dot": "Graphviz DOT", "drawio": "draw.io",
                "json": "JSON graph"}
KIND_NAMES = {"flowchart": "flowchart", "sequence": "sequence diagram", "class": "class diagram",
              "er": "entity-relationship diagram", "state": "state diagram", "graph": "graph"}
MAX_LISTED_NODES = 150
MAX_LISTED_EDGES = 300


def _head(path: Path, size: int = 8192) -> bytes:
    with Path(path).open("rb") as handle:
        return handle.read(size)


def file_format(path: Path) -> str | None:
    """The diagram syntax of a file (None: not a diagram). Cheap: reads at most the first bytes."""
    path = Path(path)
    name = path.name.lower()
    if name.endswith((".drawio.svg", ".drawio.png", ".dio.svg", ".dio.png", ".drawio.xml")):
        return "drawio"
    suffix = path.suffix.lower()
    if suffix not in SUFFIX_FORMATS and suffix not in (".svg", ".png", ".xml"):
        return None
    try:
        if not path.is_file():
            return None
        if suffix == ".dot":
            return "dot" if dot.looks_like_dot(_head(path).decode("utf-8", errors="replace")) else None
        if suffix == ".xml":
            return "drawio" if drawio.looks_like_drawio(_head(path).decode("utf-8", errors="replace")) else None
        if suffix == ".png":
            # draw.io writes its text chunk before the image data: the start of the file tells
            head = _head(path, 2 * 1024 * 1024)
            return "drawio" if any(kind + b"mxfile" in head or kind + b"mxGraphModel" in head
                                   for kind in (b"tEXt", b"zTXt", b"iTXt")) else None
        if suffix == ".svg":
            head = _head(path, 256 * 1024)
            return "drawio" if b"content=" in head and (b"mxfile" in head or b"mxGraphModel" in head) else None
    except OSError:
        return None
    return SUFFIX_FORMATS[suffix]


def is_diagram_file(path: Path) -> bool:
    return file_format(path) is not None


def text_format(text: str) -> str | None:
    """The syntax of a diagram text (fenced ```mermaid accepted), None when it is none of them."""
    if mermaid.fenced_blocks(text):
        return "mermaid"
    if drawio.looks_like_drawio(text):
        return "drawio"
    if plantuml.looks_like_plantuml(text):
        return "plantuml"
    if dot.looks_like_dot(text):
        return "dot"
    if mermaid.looks_like_mermaid(text):
        return "mermaid"
    return None


def parse_text(text: str, fmt: str | None = None) -> Graph:
    fmt = fmt or text_format(text)
    if fmt is None:
        raise DiagramError("the text is not a diagram CarlEgid reads (Mermaid, PlantUML @startuml, Graphviz "
                           "digraph / graph, draw.io mxfile)")
    if fmt == "drawio":
        return drawio.parse(text)
    return {"mermaid": mermaid.parse, "plantuml": plantuml.parse, "dot": dot.parse}[fmt](text)


def read_file(path: Path) -> tuple[str, list[Graph]]:
    """(syntax, graphs) of a diagram file: every page of a draw.io file, one graph otherwise."""
    path = Path(path)
    fmt = file_format(path)
    if fmt is None:
        raise DiagramError(f"{path.name} is not a diagram file CarlEgid reads")
    size = path.stat().st_size
    if size > (4 if fmt == "drawio" else 1) * MAX_SOURCE_BYTES:
        raise DiagramError(f"{path.name} is too large ({size:,} bytes)")
    if fmt == "drawio":
        return fmt, drawio.read_bytes(path.read_bytes())
    return fmt, [parse_text(path.read_text(encoding="utf-8", errors="replace"), fmt)]


def markdown_blocks(text: str) -> list[str]:
    return mermaid.fenced_blocks(text)


def write_text(graph: Graph, fmt: str, layout=None) -> str:
    if fmt == "mermaid":
        return mermaid.write(graph)
    if fmt == "plantuml":
        return plantuml.write(graph)
    if fmt == "dot":
        return dot.write(graph)
    if fmt == "drawio":
        return drawio.write(graph, layout)
    if fmt == "json":
        import json

        return json.dumps(graph_to_json(graph), ensure_ascii=False, indent=2) + "\n"
    raise DiagramError(f"unknown diagram format {fmt!r} (use {', '.join(FORMATS)}, json, svg, png)")


# ---------------------------------------------------------------------------
# Descriptions
# ---------------------------------------------------------------------------

def _one_line(text: str) -> str:
    return " / ".join(part for part in str(text).split("\n") if part)


def summary(graph: Graph, fmt: str = "") -> str:
    name = FORMAT_NAMES.get(fmt or graph.source_format, fmt or graph.source_format)
    kind = KIND_NAMES.get(graph.kind, graph.kind)
    if graph.kind == "flowchart" and graph.attrs.get("plantuml_kind") == "activity":
        kind = "activity diagram"
    direction = f", direction {graph.direction}" if graph.kind != "sequence" else ""
    return f"{name} {kind}{direction}: {graph.stats()}"


def describe(graph: Graph, fmt: str = "", page: str = "") -> str:
    """The structure of a diagram as text (nodes, edges, groups; participants and messages), bounded."""
    lines = [summary(graph, fmt) + (f" (page {page!r})" if page else "")]
    if graph.title:
        lines.append(f"Title: {graph.title}")
    if graph.kind == "sequence":
        lines.append("Participants: " + ", ".join(
            f"{n.id}" + (f" \"{_one_line(n.label)}\"" if n.label and n.label != n.id else "") +
            (" (actor)" if n.shape == "actor" else "") for n in graph.nodes.values()))
        lines.append("Messages:")
        for number, message in enumerate(graph.messages[:MAX_LISTED_EDGES], 1):
            arrow = "-->" if message.style in ("dashed", "dotted") else "->"
            kind = {"open": " (async)", "cross": " (lost)"}.get(message.head, "")
            lines.append(f"  {number}. {message.source} {arrow} {message.target}: {_one_line(message.label)}{kind}")
        if len(graph.messages) > MAX_LISTED_EDGES:
            lines.append(f"  ... {len(graph.messages) - MAX_LISTED_EDGES} more")
        for fragment in graph.fragments:
            sections = "; ".join(f"else at {start + 1} [{label}]" for start, label in fragment.sections)
            lines.append(f"Block {fragment.kind} [{fragment.label}]: messages {fragment.start + 1}-{fragment.end + 1}"
                         + (f" ({sections})" if sections else ""))
        for note in graph.notes:
            lines.append(f"Note over {', '.join(note.over)} after message {note.after + 1}: {_one_line(note.text)}")
    else:
        for cid, cluster in graph.clusters.items():
            members = [n.id for n in graph.nodes.values() if n.parent == cid]
            inner = [c for c, item in graph.clusters.items() if item.parent == cid]
            parent = f" inside {cluster.parent}" if cluster.parent else ""
            lines.append(f"Group {cid} \"{_one_line(cluster.label)}\"{parent}: " + ", ".join(members + inner))
        lines.append("Nodes:")
        for node in list(graph.nodes.values())[:MAX_LISTED_NODES]:
            label = f" \"{_one_line(node.label)}\"" if node.label and node.label != node.id else ""
            stereotype = f" «{node.stereotype}»" if node.stereotype else ""
            members = f" {{{'; '.join(node.members[:30])}}}" if node.members else ""
            lines.append(f"  {node.id}{label} [{node.shape}]{stereotype}{members}")
        if len(graph.nodes) > MAX_LISTED_NODES:
            lines.append(f"  ... {len(graph.nodes) - MAX_LISTED_NODES} more")
        lines.append("Edges:")
        for edge in graph.edges[:MAX_LISTED_EDGES]:
            line = ".." if edge.style in ("dashed", "dotted") else "=" if edge.style == "thick" else "-"
            arrow = {"none": "", "triangle": "|>", "diamond": "*", "odiamond": "o"}.get(edge.head, ">")
            back = {"none": "", "triangle": "<|", "diamond": "*", "odiamond": "o"}.get(edge.tail, "<")
            ends = ""
            if edge.tail_label or edge.head_label:
                ends = f" [{edge.tail_label or '-'} .. {edge.head_label or '-'}]"
            label = f": {_one_line(edge.label)}" if edge.label else ""
            if not arrow and not back:
                line = line * 2                          # an undirected line: a -- b
            lines.append(f"  {edge.source} {back}{line}{arrow} {edge.target}{label}{ends}")
        if len(graph.edges) > MAX_LISTED_EDGES:
            lines.append(f"  ... {len(graph.edges) - MAX_LISTED_EDGES} more")
    if graph.warnings:
        lines.append("Not understood (skipped): " + "; ".join(graph.warnings[:8]) +
                     (f" (+{len(graph.warnings) - 8})" if len(graph.warnings) > 8 else ""))
    return "\n".join(lines)


FORMAT_ALIASES = {"mmd": "mermaid", "puml": "plantuml", "uml": "plantuml", "graphviz": "dot", "gv": "dot",
                  "draw.io": "drawio", "diagrams.net": "drawio", "dio": "drawio", "xml": "drawio"}
OUTPUT_FORMATS = FORMATS + ("json", "svg", "png")


def normal_formats(raw, source_format: str = "", from_file: bool = False) -> list[str]:
    """The output formats of create_diagram: the requested ones (aliases accepted) or the defaults, always with the
    SVG + PNG preview. Defaults: a text source is written back in its syntax plus draw.io; a JSON graph as Mermaid
    and draw.io; a file as draw.io (a draw.io file as Mermaid)."""
    if isinstance(raw, str):
        raw = [part for part in re.split(r"[,\s]+", raw) if part]
    wanted: list[str] = []
    for item in raw or []:
        name = str(item).strip().lower().lstrip(".")
        name = FORMAT_ALIASES.get(name, name)
        if name not in OUTPUT_FORMATS:
            raise DiagramError(f"unknown format {item!r}: use {', '.join(OUTPUT_FORMATS)}")
        if name not in wanted:
            wanted.append(name)
    if not wanted:
        if from_file:
            wanted = ["mermaid"] if source_format == "drawio" else ["drawio"]
        elif source_format in FORMATS:
            wanted = [source_format] + (["drawio"] if source_format != "drawio" else [])
        else:
            wanted = ["mermaid", "drawio"]
    return wanted + [kind for kind in ("svg", "png") if kind not in wanted]


def short_description(path: Path) -> str:
    """One line for an uploaded diagram file."""
    fmt, graphs = read_file(path)
    pages = f" ({len(graphs)} pages)" if len(graphs) > 1 else ""
    return summary(graphs[0], fmt) + pages
