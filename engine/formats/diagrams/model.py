"""
The diagram model shared by every syntax: a Graph of nodes, edges and nested clusters (flowcharts, class, ER and
state diagrams, Graphviz graphs, draw.io pages), or of participants and ordered messages (sequence diagrams).

Every reader (drawio.py, mermaid.py, plantuml.py, dot.py) produces a Graph and every writer reads one, so converting
is reading one syntax and writing another. What a syntax cannot say is dropped by its writer and noted in
Graph.warnings (e.g. a Mermaid class diagram's methods written to Graphviz become label lines).

The JSON form (graph_from_json / graph_to_json) is what create_diagram accepts from a model:
  {"kind": "flowchart", "direction": "LR", "title": "...",
   "nodes": [{"id": "a", "label": "Start", "shape": "stadium", "group": "g1", "members": ["+name: str"]}],
   "edges": [{"from": "a", "to": "b", "label": "yes", "style": "dashed", "arrow": "arrow"}],
   "groups": [{"id": "g1", "label": "Backend", "parent": null}],
   "messages": [{"from": "a", "to": "b", "label": "GET /", "style": "dashed", "arrow": "arrow"}],
   "notes": [{"text": "...", "over": ["a"], "after": 0}],
   "fragments": [{"kind": "loop", "label": "every minute", "start": 0, "end": 2}]}

Untrusted input: the readers bound the sizes (MAX_SOURCE_BYTES, MAX_NODES, MAX_EDGES, MAX_LABEL_CHARS) and raise
DiagramError with a readable reason.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MAX_SOURCE_BYTES = 8 * 1024 * 1024          # one diagram source (a compressed draw.io page counts uncompressed)
MAX_NODES = 5000
MAX_EDGES = 20000
MAX_LABEL_CHARS = 2000
MAX_CLUSTER_DEPTH = 100                     # groups inside groups; the writers and layouts recurse on it

KINDS = ("flowchart", "sequence", "class", "er", "state", "graph")
DIRECTIONS = ("TB", "LR", "BT", "RL")
SHAPES = ("rect", "round", "stadium", "ellipse", "circle", "doublecircle", "diamond", "hexagon", "parallelogram",
          "trapezoid", "cylinder", "subroutine", "note", "text", "start", "end", "fork", "actor", "class", "entity",
          "flag")
# Edge ends: arrow (filled), open (a V), triangle (hollow: inheritance / realisation), diamond (filled: composition),
# odiamond (hollow: aggregation), circle, cross, none
HEADS = ("arrow", "open", "triangle", "diamond", "odiamond", "circle", "cross", "none")
STYLES = ("solid", "dashed", "dotted", "thick", "invisible")


class DiagramError(ValueError):
    """The diagram cannot be read or written (the text says why)."""


@dataclass
class Node:
    id: str
    label: str = ""
    shape: str = "rect"
    parent: str | None = None                 # id of the cluster that contains the node
    members: list[str] = field(default_factory=list)    # class attributes / methods, ER attributes, state lines
    stereotype: str = ""                      # <<interface>>, <<choice>>...
    geometry: tuple[float, float, float, float] | None = None    # x, y, w, h from the file (draw.io), absolute
    attrs: dict = field(default_factory=dict)  # syntax-specific details kept for a round trip (style, fill colour)

    @property
    def text(self) -> str:
        return self.label if self.label != "" else self.id


@dataclass
class Edge:
    source: str
    target: str
    label: str = ""
    style: str = "solid"
    head: str = "arrow"                       # the target end
    tail: str = "none"                        # the source end
    head_label: str = ""                      # cardinality / role text at the target end
    tail_label: str = ""
    points: list[tuple[float, float]] = field(default_factory=list)   # waypoints from the file (draw.io), absolute
    attrs: dict = field(default_factory=dict)


@dataclass
class Cluster:
    id: str
    label: str = ""
    parent: str | None = None
    geometry: tuple[float, float, float, float] | None = None


@dataclass
class Message:
    """One message of a sequence diagram, in order."""
    source: str
    target: str
    label: str = ""
    style: str = "solid"                      # solid = call, dashed = reply
    head: str = "arrow"                       # arrow | open (async) | cross (lost) | none


@dataclass
class Note:
    text: str
    over: list[str]
    after: int = -1                           # index of the message it follows (-1: before the first)
    side: str = "over"                        # over | left | right


@dataclass
class Fragment:
    kind: str                                 # loop | alt | opt | par | critical | break | group | rect
    label: str
    start: int                                # first message index inside
    end: int                                  # last message index inside (inclusive; < start when empty)
    sections: list[tuple[int, str]] = field(default_factory=list)   # (first message index, label) of else / and


@dataclass
class Graph:
    kind: str = "flowchart"
    directed: bool = True
    direction: str = "TB"
    title: str = ""
    nodes: dict[str, Node] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    clusters: dict[str, Cluster] = field(default_factory=dict)
    messages: list[Message] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    fragments: list[Fragment] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    source_format: str = ""                   # mermaid | plantuml | dot | drawio | json
    attrs: dict = field(default_factory=dict)  # syntax-specific lines kept for a round trip (Mermaid classDef...)

    def node(self, node_id: str, label: str | None = None, shape: str | None = None) -> Node:
        """The node with this id, created when missing; a label / shape given later fills a default one."""
        node_id = str(node_id)
        found = self.nodes.get(node_id)
        if found is None:
            if len(self.nodes) >= MAX_NODES:
                raise DiagramError(f"too many nodes (limit {MAX_NODES})")
            found = self.nodes[node_id] = Node(node_id, clip(label) if label is not None else "", shape or "rect")
            return found
        if label is not None and label != "":
            found.label = clip(label)
        if shape and (found.shape == "rect" or shape != "rect"):
            found.shape = shape
        return found

    def add_edge(self, edge: Edge) -> Edge:
        if len(self.edges) >= MAX_EDGES:
            raise DiagramError(f"too many edges (limit {MAX_EDGES})")
        edge.label = clip(edge.label)
        self.edges.append(edge)
        return edge

    def add_message(self, message: Message) -> Message:
        if len(self.messages) >= MAX_EDGES:
            raise DiagramError(f"too many messages (limit {MAX_EDGES})")
        message.label = clip(message.label)
        self.messages.append(message)
        return message

    def add_note(self, note: Note) -> Note:
        if len(self.notes) + len(self.fragments) >= MAX_EDGES:     # (review 2026-10-29)
            raise DiagramError(f"too many notes and blocks (limit {MAX_EDGES})")
        self.notes.append(note)
        return note

    def add_fragment(self, fragment: Fragment) -> Fragment:
        if len(self.notes) + len(self.fragments) >= MAX_EDGES:     # (review 2026-10-29)
            raise DiagramError(f"too many notes and blocks (limit {MAX_EDGES})")
        self.fragments.append(fragment)
        return fragment

    def cluster_chain(self, cluster_id: str | None) -> list[str]:
        """The cluster and its ancestors, innermost first (a cycle in the parents stops the walk)."""
        chain: list[str] = []
        while cluster_id and cluster_id in self.clusters and cluster_id not in chain:
            chain.append(cluster_id)
            cluster_id = self.clusters[cluster_id].parent
        return chain

    def check_nesting(self) -> None:
        """Raises DiagramError when groups nest deeper than MAX_CLUSTER_DEPTH (the writers recurse on the nesting
        and the layouts walk every chain) (review 2026-10-29)."""
        for cluster_id in self.clusters:
            depth, seen = 0, set()
            while cluster_id in self.clusters and cluster_id not in seen:
                seen.add(cluster_id)
                depth += 1
                if depth > MAX_CLUSTER_DEPTH:
                    raise DiagramError(f"groups nested too deep (limit {MAX_CLUSTER_DEPTH} levels)")
                cluster_id = self.clusters[cluster_id].parent

    def stats(self) -> str:
        if self.kind == "sequence":
            return f"{len(self.nodes)} participants, {len(self.messages)} messages"
        text = f"{len(self.nodes)} nodes, {len(self.edges)} edges"
        if self.clusters:
            text += f", {len(self.clusters)} groups"
        return text


def clip(text: str) -> str:
    text = str(text)
    return text if len(text) <= MAX_LABEL_CHARS else text[:MAX_LABEL_CHARS] + "…"


def check_source(text: str | bytes, what: str = "diagram") -> None:
    if len(text) > MAX_SOURCE_BYTES:
        raise DiagramError(f"{what} too large ({len(text):,} bytes, limit {MAX_SOURCE_BYTES:,})")


SAFE_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def safe_id(text: str, taken: set[str]) -> str:
    """An identifier every syntax accepts (letters, digits, _), unique among `taken` (which it joins)."""
    base = re.sub(r"\W+", "_", str(text), flags=re.ASCII).strip("_") or "n"
    if base[0].isdigit():
        base = "n" + base
    candidate, number = base, 2
    while candidate in taken:
        candidate, number = f"{base}_{number}", number + 1
    taken.add(candidate)
    return candidate


# ---------------------------------------------------------------------------
# The JSON form
# ---------------------------------------------------------------------------

ARROWS = {"arrow": ("arrow", "none"), "none": ("none", "none"), "both": ("arrow", "arrow"), "open": ("open", "none"),
          "back": ("none", "arrow")}


def normal_direction(value) -> str:
    """TB / LR / BT / RL from any spelling (TD = TB, lower case); TB when unknown."""
    text = str(value or "").strip().upper().replace("TD", "TB")
    return text if text in DIRECTIONS else "TB"


def _index(value, what: str) -> int:
    """A message index of the JSON form (DiagramError, not a bare ValueError / OverflowError, when it is none)."""
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        raise DiagramError(f"{what} must be a message number, not {value!r}") from None


def _pick(value, allowed: tuple[str, ...], default: str) -> str:
    value = str(value or "").strip().lower()
    return value if value in allowed else default


def graph_from_json(data: dict) -> Graph:
    """A Graph from the JSON form (see the module docstring); DiagramError on what cannot be used."""
    if not isinstance(data, dict):
        raise DiagramError("the graph must be a JSON object with nodes and edges (or participants and messages)")
    kind = _pick(data.get("kind") or data.get("type"), KINDS, "")
    if not kind:
        kind = "sequence" if data.get("messages") else "flowchart"
    graph = Graph(kind=kind, directed=bool(data.get("directed", True)), title=str(data.get("title") or ""),
                  direction=normal_direction(data.get("direction")), source_format="json")
    for raw in data.get("groups") or data.get("clusters") or []:
        if not isinstance(raw, dict) or not raw.get("id"):
            raise DiagramError(f"a group needs an id: {raw!r}")
        cid = str(raw["id"])
        graph.clusters[cid] = Cluster(cid, str(raw.get("label") or raw.get("title") or cid),
                                      str(raw["parent"]) if raw.get("parent") else None)
    raw_nodes = data.get("nodes") or data.get("participants") or []
    if not isinstance(raw_nodes, list):
        raise DiagramError("nodes must be a list")
    for raw in raw_nodes:
        if isinstance(raw, str):
            graph.node(raw)
            continue
        if not isinstance(raw, dict) or raw.get("id") in (None, ""):
            raise DiagramError(f"a node needs an id: {raw!r}")
        node = graph.node(str(raw["id"]), str(raw.get("label") or ""), _pick(raw.get("shape"), SHAPES, "rect"))
        group = raw.get("group") or raw.get("parent")
        if group:
            group = str(group)
            graph.clusters.setdefault(group, Cluster(group, group))
            node.parent = group
        members = raw.get("members") or raw.get("attributes") or []
        node.members = [clip(m) for m in (members if isinstance(members, list) else [members])][:200]
        node.stereotype = str(raw.get("stereotype") or "")
    for raw in data.get("edges") or []:
        if isinstance(raw, (list, tuple)) and len(raw) >= 2:
            raw = {"from": raw[0], "to": raw[1], "label": raw[2] if len(raw) > 2 else ""}
        if not isinstance(raw, dict) or raw.get("from") in (None, "") or raw.get("to") in (None, ""):
            raise DiagramError(f"an edge needs from and to: {raw!r}")
        head, tail = ARROWS.get(str(raw.get("arrow") or "").lower(), ("arrow" if graph.directed else "none", "none"))
        edge = Edge(graph.node(str(raw["from"])).id, graph.node(str(raw["to"])).id, str(raw.get("label") or ""),
                    _pick(raw.get("style"), STYLES, "solid"), _pick(raw.get("head"), HEADS, head),
                    _pick(raw.get("tail"), HEADS, tail), str(raw.get("head_label") or ""),
                    str(raw.get("tail_label") or ""))
        graph.add_edge(edge)
    for raw in data.get("messages") or []:
        if isinstance(raw, (list, tuple)) and len(raw) >= 2:
            raw = {"from": raw[0], "to": raw[1], "label": raw[2] if len(raw) > 2 else ""}
        if not isinstance(raw, dict) or raw.get("from") in (None, "") or raw.get("to") in (None, ""):
            raise DiagramError(f"a message needs from and to: {raw!r}")
        graph.add_message(Message(graph.node(str(raw["from"])).id, graph.node(str(raw["to"])).id,
                                  str(raw.get("label") or ""), _pick(raw.get("style"), STYLES, "solid"),
                                  _pick(raw.get("arrow") or raw.get("head"), HEADS, "arrow")))
    if len(data.get("notes") or []) + len(data.get("fragments") or []) > MAX_EDGES:
        raise DiagramError(f"too many notes and blocks (limit {MAX_EDGES})")
    for raw in data.get("notes") or []:
        if isinstance(raw, dict) and raw.get("text"):
            over = raw.get("over") or []
            over = [str(o) for o in (over if isinstance(over, list) else [over]) if str(o) in graph.nodes]
            graph.notes.append(Note(clip(raw["text"]), over or list(graph.nodes)[:1], _index(raw.get("after", -1), "after"),
                                    _pick(raw.get("side"), ("over", "left", "right"), "over")))
    for raw in data.get("fragments") or []:
        if isinstance(raw, dict):
            graph.fragments.append(Fragment(str(raw.get("kind") or "group"), str(raw.get("label") or ""),
                                            _index(raw.get("start", 0), "start"), _index(raw.get("end", 0), "end")))
    if graph.kind == "sequence" and not graph.messages and graph.edges:
        # A sequence given as edges: the edges are the messages, in order
        graph.messages = [Message(e.source, e.target, e.label, e.style, e.head) for e in graph.edges]
        graph.edges = []
    for node in graph.nodes.values():
        if node.parent and node.parent not in graph.clusters:
            node.parent = None
    if not graph.nodes:
        raise DiagramError("the graph has no nodes")
    return graph


def graph_to_json(graph: Graph) -> dict:
    data: dict = {"kind": graph.kind, "direction": graph.direction, "directed": graph.directed}
    if graph.title:
        data["title"] = graph.title
    if graph.clusters:
        data["groups"] = [{"id": c.id, "label": c.label, "parent": c.parent} for c in graph.clusters.values()]
    nodes = []
    for node in graph.nodes.values():
        item: dict = {"id": node.id, "label": node.text, "shape": node.shape}
        if node.parent:
            item["group"] = node.parent
        if node.members:
            item["members"] = list(node.members)
        if node.stereotype:
            item["stereotype"] = node.stereotype
        nodes.append(item)
    data["nodes"] = nodes
    if graph.kind == "sequence":
        data["messages"] = [{"from": m.source, "to": m.target, "label": m.label, "style": m.style, "arrow": m.head}
                            for m in graph.messages]
        if graph.notes:
            data["notes"] = [{"text": n.text, "over": n.over, "after": n.after, "side": n.side} for n in graph.notes]
        if graph.fragments:
            data["fragments"] = [{"kind": f.kind, "label": f.label, "start": f.start, "end": f.end}
                                 for f in graph.fragments]
    else:
        edges = []
        for edge in graph.edges:
            item = {"from": edge.source, "to": edge.target}
            for key, value, default in (("label", edge.label, ""), ("style", edge.style, "solid"),
                                        ("head", edge.head, "arrow"), ("tail", edge.tail, "none"),
                                        ("head_label", edge.head_label, ""), ("tail_label", edge.tail_label, "")):
                if value != default:
                    item[key] = value
            edges.append(item)
        data["edges"] = edges
    return data
