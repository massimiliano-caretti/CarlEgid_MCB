"""Reading ER diagrams: entities, attributes and cardinalities."""

from __future__ import annotations

import re

from engine.formats.diagrams.model import (Edge, Graph, clip,
                                   normal_direction)

from engine.formats.diagrams.mermaid.common import unquote


# ---------------------------------------------------------------------------
# ER diagrams
# ---------------------------------------------------------------------------

ER_LEFT = {"|o": "0..1", "||": "1", "}o": "0..*", "}|": "1..*"}
ER_RIGHT = {"o|": "0..1", "||": "1", "o{": "0..*", "|{": "1..*"}
ER_RELATION = re.compile(r"^(\"[^\"]+\"|[\w-]+)\s*(\|o|\|\||\}o|\}\|)(--|\.\.)(o\||\|\||o\{|\|\{)\s*(\"[^\"]+\"|[\w-]+)"
                         r"\s*:\s*(.*)$")


def _parse_er(graph: Graph, body: list[str]) -> None:
    current = None
    for raw in body:
        line = raw.strip()
        if not line:
            continue
        if current is not None:
            if line.startswith("}"):
                current = None
            else:
                current.members.append(clip(line))
            continue
        match = re.match(r"^(\"[^\"]+\"|[\w-]+)\s*(?:\[\s*\"?([^\]\"]*)\"?\s*\])?\s*\{(.*?)(\})?\s*$", line)
        if match:
            node = graph.node(unquote(match.group(1)), match.group(2) or None, "entity")
            if match.group(3).strip():
                node.members.append(clip(match.group(3).strip()))
            current = None if match.group(4) else node
            continue
        if line.lower().startswith("direction "):
            graph.direction = normal_direction(line.split()[1])
            continue
        match = ER_RELATION.match(line)
        if match:
            source = graph.node(unquote(match.group(1)), None, "entity")
            target = graph.node(unquote(match.group(5)), None, "entity")
            graph.add_edge(Edge(source.id, target.id, unquote(match.group(6)),
                                "dashed" if match.group(3) == ".." else "solid", "none", "none",
                                ER_RIGHT[match.group(4)], ER_LEFT[match.group(2)],
                                attrs={"er": (match.group(2), match.group(4))}))
            continue
        match = re.match(r"^(\"[^\"]+\"|[\w-]+)$", line)
        if match:
            graph.node(unquote(match.group(1)), None, "entity")
            continue
        graph.warnings.append(f"Mermaid line not understood: {line[:80]}")
