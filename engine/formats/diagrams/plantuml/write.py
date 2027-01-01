"""PlantUML writing: a Graph as a sequence, class or description diagram."""

from __future__ import annotations

import re

from engine.formats.diagrams.model import Fragment, Graph, Note, safe_id

from engine.formats.diagrams.plantuml.syntax import HEAD_OUT


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def _name(text: str) -> str:
    return text if re.fullmatch(r"[A-Za-z_][\w.]*", text) else '"' + text.replace('"', "'") + '"'


def _one_line(text: str) -> str:
    return str(text).replace("\n", "\\n")


def write(graph: Graph) -> str:
    """PlantUML source: a sequence or class diagram for those kinds, an activity diagram for a flowchart that has
    start / end nodes or decisions read from PlantUML activity, otherwise a description diagram (A --> B)."""
    graph.check_nesting()                    # the package writers recurse (review 2026-10-29)
    lines = ["@startuml"]
    if graph.title:
        lines.append(f"title {_one_line(graph.title)}")
    lines += [line for line in graph.attrs.get("plantuml_extra", []) if graph.source_format == "plantuml"
              and not line.lower().startswith("left to right")]
    if graph.direction == "LR" and graph.kind != "sequence":
        lines.append("left to right direction")
    if graph.kind == "sequence":
        _write_sequence(graph, lines)
    elif graph.kind in ("class", "er"):
        _write_class(graph, lines)
    else:
        _write_description(graph, lines)
    lines.append("@enduml")
    return "\n".join(lines) + "\n"


def _write_sequence(graph: Graph, lines: list[str]) -> None:
    for node in graph.nodes.values():
        word = node.attrs.get("plantuml_word") or ("actor" if node.shape == "actor" else
                                                    "database" if node.shape == "cylinder" else "participant")
        alias = f'"{_one_line(node.label)}" as {_name(node.id)}' if node.label and node.label != node.id else _name(node.id)
        lines.append(f"{word} {alias}")
    count = len(graph.messages)
    # notes, block starts, else sections and block ends by message index (one pass each, not one per message)
    notes_at: dict[int, list[Note]] = {}
    for note in graph.notes:
        notes_at.setdefault(note.after, []).append(note)
    starts_at: dict[int, list[Fragment]] = {}
    ends_at: dict[int, list[Fragment]] = {}
    sections_at: dict[int, list[str]] = {}
    for fragment in graph.fragments:
        starts_at.setdefault(fragment.start, []).append(fragment)
        if fragment.end >= fragment.start:
            ends_at.setdefault(fragment.end, []).append(fragment)
        for start, label in fragment.sections:
            if fragment.start < start:
                sections_at.setdefault(start, []).append(label)

    def notes_after(index: int) -> None:
        for note in notes_at.get(index, ()):
            over = ", ".join(_name(p) for p in note.over)
            where = "over" if note.side == "over" else f"{note.side} of"
            lines.append(f"note {where} {over}: {_one_line(note.text)}")

    notes_after(-1)
    for index in range(count + 1):
        for fragment in sorted(starts_at.get(index, ()), key=lambda f: -(f.end - f.start)):
            lines.append(f"{fragment.kind if fragment.kind != 'rect' else 'group'} {fragment.label}".rstrip())
            if fragment.end < fragment.start:
                lines.append("end")
        if index == count:
            break
        for label in sections_at.get(index, ()):
            lines.append(f"else {label}".rstrip())
        message = graph.messages[index]
        line = "--" if message.style in ("dashed", "dotted") else "-"
        head = {"cross": "x", "open": ">>", "none": ""}.get(message.head, ">")
        label = f" : {_one_line(message.label)}" if message.label else ""
        lines.append(f"{_name(message.source)} {line}{head} {_name(message.target)}{label}")
        notes_after(index)
        for _fragment in ends_at.get(index, ()):
            lines.append("end")


def _write_class(graph: Graph, lines: list[str]) -> None:
    def emit(cluster: str | None, indent: str) -> None:
        for cid, item in graph.clusters.items():
            if item.parent == cluster:
                lines.append(f'{indent}package "{_one_line(item.label or cid)}" {{')
                emit(cid, indent + "  ")
                lines.append(indent + "}")
        for node in graph.nodes.values():
            if node.parent != cluster:
                continue
            word = node.attrs.get("plantuml_word") or ("entity" if node.shape == "entity" else
                                                        "interface" if node.stereotype == "interface" else
                                                        "enum" if node.stereotype in ("enum", "enumeration") else
                                                        "abstract class" if node.stereotype == "abstract" else "class")
            name = f'"{_one_line(node.label)}" as {_name(node.id)}' if node.label and node.label != node.id else _name(node.id)
            generic = f"<{node.attrs['generic']}>" if node.attrs.get("generic") else ""
            stereotype = f" <<{node.stereotype}>>" if node.stereotype and node.stereotype not in (
                "interface", "enum", "abstract") else ""
            if node.members:
                lines.append(f"{indent}{word} {name}{generic}{stereotype} {{")
                lines.extend(f"{indent}  {member}" for member in node.members)
                lines.append(indent + "}")
            else:
                lines.append(f"{indent}{word} {name}{generic}{stereotype}")
    emit(None, "")
    for edge in graph.edges:
        tail = HEAD_OUT.get(edge.tail, ("", ""))[0]
        head = HEAD_OUT.get(edge.head, ("", ""))[1]
        line = ".." if edge.style in ("dashed", "dotted") else "--"
        tail_label = f' "{edge.tail_label}"' if edge.tail_label else ""
        head_label = f' "{edge.head_label}"' if edge.head_label else ""
        label = f" : {_one_line(edge.label)}" if edge.label else ""
        lines.append(f"{_name(edge.source)}{tail_label} {tail}{line}{head}{head_label} {_name(edge.target)}{label}")


def _write_description(graph: Graph, lines: list[str]) -> None:
    activity = graph.attrs.get("plantuml_kind") == "activity"
    words = {"actor": "actor", "ellipse": "usecase", "cylinder": "database", "subroutine": "component",
             "hexagon": "hexagon", "circle": "interface", "text": "label", "start": "circle", "end": "circle",
             "fork": "rectangle"}
    ids: dict[str, str] = {}
    taken: set[str] = set()
    for node_id in graph.nodes:
        ids[node_id] = node_id if re.fullmatch(r"[A-Za-z_]\w*", node_id) and node_id not in taken else safe_id(node_id, taken)
        taken.add(ids[node_id])

    def emit(cluster: str | None, indent: str) -> None:
        for cid, item in graph.clusters.items():
            if item.parent == cluster:
                lines.append(f'{indent}rectangle "{_one_line(item.label or cid)}" {{')
                emit(cid, indent + "  ")
                lines.append(indent + "}")
        for node in graph.nodes.values():
            if node.parent == cluster:
                word = node.attrs.get("plantuml_word") or words.get(node.shape, "rectangle")
                label = node.text if node.shape not in ("start", "end", "fork") else " "
                shape = f" <<{node.shape}>>" if word in ("rectangle", "circle") and node.shape not in ("rect", "circle") \
                    else f" <<{node.stereotype}>>" if node.stereotype else ""
                lines.append(f'{indent}{word} "{_one_line(label)}" as {ids[node.id]}{shape}')
    if activity:
        lines.append("' converted from an activity diagram: drawn as boxes and arrows")
    emit(None, "")
    for edge in graph.edges:
        line = ".." if edge.style in ("dashed", "dotted") else "==" if edge.style == "thick" else "--"
        arrow = ("<" if edge.tail != "none" else "") + line + (">" if edge.head != "none" else "")
        label = f" : {_one_line(edge.label)}" if edge.label else ""
        lines.append(f"{ids[edge.source]} {arrow} {ids[edge.target]}{label}")
