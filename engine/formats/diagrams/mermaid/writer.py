"""write(): every diagram kind back as Mermaid text."""

from __future__ import annotations

import re

from engine.formats.diagrams.model import (Edge, Fragment, Graph, Note, safe_id)

from engine.formats.diagrams.mermaid.classes import HEAD_TOKENS
from engine.formats.diagrams.mermaid.er import ER_LEFT, ER_RIGHT
from engine.formats.diagrams.mermaid.flowchart import SHAPE_DELIMITERS
from engine.formats.diagrams.mermaid.sequence import SEQ_ARROWS


WRITE_SHAPES = {"rect": ("[", "]"), "round": ("(", ")"), "stadium": ("([", "])"), "subroutine": ("[[", "]]"),
                "cylinder": ("[(", ")]"), "circle": ("((", "))"), "doublecircle": ("(((", ")))"),
                "ellipse": ("([", "])"), "diamond": ("{", "}"), "hexagon": ("{{", "}}"),
                "parallelogram": ("[/", "/]"), "trapezoid": ("[/", "\\]"), "flag": (">", "]"), "note": ("[", "]"),
                "text": ("[", "]"), "start": ("((", "))"), "end": ("(((", ")))"), "fork": ("[", "]"),
                "actor": ("([", "])"), "class": ("[", "]"), "entity": ("[", "]")}


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def _quote(text: str) -> str:
    text = str(text).replace('"', "#quot;").replace("\n", "<br>")
    return f'"{text}"'


def _ids(graph: Graph) -> dict[str, str]:
    taken: set[str] = set()
    mapping = {}
    pattern = r"[A-Za-z_][\w-]*" if graph.kind == "er" else r"[A-Za-z_]\w*"
    for name in list(graph.clusters) + list(graph.nodes):
        mapping[name] = name if re.fullmatch(pattern, name) and name not in taken and name.lower() != "end" \
            else safe_id(name if name.lower() != "end" else name + "_", taken)
        taken.add(mapping[name])
    return mapping


def write(graph: Graph) -> str:
    """Mermaid source of the graph (its kind decides the diagram type; a plain graph becomes a flowchart)."""
    graph.check_nesting()                    # the group writer recurses (review 2026-10-29)
    writer = {"sequence": _write_sequence, "class": _write_class, "er": _write_er, "state": _write_state}.get(
        graph.kind, _write_flowchart)
    text = writer(graph)
    if graph.title and graph.kind != "sequence":
        text = f"---\ntitle: {_one_line(graph.title)}\n---\n" + text
    return text


def _one_line(text: str) -> str:
    """A title on one line: a line break would end the front matter or the title statement."""
    return " ".join(str(text).split())


def _link_token(edge: Edge) -> str:
    tail = {"arrow": "<", "circle": "o", "cross": "x", "triangle": "<", "open": "<"}.get(edge.tail, "")
    head = {"arrow": ">", "circle": "o", "cross": "x", "triangle": ">", "open": ">", "diamond": ">",
            "odiamond": ">"}.get(edge.head, "")
    if edge.style == "invisible":
        return "~~~"
    if edge.style == "thick":
        body = "==" + (head or "=")
    elif edge.style in ("dashed", "dotted"):
        body = "-.-" + head if head and head != ">" else ("-.->" if head else "-.-")
    else:
        body = "--" + (head or "-")
    return tail + body


def _write_flowchart(graph: Graph) -> str:
    ids = _ids(graph)
    lines = [f"flowchart {graph.direction}"]

    def node_line(node) -> str:
        variant = node.attrs.get("mermaid_shape")
        if variant and len(variant) >= 2:
            opener = next((o for o, _, _ in SHAPE_DELIMITERS if variant.startswith(o)), "[")
            closer = variant[len(opener):]
        else:
            opener, closer = WRITE_SHAPES.get(node.shape, ("[", "]"))
        return f"{ids[node.id]}{opener}{_quote(node.text)}{closer}"

    def emit(cluster: str | None, indent: str) -> None:
        for cid, item in graph.clusters.items():
            if item.parent == cluster:
                lines.append(f"{indent}subgraph {ids[cid]}[{_quote(item.label or cid)}]")
                emit(cid, indent + "    ")
                lines.append(f"{indent}end")
        for node in graph.nodes.values():
            if node.parent == cluster:
                lines.append(indent + node_line(node))
    emit(None, "    ")
    for edge in graph.edges:
        label = "|" + edge.label.replace("|", "#124;").replace("\n", "<br>").replace('"', "#quot;") + "|" if edge.label else ""
        lines.append(f"    {ids[edge.source]} {_link_token(edge)}{label} {ids[edge.target]}")
    lines += ["    " + line for line in graph.attrs.get("mermaid_extra", []) if graph.source_format == "mermaid"]
    return "\n".join(lines) + "\n"


def _write_sequence(graph: Graph) -> str:
    ids = _ids(graph)
    lines = ["sequenceDiagram"]
    if graph.title:
        lines.append(f"    title {_one_line(graph.title)}")
    if graph.attrs.get("autonumber"):
        lines.append("    autonumber")
    for node in graph.nodes.values():
        word = "actor" if node.shape == "actor" else "participant"
        alias = f" as {node.label.replace(chr(10), ' ')}" if node.label and node.label != node.id else ""
        lines.append(f"    {word} {ids[node.id]}{alias}")
    arrows = {(style, head): token for token, style, head in SEQ_ARROWS if not token.startswith("<<")}
    count = len(graph.messages)
    # notes, block starts, else / and sections and block ends by message index (one pass each, not one per message)
    notes_at: dict[int, list[Note]] = {}
    for note in graph.notes:
        notes_at.setdefault(note.after, []).append(note)
    starts_at: dict[int, list[Fragment]] = {}
    ends_at: dict[int, list[Fragment]] = {}
    sections_at: dict[int, list[tuple[Fragment, str]]] = {}
    for fragment in graph.fragments:
        starts_at.setdefault(fragment.start, []).append(fragment)
        if fragment.end >= fragment.start:
            ends_at.setdefault(fragment.end, []).append(fragment)
        for start, label in fragment.sections:
            if fragment.start < start:
                sections_at.setdefault(start, []).append((fragment, label))

    def notes_after(index: int) -> None:
        for note in notes_at.get(index, ()):
            where = "over" if note.side == "over" else f"{note.side} of"
            over = ",".join(ids[p] for p in note.over if p in ids) or ids[next(iter(graph.nodes))]
            lines.append(f"    Note {where} {over}: {note.text.replace(chr(10), '<br>')}")

    notes_after(-1)
    for index in range(count + 1):
        for fragment in sorted(starts_at.get(index, ()), key=lambda f: -(f.end - f.start)):
            lines.append(f"    {fragment.kind} {fragment.label}".rstrip())
            if fragment.end < fragment.start:
                lines.append("    end")
        if index == count:
            break
        for fragment, label in sections_at.get(index, ()):
            lines.append(f"    {'and' if fragment.kind == 'par' else 'else'} {label}".rstrip())
        message = graph.messages[index]
        style = "dashed" if message.style in ("dashed", "dotted") else "solid"
        token = arrows.get((style, message.head if message.head in ("arrow", "cross", "open", "none") else "arrow"))
        lines.append(f"    {ids[message.source]}{token}{ids[message.target]}: "
                     f"{message.label.replace(chr(10), '<br>')}".rstrip())
        notes_after(index)
        for _fragment in sorted(ends_at.get(index, ()), key=lambda f: f.end - f.start):
            lines.append("    end")
    return "\n".join(lines) + "\n"


def _write_class(graph: Graph) -> str:
    ids = _ids(graph)
    lines = ["classDiagram"]
    if graph.direction != "TB":
        lines.append(f"    direction {graph.direction}")
    for node in graph.nodes.values():
        label = f'["{node.label}"]' if node.label and node.label != node.id and "generic" not in node.attrs else ""
        name = ids[node.id] + (f"~{node.attrs['generic']}~" if node.attrs.get("generic") else "")
        if node.members or node.stereotype:
            lines.append(f"    class {name}{label} {{")
            if node.stereotype:
                lines.append(f"        <<{node.stereotype}>>")
            lines += [f"        {member}" for member in node.members]
            lines.append("    }")
        else:
            lines.append(f"    class {name}{label}")
    for edge in graph.edges:
        tail = HEAD_TOKENS.get(edge.tail, ("", ""))[0]
        head = HEAD_TOKENS.get(edge.head, ("", ""))[1]
        line = ".." if edge.style in ("dashed", "dotted") else "--"
        tail_label = f' "{edge.tail_label}"' if edge.tail_label else ""
        head_label = f'"{edge.head_label}" ' if edge.head_label else ""
        label = f" : {edge.label}" if edge.label else ""
        lines.append(f"    {ids[edge.source]}{tail_label} {tail}{line}{head} {head_label}{ids[edge.target]}{label}")
    lines += ["    " + line for line in graph.attrs.get("mermaid_extra", []) if graph.source_format == "mermaid"]
    return "\n".join(lines) + "\n"


CARD_LEFT = {v: k for k, v in ER_LEFT.items()}
CARD_RIGHT = {v: k for k, v in ER_RIGHT.items()}


def _write_er(graph: Graph) -> str:
    ids = _ids(graph)
    lines = ["erDiagram"]
    for node in graph.nodes.values():
        label = f'["{node.label}"]' if node.label and node.label != node.id else ""
        if node.members:
            lines.append(f"    {ids[node.id]}{label} {{")
            lines += [f"        {member}" for member in node.members]
            lines.append("    }")
        elif label or not any(node.id in (e.source, e.target) for e in graph.edges):
            lines.append(f"    {ids[node.id]}{label}")
    for edge in graph.edges:
        left, right = edge.attrs.get("er") or (CARD_LEFT.get(edge.tail_label, "||"), CARD_RIGHT.get(edge.head_label, "o{"))
        line = ".." if edge.style in ("dashed", "dotted") else "--"
        label = edge.label.replace('"', "'") or "relates"
        lines.append(f'    {ids[edge.source]} {left}{line}{right} {ids[edge.target]} : "{label}"')
    return "\n".join(lines) + "\n"


def _write_state(graph: Graph) -> str:
    ids = _ids(graph)
    lines = ["stateDiagram-v2"]
    if graph.direction != "TB":
        lines.append(f"    direction {graph.direction}")

    def ref(node_id: str) -> str:
        node = graph.nodes[node_id]
        return "[*]" if node.shape in ("start", "end") else ids[node_id]

    def emit(cluster: str | None, indent: str) -> None:
        for node in graph.nodes.values():
            if node.parent != cluster or node.shape in ("start", "end"):
                continue
            if node.stereotype in ("choice", "fork", "join"):
                lines.append(f"{indent}state {ids[node.id]} <<{node.stereotype}>>")
            elif node.label and node.label != node.id:
                lines.append(f'{indent}state "{node.label}" as {ids[node.id]}')
            for member in node.members:
                lines.append(f"{indent}{ids[node.id]} : {member}")
        for cid, item in graph.clusters.items():
            if item.parent == cluster:
                head = f'state "{item.label}" as {ids[cid]} {{' if item.label and item.label != cid else f"state {ids[cid]} {{"
                lines.append(indent + head)
                emit(cid, indent + "    ")
                lines.append(indent + "}")
        for edge in graph.edges:
            source, target = graph.nodes.get(edge.source), graph.nodes.get(edge.target)
            if source is None or target is None:
                continue
            if edge_scope(edge, source, target) != cluster:
                continue
            left = ids[edge.attrs["ltail"]] if edge.attrs.get("ltail") else ref(edge.source)
            right = ids[edge.attrs["lhead"]] if edge.attrs.get("lhead") else ref(edge.target)
            label = f" : {edge.label}" if edge.label else ""
            lines.append(f"{indent}{left} --> {right}{label}")
    def edge_scope(edge: Edge, source, target) -> str | None:
        """Where a transition is written: [*] belongs to its composite state, other ends to their common scope."""
        if source.shape == "start" and not edge.attrs.get("ltail"):
            return source.parent
        if target.shape == "end" and not edge.attrs.get("lhead"):
            return target.parent
        left = graph.clusters[edge.attrs["ltail"]].parent if edge.attrs.get("ltail") else source.parent
        right = graph.clusters[edge.attrs["lhead"]].parent if edge.attrs.get("lhead") else target.parent
        return left if left == right else None

    emit(None, "    ")
    return "\n".join(lines) + "\n"
