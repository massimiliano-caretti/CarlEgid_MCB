"""Reading flowcharts: node shapes, every link kind, chains and subgraphs."""

from __future__ import annotations

import re

from engine.formats.diagrams.model import (Cluster, Edge, Graph, clip,
                                   safe_id)

from engine.formats.diagrams.mermaid.common import _keep_style, unquote


# ---------------------------------------------------------------------------
# Flowchart
# ---------------------------------------------------------------------------

# (opener, closer, shape) longest first: the first opener that matches decides, the closer found decides the variant
SHAPE_DELIMITERS = (
    ("(((", (")))",), "doublecircle"), ("([", ("])",), "stadium"), ("[[", ("]]",), "subroutine"),
    ("[(", (")]",), "cylinder"), ("((", ("))",), "circle"), ("{{", ("}}",), "hexagon"),
    ("[/", ("/]", "\\]"), "parallelogram"), ("[\\", ("\\]", "/]"), "parallelogram"), (">", ("]",), "flag"),
    ("[", ("]",), "rect"), ("(", (")",), "round"), ("{", ("}",), "diamond"),
)
NODE_ID = re.compile(r"[^\s\[\](){}<>|&;:\"'=\-.,]+")
PLAIN_LINK = re.compile(r"\s*(<|o(?=-|=)|x(?=-|=))?(-{2,}>|-{3,}|-{2,}[ox](?=\s)|={2,}>|={3,}|={2,}[ox](?=\s)|"
                        r"-\.+->|-\.+-(?!>)|~~~+)\s*(?:\|([^|]*)\|)?\s*")
TEXT_LINK = re.compile(r"\s*(<|o|x)?(--|==|-\.)\s*([^\s\-=.>|][^|>]*?)\s*(-{2,}>|-{3,}|-{2,}[ox]|={2,}>|={3,}|"
                       r"={2,}[ox]|\.+->|\.+-)\s*")


def _parse_node_ref(graph: Graph, text: str, pos: int, cluster: str | None) -> tuple[str, int] | None:
    match = NODE_ID.match(text, pos)
    if not match:
        return None
    node_id = match.group(0)
    pos = match.end()
    label, shape, variant = None, None, None
    for opener, closers, kind in SHAPE_DELIMITERS:
        if not text.startswith(opener, pos):
            continue
        inner_start = pos + len(opener)
        if text.startswith('"', inner_start):
            quote_end = text.find('"', inner_start + 1)
            ends = [(text.find(closer, quote_end + 1), closer) for closer in closers] if quote_end > 0 else []
        else:
            ends = [(text.find(closer, inner_start), closer) for closer in closers]
        ends = [(index, closer) for index, closer in ends if index >= 0]
        if not ends:
            continue
        index, closer = min(ends)
        label = unquote(text[inner_start:index])
        shape = kind
        if opener in ("[/", "[\\") and closer != closers[0]:
            shape = "trapezoid"
        variant = opener + closer
        pos = index + len(closer)
        break
    style_class = re.match(r":::([\w-]+)", text[pos:])
    if style_class:
        pos += style_class.end()
    node = graph.node(node_id, label, shape)
    if variant:
        node.attrs["mermaid_shape"] = variant
    if cluster and node.parent is None and node_id not in graph.clusters:
        node.parent = cluster
    return node.id, pos


def _parse_group(graph: Graph, text: str, pos: int, cluster: str | None) -> tuple[list[str], int] | None:
    first = _parse_node_ref(graph, text, pos, cluster)
    if first is None:
        return None
    ids, pos = [first[0]], first[1]
    while True:
        match = re.match(r"\s*&\s*", text[pos:])
        if not match:
            return ids, pos
        found = _parse_node_ref(graph, text, pos + match.end(), cluster)
        if found is None:
            return ids, pos
        ids.append(found[0])
        pos = found[1]


def _link(text: str, pos: int) -> tuple[int, dict] | None:
    for pattern, textual in ((PLAIN_LINK, False), (TEXT_LINK, True)):
        match = pattern.match(text, pos)
        if not match:
            continue
        if textual:
            opener, body, label, closer = match.group(1), match.group(2) + match.group(4), match.group(3), match.group(4)
        else:
            opener, body, label = match.group(1), match.group(2), match.group(3)
            closer = body
        style = "invisible" if "~" in body else "thick" if "=" in body else "dashed" if "." in body else "solid"
        end = closer[-1]
        head = {">": "arrow", "o": "circle", "x": "cross"}.get(end, "none")
        tail = {"<": "arrow", "o": "circle", "x": "cross"}.get(opener or "", "none")
        return match.end(), {"label": unquote(label or "") if label else "", "style": style, "head": head,
                             "tail": tail}
    return None


def _split_statements(line: str) -> list[str]:
    parts, current, quoted = [], [], False
    for char in line:
        if char == '"':
            quoted = not quoted
        if char == ";" and not quoted:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return [p for p in parts if p.strip()]


def _parse_flowchart(graph: Graph, body: list[str]) -> None:
    stack: list[str] = []
    for raw in body:
        for statement in _split_statements(raw):
            line = statement.strip()
            if not line:
                continue
            lowered = line.lower()
            if lowered == "end":
                if stack:
                    stack.pop()
                continue
            if lowered.startswith("subgraph"):
                rest = line[len("subgraph"):].strip()
                match = re.match(r"([^\s\[\"]+)\s*\[(.*)\]\s*$", rest)
                taken = set(graph.clusters) | set(graph.nodes)
                if match:
                    cid, label = match.group(1), unquote(match.group(2))
                elif rest.startswith('"'):
                    label = unquote(rest)
                    cid = safe_id(label, taken)
                elif " " in rest:
                    label = rest
                    cid = safe_id(rest, taken)
                else:
                    cid = label = rest or safe_id("subgraph", taken)
                graph.clusters[cid] = Cluster(cid, clip(label), stack[-1] if stack else None)
                stack.append(cid)
                continue
            if lowered.startswith("direction "):
                continue
            if _keep_style(graph, line):
                continue
            _parse_chain(graph, line, stack[-1] if stack else None)


def _parse_chain(graph: Graph, line: str, cluster: str | None) -> None:
    group = _parse_group(graph, line, 0, cluster)
    if group is None:
        graph.warnings.append(f"Mermaid line not understood: {line[:80]}")
        return
    previous, pos = group
    while pos < len(line):
        link = _link(line, pos)
        if link is None:
            if line[pos:].strip():
                graph.warnings.append(f"Mermaid line partly understood: {line[:80]}")
            return
        pos, spec = link
        following = _parse_group(graph, line, pos, cluster)
        if following is None:
            graph.warnings.append(f"Mermaid link without a target: {line[:80]}")
            return
        targets, pos = following
        for source in previous:
            for target in targets:
                graph.add_edge(Edge(source, target, spec["label"], spec["style"], spec["head"], spec["tail"]))
        previous = targets
