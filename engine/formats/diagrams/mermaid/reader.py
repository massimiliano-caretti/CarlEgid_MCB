"""parse(): the diagram kind from its header, then its reader."""

from __future__ import annotations


from engine.formats.diagrams.model import (DiagramError, Graph, normal_direction)

from engine.formats.diagrams.mermaid.common import MAX_LINE_CHARS, _header, _lines, _strip_comment, fenced_blocks
from engine.formats.diagrams.mermaid.classes import _parse_class
from engine.formats.diagrams.mermaid.er import _parse_er
from engine.formats.diagrams.mermaid.flowchart import _parse_flowchart
from engine.formats.diagrams.mermaid.sequence import _parse_sequence
from engine.formats.diagrams.mermaid.state import _parse_state


def parse(text: str) -> Graph:
    """A Graph from Mermaid source (a ```mermaid fence around it is accepted)."""
    blocks = fenced_blocks(text)
    if blocks:
        text = blocks[0]
    lines = _lines(text)
    kind, start, rest, title = _header(lines)
    if kind is None:
        first = next((line.strip() for line in lines if line.strip() and not line.strip().startswith("%%")), "")
        raise DiagramError(f"not a supported Mermaid diagram (first line {first[:60]!r}; supported: flowchart / graph, "
                           "sequenceDiagram, classDiagram, erDiagram, stateDiagram)")
    graph = Graph(kind=kind, title=title, source_format="mermaid")
    body = [_strip_comment(line) for line in lines[start:]]
    long_lines = [number for number, line in enumerate(body) if len(line) > MAX_LINE_CHARS]
    for number in long_lines:
        body[number] = ""
    if long_lines:
        graph.warnings.append(f"{len(long_lines)} line(s) longer than {MAX_LINE_CHARS:,} characters skipped")
    if kind == "flowchart":
        graph.direction = normal_direction(rest.split()[0] if rest else "TB")
        _parse_flowchart(graph, body)
    elif kind == "sequence":
        _parse_sequence(graph, body)
    elif kind == "class":
        _parse_class(graph, body)
    elif kind == "er":
        _parse_er(graph, body)
    else:
        _parse_state(graph, body)
    if not graph.nodes:
        raise DiagramError("the Mermaid diagram has no nodes")
    return graph
