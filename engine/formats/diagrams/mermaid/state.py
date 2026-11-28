"""Reading state diagrams: states, transitions and composite states."""

from __future__ import annotations

import re

from engine.formats.diagrams.model import (Cluster, Edge, Graph, clip,
                                   normal_direction)

from engine.formats.diagrams.mermaid.common import STYLE_LINE, unquote


# ---------------------------------------------------------------------------
# State diagrams
# ---------------------------------------------------------------------------

STATE_EDGE = re.compile(r"^(\[\*\]|[\w.]+)\s*-->\s*(\[\*\]|[\w.]+)\s*(?::\s*(.*))?$")


def _state(graph: Graph, name: str, scope: str | None, as_target: bool) -> str:
    if name == "[*]":
        prefix = f"{scope}_" if scope else ""
        node_id = f"{prefix}__end" if as_target else f"{prefix}__start"
        node = graph.node(node_id, "", "end" if as_target else "start")
    else:
        node = graph.node(name, None, "round")
    if scope and node.parent is None and node.id != scope:
        node.parent = scope
    return node.id


def _parse_state(graph: Graph, body: list[str]) -> None:
    scopes: list[str] = []
    in_note = False
    for raw in body:
        line = raw.strip()
        if not line:
            continue
        if in_note:
            in_note = line.lower() != "end note"
            continue
        scope = scopes[-1] if scopes else None
        if line.lower().startswith("direction "):
            graph.direction = normal_direction(line.split()[1])
            continue
        if line == "}":
            if scopes:
                scopes.pop()
            continue
        if line in ("--", "||"):
            continue                                   # concurrent regions: drawn as one composite state
        match = re.match(r"^note\s+(left|right)\s+of\s+([\w.]+)\s*(:)?(.*)$", line, re.IGNORECASE)
        if match:
            in_note = not match.group(3)
            continue
        match = re.match(r"^state\s+\"([^\"]*)\"\s+as\s+([\w.]+)\s*(\{)?$", line)
        if match:
            node = graph.node(match.group(2), match.group(1), "round")
            if scope and node.parent is None:
                node.parent = scope
            if match.group(3):
                _open_composite(graph, node.id, match.group(1), scope, scopes)
            continue
        match = re.match(r"^state\s+([\w.]+)\s*(<<\s*(\w+)\s*>>)?\s*(\{)?$", line)
        if match:
            if match.group(4):
                _open_composite(graph, match.group(1), match.group(1), scope, scopes)
                continue
            node = graph.node(match.group(1), None, "round")
            if scope and node.parent is None:
                node.parent = scope
            kind = (match.group(3) or "").lower()
            if kind:
                node.stereotype = kind
                node.shape = {"choice": "diamond", "fork": "fork", "join": "fork"}.get(kind, node.shape)
            continue
        match = STATE_EDGE.match(line)
        if match:
            edge = Edge(_state(graph, match.group(1), scope, False), _state(graph, match.group(2), scope, True),
                        unquote(match.group(3) or ""))
            graph.add_edge(edge)
            continue
        match = re.match(r"^([\w.]+)\s*:\s*(.+)$", line)
        if match:
            node = graph.node(match.group(1), None, "round")
            if not node.label:
                node.label = clip(match.group(2).strip())
            else:
                node.members.append(clip(match.group(2).strip()))
            continue
        if re.match(r"^[\w.]+$", line):
            node = graph.node(line, None, "round")
            if scope and node.parent is None:
                node.parent = scope
            continue
        if STYLE_LINE.match(line):
            graph.attrs.setdefault("mermaid_extra", []).append(line)
            continue
        graph.warnings.append(f"Mermaid line not understood: {line[:80]}")
    for cid in graph.clusters:
        graph.nodes.pop(cid, None)
    for edge in list(graph.edges):
        # A transition from / to a composite state is drawn from / to a state inside it (lhead / ltail kept for
        # writing it back): into its start, out of its end when something reaches that end, else its last state
        if edge.target in graph.clusters:
            edge.attrs["lhead"] = edge.target
            edge.target = _inside(graph, edge.target, last=False)
        if edge.source in graph.clusters:
            edge.attrs["ltail"] = edge.source
            edge.source = _inside(graph, edge.source, last=True)


def _inside(graph: Graph, cid: str, last: bool) -> str:
    members = [n for n in graph.nodes.values() if n.parent == cid]
    wanted = "end" if last else "start"
    reached = {e.target for e in graph.edges}
    for node in members:
        if node.shape == wanted and (not last or node.id in reached):
            return node.id
    ordinary = [n for n in members if n.shape not in ("start", "end")]
    if ordinary:
        return (ordinary[-1] if last else ordinary[0]).id
    return _state(graph, "[*]", cid, as_target=last)


def _open_composite(graph: Graph, cid: str, label: str, scope: str | None, scopes: list[str]) -> None:
    graph.clusters[cid] = Cluster(cid, clip(label), scope)
    graph.nodes.pop(cid, None)                         # a composite state is a group, not a box of its own
    scopes.append(cid)
