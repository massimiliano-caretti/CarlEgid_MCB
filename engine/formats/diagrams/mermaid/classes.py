"""Reading class diagrams: classes, members and relations."""

from __future__ import annotations

import re

from engine.formats.diagrams.model import (Cluster, Edge, Graph, clip,
                                   normal_direction)

from engine.formats.diagrams.mermaid.common import unquote


# ---------------------------------------------------------------------------
# Class diagrams
# ---------------------------------------------------------------------------

CLASS_NAME = r"[\w.]+(?:~[^~]*~)?"
RELATION = re.compile(r"^(" + CLASS_NAME + r"|`[^`]+`)\s*(?:\"([^\"]*)\")?\s*(<\||\*|o|<)?(--|\.\.)(\|>|\*|o|>)?\s*"
                      r"(?:\"([^\"]*)\")?\s*(" + CLASS_NAME + r"|`[^`]+`)\s*(?::\s*(.*))?$")
END_HEADS = {"<|": "triangle", "|>": "triangle", "*": "diamond", "o": "odiamond", "<": "arrow", ">": "arrow"}
HEAD_TOKENS = {"triangle": ("<|", "|>"), "diamond": ("*", "*"), "odiamond": ("o", "o"), "arrow": ("<", ">"),
               "open": ("<", ">")}


def _class_node(graph: Graph, raw: str, cluster: str | None = None):
    name = raw.strip().strip("`")
    generic = re.match(r"^([\w.]+)~([^~]*)~$", name)
    node = graph.node(generic.group(1) if generic else name, None, "class")
    if generic:
        node.attrs["generic"] = generic.group(2)
        if not node.label:
            node.label = f"{generic.group(1)}<{generic.group(2)}>"
    if cluster and node.parent is None:
        node.parent = cluster
    return node


def _parse_class(graph: Graph, body: list[str]) -> None:
    current = None
    namespaces: list[str] = []
    for raw in body:
        line = raw.strip()
        if not line:
            continue
        if current is not None:
            if line.startswith("}"):
                current = None
                continue
            annotation = re.match(r"^<<(.+)>>$", line)
            if annotation:
                current.stereotype = annotation.group(1).strip()
            else:
                current.members.append(clip(line))
            continue
        if line.lower().startswith("direction "):
            graph.direction = normal_direction(line.split()[1])
            continue
        match = re.match(r"^namespace\s+([\w.]+)\s*\{\s*$", line)
        if match:
            cid = match.group(1)
            graph.clusters[cid] = Cluster(cid, cid, namespaces[-1] if namespaces else None)
            namespaces.append(cid)
            continue
        if line == "}" and namespaces:
            namespaces.pop()
            continue
        match = re.match(r"^class\s+(" + CLASS_NAME + r"|`[^`]+`)\s*(?:\[\"?([^\]\"]*)\"?\])?\s*(?::::\w+)?\s*(\{)?\s*(\})?$",
                         line)
        if match:
            node = _class_node(graph, match.group(1), namespaces[-1] if namespaces else None)
            if match.group(2):
                node.label = clip(match.group(2))
            if match.group(3) and not match.group(4):
                current = node
            continue
        match = re.match(r"^<<(.+)>>\s*(" + CLASS_NAME + r")$", line)
        if match:
            _class_node(graph, match.group(2)).stereotype = match.group(1).strip()
            continue
        match = RELATION.match(line)
        if match:
            source = _class_node(graph, match.group(1), namespaces[-1] if namespaces else None)
            target = _class_node(graph, match.group(7), namespaces[-1] if namespaces else None)
            graph.add_edge(Edge(source.id, target.id, unquote(match.group(8) or ""),
                                "dashed" if match.group(4) == ".." else "solid",
                                END_HEADS.get(match.group(5) or "", "none"), END_HEADS.get(match.group(3) or "", "none"),
                                match.group(6) or "", match.group(2) or ""))
            continue
        match = re.match(r"^(" + CLASS_NAME + r")\s*:\s*(.+)$", line)
        if match:
            _class_node(graph, match.group(1)).members.append(clip(match.group(2).strip()))
            continue
        if re.match(r"^(note|link|callback|click|style|classDef|cssClass)\b", line):
            graph.attrs.setdefault("mermaid_extra", []).append(line)
            continue
        graph.warnings.append(f"Mermaid line not understood: {line[:80]}")
