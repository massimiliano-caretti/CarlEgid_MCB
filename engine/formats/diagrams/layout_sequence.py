"""
Sequence diagram layout of CarlEgid's own diagram drawing (layout.py): participants with lifelines, messages top
to bottom (self messages as loops), notes, and loop / alt / opt... frames with their else sections.
"""

from __future__ import annotations

from engine.formats.diagrams.layout_common import Box, Frame, Layout, Route, _finish, text_size, text_width
from engine.formats.diagrams.model import DiagramError, Graph

# ---------------------------------------------------------------------------
# Sequence diagrams
# ---------------------------------------------------------------------------

def sequence(graph: Graph) -> Layout:
    layout = Layout(0, 0, "sequence", orthogonal=False)
    participants = list(graph.nodes)
    if not participants:
        raise DiagramError("the sequence diagram has no participants")
    column = {p: i for i, p in enumerate(participants)}
    sizes = []
    for p in participants:
        node = graph.nodes[p]
        tw, th = text_size(node.text)
        sizes.append((max(tw + 24, 80), (th + 52) if node.shape == "actor" else max(th + 16, 36)))
    centres = [sizes[0][0] / 2]
    for i in range(1, len(participants)):
        centres.append(centres[-1] + (sizes[i - 1][0] + sizes[i][0]) / 2 + 30)
    # room for the message labels (and self loops) between the columns
    for message in graph.messages:
        lw = text_size(message.label)[0]
        a, b = sorted((column[message.source], column[message.target]))
        need = lw + 30 if a != b else lw + 60
        if a == b:
            b = a + 1
            if b >= len(centres):
                centres.append(centres[-1] + max(need, 60))
                continue
        if centres[b] - centres[a] < need:
            delta = need - (centres[b] - centres[a])
            for i in range(b, len(centres)):
                centres[i] += delta
    header = max(h for _, h in sizes)
    for i, p in enumerate(participants):
        w, h = sizes[i]
        layout.nodes[p] = Box(centres[i] - w / 2, header - h, w, h)
    y = header + 24
    count = len(graph.messages)
    open_frames: dict[int, list] = {}           # fragment number -> [top, depth, sections]
    depth = 0

    def involved(start: int, end: int) -> list[int]:
        columns = {column[m.source] for m in graph.messages[start:end + 1]} | \
            {column[m.target] for m in graph.messages[start:end + 1]}
        return sorted(columns) or list(range(len(participants)))

    # notes, frame starts, else / and sections and frame ends by message index: one pass each (scanning every
    # note and fragment at every message was quadratic in a long diagram)
    notes_at: dict[int, list] = {}
    for note in graph.notes:
        notes_at.setdefault(note.after, []).append(note)
    starts_at: dict[int, list] = {}
    ends_at: dict[int, list] = {}
    sections_at: dict[int, list] = {}
    for number, fragment in enumerate(graph.fragments):
        starts_at.setdefault(fragment.start, []).append((number, fragment))
        if fragment.end >= fragment.start:
            ends_at.setdefault(fragment.end, []).append((number, fragment))
        for start, label in fragment.sections:
            if fragment.start < start:
                sections_at.setdefault(start, []).append((number, label))

    def place_notes(after: int) -> None:
        nonlocal y
        for note in notes_at.get(after, ()):
            tw, th = text_size(note.text)
            w, h = tw + 20, th + 12
            columns = sorted(column[p] for p in note.over if p in column) or [0]
            if note.side == "left":
                x = centres[columns[0]] - w - 10
            elif note.side == "right":
                x = centres[columns[-1]] + 10
            else:
                left, right = centres[columns[0]], centres[columns[-1]]
                w = max(w, right - left + 40)
                x = (left + right) / 2 - w / 2
            layout.notes.append((Box(x, y, w, h), note.text))
            y += h + 12

    place_notes(-1)
    for index in range(count + 1):
        for number, fragment in sorted(starts_at.get(index, ()), key=lambda item: -(item[1].end - item[1].start)):
            open_frames[number] = [y, depth, []]
            depth += 1
            y += 30
            if fragment.end < fragment.start:
                _close_frame(layout, graph, number, open_frames, y, involved(0, -1), centres, sizes)
                depth -= 1
                y += 12
        if index == count:
            break
        for number, label in sections_at.get(index, ()):
            if number in open_frames:
                open_frames[number][2].append((y, label))
                y += 26
        message = graph.messages[index]
        tw, th = text_size(message.label)
        y += th + 4
        a, b = centres[column[message.source]], centres[column[message.target]]
        if message.source == message.target:
            points = [(a, y), (a + 34, y), (a + 34, y + 22), (a, y + 22)]
            label_box = Box(a + 40, y - th / 2 - 2 + 11, tw + 8, th + 4) if message.label else None
            y += 22
        else:
            points = [(a, y), (b, y)]
            label_box = Box((a + b) / 2 - tw / 2 - 4, y - th - 4, tw + 8, th + 2) if message.label else None
        layout.routes.append(Route(points, message.label, label_box, message.style, message.head, "none",
                                   index=index))
        y += 16
        place_notes(index)
        for number, fragment in sorted(ends_at.get(index, ()), key=lambda item: item[1].end - item[1].start):
            if number in open_frames:
                y += 6
                _close_frame(layout, graph, number, open_frames, y, involved(fragment.start, fragment.end), centres,
                             sizes)
                depth -= 1
                y += 10
    for number in list(open_frames):
        _close_frame(layout, graph, number, open_frames, y, involved(0, count - 1), centres, sizes)
    bottom = y + 16
    for i, p in enumerate(participants):
        layout.lifelines[p] = (centres[i], layout.nodes[p].y + layout.nodes[p].h, bottom)
    _finish(graph, layout)
    return layout


def _close_frame(layout: Layout, graph: Graph, number: int, open_frames: dict, y: float, columns: list[int],
                 centres: list[float], sizes: list[tuple[float, float]]) -> None:
    top, depth, sections = open_frames.pop(number)
    fragment = graph.fragments[number]
    pad = 14 + 6 * max(0, 3 - depth)
    left = centres[columns[0]] - min(sizes[columns[0]][0] / 2, 60) - pad
    right = centres[columns[-1]] + min(sizes[columns[-1]][0] / 2, 60) + pad
    label_w = text_width(f"{fragment.kind} [{fragment.label}]") + 30
    right = max(right, left + label_w)
    layout.frames.append(Frame(Box(left, top, right - left, y - top), fragment.kind, fragment.label, sections))
