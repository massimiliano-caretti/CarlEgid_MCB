"""PlantUML reading: sequence, class, activity and description diagrams into a Graph."""

from __future__ import annotations

import re

from engine.formats.diagrams.model import (SHAPES, Cluster, DiagramError, Edge, Fragment, Graph, Message, Note, clip,
                                           safe_id)

from engine.formats.diagrams.plantuml.syntax import (
    CLASS_ENDS, CLASS_RELATION, CLASS_WORDS, KEEP_LINE, MAX_LINE_CHARS, PARTICIPANT_WORDS, SEQUENCE_ARROW, _body,
    _kind, _unquote,
)


def parse(text: str) -> Graph:
    body = _body(text)
    skipped = body.count("\x00long")
    body = [line for line in body if line != "\x00long"]
    kind = _kind(body)
    graph = Graph(kind={"activity": "flowchart", "description": "flowchart"}.get(kind, kind),
                  source_format="plantuml")
    graph.attrs["plantuml_kind"] = kind
    if skipped:
        graph.warnings.append(f"{skipped} line(s) longer than {MAX_LINE_CHARS:,} characters skipped")
    for line in body:
        match = re.match(r"^title\s+(.*)$", line, re.IGNORECASE)
        if match:
            graph.title = match.group(1).strip()
        if KEEP_LINE.match(line):
            graph.attrs.setdefault("plantuml_extra", []).append(line)
            if line.lower() == "left to right direction":
                graph.direction = "LR"
    lines = [line for line in body if line and not KEEP_LINE.match(line) and not line.lower().startswith("title ")]
    {"sequence": _parse_sequence, "class": _parse_class, "activity": _parse_activity}.get(kind, _parse_description)(
        graph, lines)
    if not graph.nodes:
        raise DiagramError("the PlantUML diagram has no elements")
    return graph


# ---------------------------------------------------------------------------
# Sequence
# ---------------------------------------------------------------------------

def _parse_sequence(graph: Graph, lines: list[str]) -> None:
    open_blocks: list[Fragment] = []
    note_lines: list[str] | None = None
    note_target: tuple[str, list[str]] = ("over", [])
    for line in lines:
        if note_lines is not None:
            if re.match(r"^end\s*note$", line, re.IGNORECASE):
                graph.add_note(Note(clip("\n".join(note_lines)), note_target[1], len(graph.messages) - 1, note_target[0]))
                note_lines = None
            else:
                note_lines.append(line)
            continue
        match = re.match(r"^(" + "|".join(PARTICIPANT_WORDS) + r")\s+(\"[^\"]+\"|[\w.]+)(?:\s+as\s+(\"[^\"]+\"|[\w.]+))?",
                         line, re.IGNORECASE)
        if match:
            first, second = _unquote(match.group(2)), _unquote(match.group(3)) if match.group(3) else None
            # participant "Long Name" as L  /  participant L as "Long Name"
            node_id, label = (second, first) if second and match.group(2).startswith('"') else (first, second)
            node = graph.node(node_id, label)
            node.shape = "actor" if match.group(1).lower() == "actor" else "cylinder" \
                if match.group(1).lower() == "database" else "rect"
            node.attrs["plantuml_word"] = match.group(1).lower()
            continue
        match = re.match(r"^note\s+(left|right|over)(?:\s+of)?\s*([^:]*?)\s*(?::\s*(.*))?$", line, re.IGNORECASE)
        if match:
            over = [graph.node(_unquote(p)).id for p in match.group(2).split(",") if p.strip()] or list(graph.nodes)[:1]
            if match.group(3) is None:
                note_lines, note_target = [], (match.group(1).lower(), over)
            else:
                graph.add_note(Note(clip(match.group(3)), over, len(graph.messages) - 1, match.group(1).lower()))
            continue
        match = re.match(r"^(alt|opt|loop|par|break|critical|group)\b\s*(.*)$", line, re.IGNORECASE)
        if match:
            fragment = Fragment(match.group(1).lower(), clip(match.group(2)), len(graph.messages), len(graph.messages) - 1)
            graph.add_fragment(fragment)
            open_blocks.append(fragment)
            continue
        match = re.match(r"^else\b\s*(.*)$", line, re.IGNORECASE)
        if match:
            if open_blocks:
                open_blocks[-1].sections.append((len(graph.messages), clip(match.group(1))))
            continue
        if line.lower() == "end":
            if open_blocks:
                open_blocks.pop().end = len(graph.messages) - 1
            continue
        if re.match(r"^(activate|deactivate|destroy|create|return|==|\.\.\.|\|\|\||ref\b|hnote|rnote|box\b|end box)",
                    line, re.IGNORECASE):
            continue
        match = SEQUENCE_ARROW.match(line)
        if match and match.group(1) not in ("[", "?") and match.group(3) not in ("]", "?"):
            left, arrow, right = _unquote(match.group(1)), match.group(2), _unquote(match.group(3))
            reverse = arrow.startswith("<") or arrow.startswith("\\\\") and not arrow.endswith(">")
            source, target = (right, left) if reverse else (left, right)
            head = "cross" if "x" in arrow else "open" if (">>" in arrow or "\\" in arrow or "/" in arrow) else "arrow"
            graph.add_message(Message(graph.node(source).id, graph.node(target).id, _unquote(match.group(4) or ""),
                                      "dashed" if "--" in arrow else "solid", head))
            continue
        graph.warnings.append(f"PlantUML line not understood: {line[:80]}")


# ---------------------------------------------------------------------------
# Class
# ---------------------------------------------------------------------------

def _class(graph: Graph, raw: str, group: str | None):
    name = _unquote(raw)
    node = graph.node(name, None, "class")
    if group and node.parent is None:
        node.parent = group
    return node


def _parse_class(graph: Graph, lines: list[str]) -> None:
    current = None
    groups: list[str] = []
    for line in lines:
        if current is not None:
            if line.startswith("}"):
                current = None
            elif not re.match(r"^(--|==|\.\.|__)", line):
                current.members.append(clip(line))
            continue
        match = re.match(r"^(package|namespace|folder|frame|node|rectangle)\s+(\"[^\"]+\"|[\w.:]+)(?:\s+as\s+(\w+))?"
                         r"[^{]*\{\s*$", line, re.IGNORECASE)
        if match:
            label = _unquote(match.group(2))
            cid = match.group(3) or safe_id(label, set(graph.clusters) | set(graph.nodes))
            graph.clusters[cid] = Cluster(cid, clip(label), groups[-1] if groups else None)
            groups.append(cid)
            continue
        if line == "}" and groups:
            groups.pop()
            continue
        words = "|".join(w.replace(" ", r"\s+") for w in CLASS_WORDS)
        match = re.match(r"^(" + words + r")\s+(\"[^\"]+\"|[\w.:]+)(?:\s+as\s+(\"[^\"]+\"|[\w.:]+))?\s*(<[^>]*>)?"
                         r"\s*(<<[^>]*>>)?\s*(#\w+)?\s*(\{)?\s*(\})?$", line, re.IGNORECASE)
        if match:
            first = _unquote(match.group(2))
            alias = _unquote(match.group(3)) if match.group(3) else None
            node = _class(graph, alias or first, groups[-1] if groups else None)
            if alias:
                node.label = clip(first)
            word = re.sub(r"\s+", " ", match.group(1).lower())
            node.attrs["plantuml_word"] = word
            if word in ("interface", "enum", "annotation", "abstract", "abstract class"):
                node.stereotype = node.stereotype or ("abstract" if word.startswith("abstract") else word)
            if match.group(5):
                node.stereotype = match.group(5)[2:-2].strip()
            if match.group(4):
                node.attrs["generic"] = match.group(4)[1:-1]
            if match.group(7) and not match.group(8):
                current = node
            continue
        match = CLASS_RELATION.match(line)
        if match:
            source = _class(graph, match.group(1), groups[-1] if groups else None)
            target = _class(graph, match.group(7), groups[-1] if groups else None)
            graph.add_edge(Edge(source.id, target.id, _unquote(match.group(8) or ""),
                                "dashed" if match.group(4).startswith(".") else "solid",
                                CLASS_ENDS.get(match.group(5) or "", "none"),
                                CLASS_ENDS.get(match.group(3) or "", "none"), match.group(6) or "", match.group(2) or ""))
            continue
        match = re.match(r"^(\"[^\"]+\"|[\w.:]+)\s*:\s*(.+)$", line)
        if match:
            _class(graph, match.group(1), None).members.append(clip(match.group(2)))
            continue
        if re.match(r"^(note|end note|legend|endlegend|footer|header)\b", line, re.IGNORECASE):
            continue
        graph.warnings.append(f"PlantUML line not understood: {line[:80]}")


# ---------------------------------------------------------------------------
# Activity (new syntax)
# ---------------------------------------------------------------------------

class _Activity:
    """Builds the flow: `tails` are the nodes whose next arrow is still open, with the label it will carry."""

    def __init__(self, graph: Graph):
        self.graph = graph
        self.count = 0
        self.tails: list[tuple[str, str]] = []
        self.stack: list[dict] = []
        self.lane: str | None = None

    def new(self, label: str, shape: str) -> str:
        self.count += 1
        node = self.graph.node(f"a{self.count}", label, shape)
        node.parent = self.lane
        return node.id

    def link(self, node_id: str) -> None:
        for tail, label in self.tails:
            self.graph.add_edge(Edge(tail, node_id, label))
        self.tails = [(node_id, "")]

    def step(self, label: str, shape: str) -> str:
        node_id = self.new(label, shape)
        self.link(node_id)
        return node_id


def _parse_activity(graph: Graph, lines: list[str]) -> None:
    flow = _Activity(graph)
    action: list[str] | None = None
    in_note = False
    lanes: dict[str, str] = {}                     # swimlane name -> group id (not searched at every |Lane| line)
    for line in lines:
        if in_note:
            in_note = not re.match(r"^end\s*note$", line, re.IGNORECASE)
            continue
        if action is not None:
            action.append(line)
            if line.endswith((";", "|", "<", ">", "/", "]", "}")):
                flow.step(clip("\n".join(action)[:-1].strip()), "round")
                action = None
            continue
        lowered = line.lower()
        if lowered.startswith(":"):
            text = line[1:]
            if text.endswith((";", "|", "<", ">", "/", "]", "}")):
                flow.step(clip(text[:-1].strip()), "round")
            else:
                action = [text]
            continue
        if lowered == "start":
            flow.step("", "start")
            continue
        if lowered in ("stop", "end", "kill", "detach"):
            flow.step("", "end")
            flow.tails = []
            continue
        match = re.match(r"^\|(?:#\w+\|)?([^|]+)\|$", line)
        if match:
            name = match.group(1).strip()
            cid = lanes.get(name)
            if cid is None:
                cid = lanes[name] = safe_id(name, set(graph.clusters) | set(graph.nodes))
                graph.clusters[cid] = Cluster(cid, clip(name))
            flow.lane = cid
            continue
        match = re.match(r"^(if|elseif)\s*\((.*)\)\s*(?:is\s*\((.*?)\)\s*)?then\s*(?:\((.*)\))?\s*$", line, re.IGNORECASE)
        if match:
            if match.group(1).lower() == "if":
                decision = flow.step(clip(match.group(2)), "diamond")
                flow.stack.append({"kind": "if", "decision": decision, "ends": []})
            else:
                frame = flow.stack[-1] if flow.stack and flow.stack[-1]["kind"] == "if" else None
                if frame is None:
                    graph.warnings.append("PlantUML elseif outside an if")
                    continue
                frame["ends"] += flow.tails
                previous = frame["decision"]
                frame["decision"] = flow.new(clip(match.group(2)), "diamond")
                graph.add_edge(Edge(previous, frame["decision"], frame.pop("else_label", "")))
            flow.tails = [(flow.stack[-1]["decision"], clip(match.group(4) or match.group(3) or ""))]
            continue
        match = re.match(r"^else\s*(?:\((.*)\))?\s*$", line, re.IGNORECASE)
        if match:
            frame = flow.stack[-1] if flow.stack and flow.stack[-1]["kind"] == "if" else None
            if frame is not None:
                frame["ends"] += flow.tails
                frame["has_else"] = True
                flow.tails = [(frame["decision"], clip(match.group(1) or ""))]
            continue
        if lowered == "endif":
            frame = flow.stack.pop() if flow.stack and flow.stack[-1]["kind"] == "if" else None
            if frame is not None:
                if not frame.get("has_else"):
                    frame["ends"].append((frame["decision"], ""))
                flow.tails = frame["ends"] + flow.tails
            continue
        match = re.match(r"^while\s*\((.*?)\)\s*(?:is\s*\((.*)\))?\s*$", line, re.IGNORECASE)
        if match:
            decision = flow.step(clip(match.group(1)), "diamond")
            flow.stack.append({"kind": "while", "decision": decision})
            flow.tails = [(decision, clip(match.group(2) or ""))]
            continue
        match = re.match(r"^endwhile\s*(?:\((.*)\))?\s*$", line, re.IGNORECASE)
        if match:
            frame = flow.stack.pop() if flow.stack and flow.stack[-1]["kind"] == "while" else None
            if frame is not None:
                for tail, label in flow.tails:
                    graph.add_edge(Edge(tail, frame["decision"], label))
                flow.tails = [(frame["decision"], clip(match.group(1) or ""))]
            continue
        if lowered == "repeat":
            flow.stack.append({"kind": "repeat", "first": None, "count": flow.count + 1})
            continue
        match = re.match(r"^repeat\s+while\s*\((.*?)\)\s*(?:is\s*\((.*?)\))?\s*(?:not\s*\((.*)\))?\s*$", line,
                         re.IGNORECASE)
        if match:
            frame = flow.stack.pop() if flow.stack and flow.stack[-1]["kind"] == "repeat" else None
            decision = flow.step(clip(match.group(1)), "diamond")
            if frame is not None and f"a{frame['count']}" in graph.nodes:
                graph.add_edge(Edge(decision, f"a{frame['count']}", clip(match.group(2) or "")))
            flow.tails = [(decision, clip(match.group(3) or ""))]
            continue
        if lowered in ("fork", "split"):
            bar = flow.step("", "fork")
            flow.stack.append({"kind": "fork", "bar": bar, "ends": []})
            continue
        if lowered in ("fork again", "split again"):
            frame = flow.stack[-1] if flow.stack and flow.stack[-1]["kind"] == "fork" else None
            if frame is not None:
                frame["ends"] += flow.tails
                flow.tails = [(frame["bar"], "")]
            continue
        if re.match(r"^end\s*(fork|merge|split)", lowered):
            frame = flow.stack.pop() if flow.stack and flow.stack[-1]["kind"] == "fork" else None
            if frame is not None:
                flow.tails = frame["ends"] + flow.tails
                flow.step("", "fork")
            continue
        if re.match(r"^note\b", lowered):
            in_note = ":" not in line
            continue
        if re.match(r"^(partition|group|floating|detach|-+>|backward|break|end\s*group|})", lowered):
            continue
        graph.warnings.append(f"PlantUML line not understood: {line[:80]}")


# ---------------------------------------------------------------------------
# Description diagrams: A --> B, [Component], (Use case), actor, rectangle groups
# ---------------------------------------------------------------------------

ELEMENT = r"(\[[^\]]+\]|\([^)]+\)|:[^:]+:|\"[^\"]+\"|[\w.]+)"
DESC_RELATION = re.compile(r"^" + ELEMENT + r"\s*(<?[-.=]+(?:\[[^\]]*\])?(?:(?:up|down|left|right|u|d|l|r)[-.]+)?>?)\s*"
                           + ELEMENT + r"\s*(?::\s*(.*))?$")
DESC_WORDS = ("actor", "usecase", "component", "node", "database", "cloud", "rectangle", "agent", "artifact",
              "folder", "frame", "file", "card", "storage", "queue", "boundary", "control", "entity", "interface",
              "hexagon", "person", "process", "label", "collections", "stack", "circle")
DESC_SHAPES = {"actor": "actor", "person": "actor", "usecase": "ellipse", "database": "cylinder", "queue": "cylinder",
               "storage": "cylinder", "hexagon": "hexagon", "interface": "circle", "cloud": "round", "label": "text",
               "component": "subroutine", "circle": "circle"}


def _element(graph: Graph, raw: str, group: str | None, aliases: dict[str, str]):
    shape = "rect"
    if raw.startswith("[") and raw.endswith("]"):
        raw, shape = raw[1:-1], "subroutine"
    elif raw.startswith("(") and raw.endswith(")"):
        raw, shape = raw[1:-1], "ellipse"
    elif raw.startswith(":") and raw.endswith(":"):
        raw, shape = raw[1:-1], "actor"
    name = _unquote(raw)
    node_id = aliases.get(name, name)
    fresh = node_id not in graph.nodes
    node = graph.node(node_id, None, shape if fresh else None)
    if fresh and group:
        node.parent = group
    return node


def _parse_description(graph: Graph, lines: list[str]) -> None:
    groups: list[str] = []
    aliases: dict[str, str] = {}
    for line in lines:
        match = re.match(r"^(" + "|".join(DESC_WORDS) + r"|package|namespace)\s+(\"[^\"]+\"|\[[^\]]+\]|\([^)]+\)|"
                         r"[\w.]+)(?:\s+as\s+([\w.]+))?\s*(<<[^>]*>>)?\s*(#\w+)?\s*(\{)?\s*$", line, re.IGNORECASE)
        if match:
            word = match.group(1).lower()
            label = _unquote(match.group(2).strip("[]()"))
            node_id = match.group(3) or label
            if match.group(6):
                cid = safe_id(node_id, set(graph.clusters) | set(graph.nodes))
                graph.clusters[cid] = Cluster(cid, clip(label), groups[-1] if groups else None)
                groups.append(cid)
                continue
            node = graph.node(node_id, label.strip() if label != node_id else None, DESC_SHAPES.get(word, "rect"))
            if groups and node.parent is None:
                node.parent = groups[-1]
            node.attrs["plantuml_word"] = word
            stereotype = (match.group(4) or "")[2:-2].strip()
            if stereotype in SHAPES:
                node.shape = stereotype               # written by CarlEgid for a shape PlantUML has no word for
                node.attrs.pop("plantuml_word")
            elif stereotype:
                node.stereotype = stereotype
            if match.group(3):
                aliases[label] = node_id
            continue
        if line == "}":
            if groups:
                groups.pop()
            continue
        match = DESC_RELATION.match(line)
        if match:
            arrow = match.group(2)
            source = _element(graph, match.group(1), groups[-1] if groups else None, aliases)
            target = _element(graph, match.group(3), groups[-1] if groups else None, aliases)
            head = "arrow" if arrow.endswith(">") else "none"
            tail = "arrow" if arrow.startswith("<") else "none"
            style = "dashed" if "." in arrow else "thick" if "=" in arrow else "solid"
            graph.add_edge(Edge(source.id, target.id, _unquote(match.group(4) or ""), style, head, tail))
            continue
        if re.match(r"^(note|end note|legend|endlegend)\b", line, re.IGNORECASE):
            continue
        graph.warnings.append(f"PlantUML line not understood: {line[:80]}")
