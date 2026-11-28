"""
Graphviz DOT (graphviz.org/doc/info/lang.html): reading and writing.

The reader is a tokenizer + recursive-descent parser of the DOT grammar: [strict] graph | digraph, node / edge /
attribute statements, `a -> b -> c` chains, subgraphs as edge ends ({a b} -> c), nested subgraphs (those named
cluster* are drawn as groups), node and edge defaults per scope, quoted strings with escapes and `+` concatenation,
HTML labels (tags removed), comments (// /* */ #). Labels: \\n \\l \\r are line breaks, \\N the node name, a record
label ({a|b|c}) is shown as lines. Kept for the drawing: shape, label, style (dashed / dotted / bold / invis), dir,
arrowhead / arrowtail, headlabel / taillabel, rankdir, lhead / ltail. Other attributes are kept on the nodes / edges
(attrs) and written back.

Nothing in a DOT file is executed; Graphviz itself is used only to render (renderers.py), in the sandbox.
"""

from __future__ import annotations

import html
import re

from engine.formats.diagrams.model import (Cluster, DiagramError, Edge, Graph, check_source, clip, normal_direction)

TOKEN = re.compile(r"""
    (?P<ws>\s+|//[^\n]*|/\*.*?\*/|^\#[^\n]*)
  | (?P<edgeop>->|--)
  | (?P<punct>[{}\[\];,=:+])
  | (?P<string>"(?:\\.|[^"\\])*")
  | (?P<html><)
  | (?P<id>-?(?:\.\d+|\d+(?:\.\d*)?)|[A-Za-z_\x80-\U0010ffff][A-Za-z0-9_\x80-\U0010ffff]*)
""", re.VERBOSE | re.DOTALL | re.MULTILINE)
SHAPES_IN = {"box": "rect", "rect": "rect", "rectangle": "rect", "square": "rect", "ellipse": "ellipse",
             "oval": "ellipse", "circle": "circle", "point": "start", "doublecircle": "doublecircle",
             "diamond": "diamond", "hexagon": "hexagon", "parallelogram": "parallelogram", "trapezium": "trapezoid",
             "cylinder": "cylinder", "note": "note", "plaintext": "text", "plain": "text", "none": "text",
             "record": "class", "mrecord": "class", "box3d": "subroutine", "component": "subroutine",
             "cds": "flag", "folder": "rect", "tab": "rect", "octagon": "hexagon", "star": "circle",
             "invtrapezium": "trapezoid", "underline": "text", "egg": "ellipse", "doubleoctagon": "hexagon"}
SHAPES_OUT = {"rect": "box", "round": "box", "stadium": "box", "ellipse": "ellipse", "circle": "circle",
              "doublecircle": "doublecircle", "diamond": "diamond", "hexagon": "hexagon",
              "parallelogram": "parallelogram", "trapezoid": "trapezium", "cylinder": "cylinder",
              "subroutine": "box3d", "note": "note", "text": "plaintext", "start": "circle", "end": "doublecircle",
              "fork": "box", "actor": "box", "class": "record", "entity": "record", "flag": "cds"}
HEADS_IN = {"normal": "arrow", "vee": "open", "open": "open", "empty": "triangle", "onormal": "triangle",
            "diamond": "diamond", "odiamond": "odiamond", "dot": "circle", "odot": "circle", "tee": "cross",
            "none": "none", "inv": "arrow", "box": "diamond", "obox": "odiamond", "crow": "open"}
HEADS_OUT = {"arrow": "normal", "open": "vee", "triangle": "empty", "diamond": "diamond", "odiamond": "odiamond",
             "circle": "odot", "cross": "tee", "none": "none"}
KNOWN_NODE = {"label", "shape"}
KNOWN_EDGE = {"label", "style", "dir", "arrowhead", "arrowtail", "headlabel", "taillabel", "lhead", "ltail"}
FONT_KEYS = {"fontname", "fontsize", "fontcolor"}        # the writer sets its own font: not kept per node / edge
MAX_NESTING = 100                                        # subgraphs inside one another
ATTRIBUTE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")    # a kept attribute is written back only with such a name


def looks_like_dot(text: str) -> bool:
    head = re.sub(r"//[^\n]*|/\*.*?\*/|^#[^\n]*", "", text[:4096], flags=re.DOTALL | re.MULTILINE)
    return bool(re.match(r"\s*(strict\s+)?(di)?graph\b[^{]*\{", head, re.IGNORECASE))


def _tokens(text: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    pos = 0
    while pos < len(text):
        match = TOKEN.match(text, pos)
        if not match:
            raise DiagramError(f"DOT: unexpected character {text[pos]!r} at offset {pos}")
        kind = match.lastgroup
        if kind == "html":
            depth, end = 0, pos
            while end < len(text):
                if text[end] == "<":
                    depth += 1
                elif text[end] == ">":
                    depth -= 1
                    if depth == 0:
                        break
                end += 1
            if depth:
                raise DiagramError("DOT: unterminated HTML label")
            tokens.append(("html", text[pos + 1:end]))
            pos = end + 1
            continue
        if kind != "ws":
            value = match.group(kind)
            if kind == "string":
                value = re.sub(r'\\(["\\\n])', lambda m: "" if m.group(1) == "\n" else m.group(1), value[1:-1]) \
                    if '\\' in value else value[1:-1]
            tokens.append((kind, value))
        pos = match.end()
    return tokens


def _html_text(markup: str) -> str:
    markup = re.sub(r"<br\s*/?>|</tr>", "\n", markup, flags=re.IGNORECASE)
    return html.unescape(re.sub(r"<[^>]+>", "", markup)).strip()


def label_text(raw: str, node_id: str = "", is_html: bool = False) -> str:
    if is_html:
        return _html_text(raw)
    text = raw.replace("\\N", node_id).replace("\\G", "")
    text = re.sub(r"\\[nlr]", "\n", text).rstrip("\n")
    return text


def record_lines(label: str) -> list[str]:
    """{a|b|c} record fields as lines (ports <p> removed)."""
    fields = re.split(r"(?<!\\)[|{}]", label)
    lines = [line for f in fields for line in re.sub(r"(?<!\\)<[^>]*>", "", f).splitlines()]
    return [re.sub(r"\\(.)", r"\1", line).strip() for line in lines if line.strip()]


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]], graph: Graph):
        self.tokens = tokens
        self.index = 0
        self.graph = graph
        self.anonymous = 0
        self.depth = 0

    def peek(self, offset: int = 0) -> tuple[str, str]:
        position = self.index + offset
        return self.tokens[position] if position < len(self.tokens) else ("eof", "")

    def take(self) -> tuple[str, str]:
        token = self.peek()
        self.index += 1
        return token

    def expect(self, value: str) -> None:
        kind, found = self.take()
        if found != value or kind not in ("punct", "edgeop"):
            raise DiagramError(f"DOT: expected {value!r}, found {found!r}")

    def identifier(self) -> tuple[str, bool]:
        kind, value = self.take()
        if kind not in ("id", "string", "html"):
            raise DiagramError(f"DOT: expected a name, found {value!r}")
        while kind == "string" and self.peek() == ("punct", "+") and self.peek(1)[0] == "string":
            self.take()
            value += self.take()[1]
        return value, kind == "html"

    def attr_list(self) -> dict[str, tuple[str, bool]]:
        attrs: dict[str, tuple[str, bool]] = {}
        while self.peek() == ("punct", "["):
            self.take()
            while self.peek() != ("punct", "]"):
                if self.peek()[0] == "eof":
                    raise DiagramError("DOT: unterminated attribute list")
                key, _ = self.identifier()
                value: tuple[str, bool] = ("true", False)
                if self.peek() == ("punct", "="):
                    self.take()
                    value = self.identifier()
                attrs[key.lower()] = value
                if self.peek()[1] in (",", ";"):
                    self.take()
            self.take()
        return attrs

    def parse(self) -> None:
        if self.peek()[1].lower() == "strict":
            self.take()
        kind, word = self.take()
        if word.lower() not in ("graph", "digraph"):
            raise DiagramError("not a DOT graph (it must start with graph or digraph)")
        self.graph.directed = word.lower() == "digraph"
        if self.peek()[0] in ("id", "string", "html"):
            self.graph.attrs["dot_name"] = self.identifier()[0]
        self.expect("{")
        self.statements(None, {}, {})
        self.expect("}")

    def statements(self, cluster: str | None, node_defaults: dict, edge_defaults: dict) -> list[str]:
        """Parses until the closing brace (not consumed); returns the node ids met in this scope."""
        node_defaults, edge_defaults = dict(node_defaults), dict(edge_defaults)
        members: list[str] = []
        while self.peek() != ("punct", "}"):
            if self.peek()[0] == "eof":
                raise DiagramError("DOT: missing closing brace")
            if self.peek()[1] == ";":
                self.take()
                continue
            kind, word = self.peek()
            lowered = word.lower() if kind == "id" else ""
            if lowered in ("graph", "node", "edge") and self.peek(1) == ("punct", "["):
                self.take()
                attrs = self.attr_list()
                if lowered == "node":
                    node_defaults.update(attrs)
                elif lowered == "edge":
                    edge_defaults.update(attrs)
                else:
                    self.graph_attrs(attrs, cluster)
                continue
            if self.peek(1) == ("punct", "=") and kind in ("id", "string"):
                key, _ = self.identifier()
                self.take()
                self.graph_attrs({key.lower(): self.identifier()}, cluster)
                continue
            ends = self.end_point(cluster, node_defaults, edge_defaults)
            members += ends
            chain = [ends]
            while self.peek()[0] == "edgeop":
                self.take()
                following = self.end_point(cluster, node_defaults, edge_defaults)
                members += following
                chain.append(following)
            if len(chain) == 1:
                attrs = self.attr_list()
                if attrs and len(ends) == 1:
                    for node_id in ends:
                        self.apply_node(node_id, attrs)
                continue
            attrs = {**edge_defaults, **self.attr_list()}
            for sources, targets in zip(chain, chain[1:]):
                for source in sources:
                    for target in targets:
                        self.graph.add_edge(self.edge(source, target, attrs))
        return members

    def graph_attrs(self, attrs: dict, cluster: str | None) -> None:
        for key, (value, is_html) in attrs.items():
            if key == "rankdir" and cluster is None:
                self.graph.direction = normal_direction(value)
            elif key == "label":
                text = clip(label_text(value, "", is_html))
                if cluster is None:
                    self.graph.title = text
                else:
                    self.graph.clusters[cluster].label = text

    def end_point(self, cluster: str | None, node_defaults: dict, edge_defaults: dict) -> list[str]:
        kind, word = self.peek()
        if (kind == "id" and word.lower() == "subgraph") or self.peek() == ("punct", "{"):
            name = None
            if kind == "id":
                self.take()
                if self.peek()[0] in ("id", "string"):
                    name = self.identifier()[0]
            self.expect("{")
            if name is None:
                self.anonymous += 1
                name = f"__subgraph{self.anonymous}"
            inner = cluster
            if name.lower().startswith("cluster"):
                inner = cluster_key(name)
                self.graph.clusters.setdefault(inner, Cluster(inner, "", cluster))
            self.depth += 1
            if self.depth > MAX_NESTING:
                raise DiagramError(f"DOT: subgraphs nested more than {MAX_NESTING} deep")
            members = self.statements(inner, node_defaults, edge_defaults)
            self.depth -= 1
            self.expect("}")
            return list(dict.fromkeys(members))
        node_id, _ = self.identifier()
        if self.peek() == ("punct", ":"):               # port (and compass point): drawn at the node
            self.take()
            self.identifier()
            if self.peek() == ("punct", ":"):
                self.take()
                self.identifier()
        fresh = node_id not in self.graph.nodes
        node = self.graph.node(node_id)
        if fresh:
            node.parent = cluster
            if node_defaults:
                self.apply_node(node_id, node_defaults)
        return [node_id]

    def apply_node(self, node_id: str, attrs: dict) -> None:
        node = self.graph.nodes[node_id]
        shape = attrs.get("shape", (None, False))[0]
        if shape:
            node.shape = SHAPES_IN.get(shape.lower(), "rect")
            node.attrs["dot_shape"] = shape
        if "label" in attrs:
            raw, is_html = attrs["label"]
            text = label_text(raw, node_id, is_html)
            if (shape or node.attrs.get("dot_shape", "")).lower() in ("record", "mrecord") and not is_html:
                lines = record_lines(text)
                stereotype = re.fullmatch(r"<<(.+)>>", lines[0]) if len(lines) > 1 else None
                if stereotype:
                    node.stereotype = stereotype.group(1)
                    lines = lines[1:]
                node.label = clip(lines[0] if lines else node_id)
                node.members = [clip(line) for line in lines[1:]]
            else:
                node.label = clip(text)
        if "style" in attrs and "rounded" in attrs["style"][0] and node.shape == "rect":
            node.shape = "round"
        for key, (value, _) in attrs.items():
            if key not in KNOWN_NODE and key not in FONT_KEYS and ATTRIBUTE_NAME.fullmatch(key):
                node.attrs.setdefault("dot", {})[key] = value

    def edge(self, source: str, target: str, attrs: dict) -> Edge:
        directed = self.graph.directed
        direction = attrs.get("dir", ("forward" if directed else "none", False))[0].lower()
        head = HEADS_IN.get(attrs.get("arrowhead", ("normal", False))[0].lower().lstrip("lr"), "arrow")
        tail = HEADS_IN.get(attrs.get("arrowtail", ("normal", False))[0].lower().lstrip("lr"), "arrow")
        if direction == "forward":
            tail = "none"
        elif direction == "back":
            head = "none"
        elif direction == "none":
            head = tail = "none"
        style_text = attrs.get("style", ("", False))[0].lower()
        style = "invisible" if "invis" in style_text else "dashed" if "dashed" in style_text else \
            "dotted" if "dotted" in style_text else "thick" if "bold" in style_text else "solid"
        label = label_text(attrs["label"][0], "", attrs["label"][1]) if "label" in attrs else ""
        edge = Edge(source, target, label, style, head, tail,
                    label_text(attrs["headlabel"][0]) if "headlabel" in attrs else "",
                    label_text(attrs["taillabel"][0]) if "taillabel" in attrs else "")
        for key in ("lhead", "ltail"):
            if key in attrs:
                edge.attrs[key] = cluster_key(attrs[key][0])
        for key, (value, _) in attrs.items():
            if key not in KNOWN_EDGE and key not in FONT_KEYS and ATTRIBUTE_NAME.fullmatch(key):
                edge.attrs.setdefault("dot", {})[key] = value
        return edge


def cluster_key(name: str) -> str:
    """The group id of a cluster subgraph: cluster_db -> db (the writer adds the prefix back)."""
    return name[8:] if name.lower().startswith("cluster_") and len(name) > 8 else name


def parse(text: str) -> Graph:
    check_source(text, "DOT source")
    graph = Graph(kind="graph", source_format="dot")
    _Parser(_tokens(text), graph).parse()
    if not graph.nodes:
        raise DiagramError("the DOT graph has no nodes")
    return graph


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def quote(text: str, escapes: bool = False) -> str:
    """A DOT name / string; escapes=True keeps the text's backslash escapes (a record label's \\l, \\|)."""
    text = str(text)
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", text) and text.lower() not in (
            "node", "edge", "graph", "digraph", "subgraph", "strict"):
        return text
    escaped = text if escapes else text.replace("\\", "\\\\")
    escaped = escaped.replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def _record(node) -> str:
    def field(text: str) -> str:
        return re.sub(r"([{}|<>\\])", r"\\\1", text)
    title = field(node.text) if not node.stereotype else f"\\<\\<{field(node.stereotype)}\\>\\>\\n{field(node.text)}"
    return "{" + title + ("|" + "\\l".join(field(m) for m in node.members) + "\\l" if node.members else "") + "}"


def write(graph: Graph) -> str:
    """DOT source of the graph (a sequence diagram becomes numbered message edges between the participants)."""
    graph.check_nesting()                    # the subgraph writer recurses (review 2026-10-29)
    directed = graph.directed or graph.kind == "sequence"
    op = "->" if directed else "--"
    lines = [f"{'digraph' if directed else 'graph'} {quote(graph.attrs.get('dot_name') or 'G')} {{"]
    if graph.direction != "TB":
        lines.append(f"    rankdir={graph.direction};")
    if graph.title:
        lines.append(f"    label={quote(graph.title)}; labelloc=t;")
    if graph.kind in ("class", "er") or any(e.attrs.get("lhead") or e.attrs.get("ltail") for e in graph.edges):
        lines.append("    compound=true;")
    lines.append('    node [fontname="Helvetica"]; edge [fontname="Helvetica"];')
    cluster_ids = {cid: cid if cid.lower().startswith("cluster") else f"cluster_{cid}" for cid in graph.clusters}

    def node_line(node) -> str:
        attrs = {}
        shape = node.attrs.get("dot_shape") or SHAPES_OUT.get(node.shape, "box")
        if node.members or node.shape in ("class", "entity"):
            shape = "record"
            attrs["label"] = quote(_record(node), escapes=True)
        elif node.text != node.id:
            attrs["label"] = quote(node.text)
        if shape != "ellipse" or node.attrs.get("dot_shape"):
            attrs["shape"] = shape
        if node.shape in ("round", "stadium"):
            attrs["style"] = "rounded"
        if node.shape in ("start", "end"):
            attrs.update({"label": '""', "width": "0.25", "style": "filled", "fillcolor": "black"})
        for key, value in node.attrs.get("dot", {}).items():
            attrs.setdefault(key, quote(value))
        rendered = ", ".join(f"{k}={v}" for k, v in attrs.items())
        return f"{quote(node.id)}{f' [{rendered}]' if rendered else ''};"

    def emit(cluster: str | None, indent: str) -> None:
        for cid, item in graph.clusters.items():
            if item.parent == cluster:
                lines.append(f"{indent}subgraph {quote(cluster_ids[cid])} {{")
                lines.append(f"{indent}    label={quote(item.label or cid)};")
                emit(cid, indent + "    ")
                lines.append(f"{indent}}}")
        for node in graph.nodes.values():
            if node.parent == cluster:
                lines.append(indent + node_line(node))
    emit(None, "    ")
    if graph.kind == "sequence":
        for number, message in enumerate(graph.messages, 1):
            attrs = [f"label={quote(f'{number}. {message.label}'.strip())}"]
            if message.style in ("dashed", "dotted"):
                attrs.append("style=dashed")
            lines.append(f"    {quote(message.source)} -> {quote(message.target)} [{', '.join(attrs)}];")
    for edge in graph.edges:
        attrs: dict[str, str] = {}
        if edge.label:
            attrs["label"] = quote(edge.label)
        if edge.style == "invisible":
            attrs["style"] = "invis"
        elif edge.style == "thick":
            attrs["style"] = "bold"
        elif edge.style in ("dashed", "dotted"):
            attrs["style"] = edge.style
        if directed:
            if edge.head == "none" and edge.tail == "none":
                attrs["dir"] = "none"
            elif edge.head != "none" and edge.tail != "none":
                attrs["dir"] = "both"
            elif edge.head == "none":
                attrs["dir"] = "back"
            if edge.head not in ("arrow", "none"):
                attrs["arrowhead"] = HEADS_OUT[edge.head]
            if edge.tail not in ("arrow", "none"):
                attrs["arrowtail"] = HEADS_OUT[edge.tail]
        if edge.head_label:
            attrs["headlabel"] = quote(edge.head_label)
        if edge.tail_label:
            attrs["taillabel"] = quote(edge.tail_label)
        for key in ("lhead", "ltail"):
            if edge.attrs.get(key) in cluster_ids:
                attrs[key] = quote(cluster_ids[edge.attrs[key]])
        for key, value in edge.attrs.get("dot", {}).items():
            attrs.setdefault(key, quote(value))
        rendered = ", ".join(f"{k}={v}" for k, v in attrs.items())
        lines.append(f"    {quote(edge.source)} {op} {quote(edge.target)}{f' [{rendered}]' if rendered else ''};")
    lines.append("}")
    return "\n".join(lines) + "\n"
