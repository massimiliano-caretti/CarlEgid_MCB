"""Reading sequence diagrams: participants, messages and blocks."""

from __future__ import annotations

import re

from engine.formats.diagrams.model import (Fragment, Graph, Message, Note, clip)

from engine.formats.diagrams.mermaid.common import unquote


# ---------------------------------------------------------------------------
# Sequence diagrams
# ---------------------------------------------------------------------------

SEQ_ARROWS = (("<<-->>", "dashed", "arrow"), ("<<->>", "solid", "arrow"), ("-->>", "dashed", "arrow"),
              ("->>", "solid", "arrow"), ("--x", "dashed", "cross"), ("-x", "solid", "cross"),
              ("--)", "dashed", "open"), ("-)", "solid", "open"), ("-->", "dashed", "none"), ("->", "solid", "none"))
SEQ_MESSAGE = re.compile(r"^(.+?)\s*(" + "|".join(re.escape(a) for a, _, _ in SEQ_ARROWS) + r")\s*([+-])?\s*(.+?)\s*:(.*)$")
BLOCKS = ("loop", "alt", "opt", "par", "critical", "break", "rect", "box")


def _participant(graph: Graph, name: str):
    name = name.strip()
    return graph.node(name)


def _parse_sequence(graph: Graph, body: list[str]) -> None:
    open_blocks: list[Fragment | None] = []
    for raw in body:
        line = raw.strip()
        if not line:
            continue
        lowered = line.lower()
        match = re.match(r"^(?:create\s+)?(participant|actor)\s+(.+?)(?:\s+as\s+(.+))?$", line, re.IGNORECASE)
        if match:
            node = _participant(graph, unquote(match.group(2)))
            if match.group(3):
                node.label = clip(unquote(match.group(3)))
            if match.group(1).lower() == "actor":
                node.shape = "actor"
            continue
        if lowered.startswith("title"):
            graph.title = line[5:].lstrip(" :")
            continue
        if lowered == "autonumber" or lowered.startswith("autonumber "):
            graph.attrs["autonumber"] = True
            continue
        if re.match(r"^(activate|deactivate|destroy)\s", lowered):
            continue
        match = re.match(r"^note\s+(right of|left of|over)\s+([^:]+):(.*)$", line, re.IGNORECASE)
        if match:
            over = [_participant(graph, p).id for p in match.group(2).split(",") if p.strip()]
            side = match.group(1).lower().split()[0]
            graph.add_note(Note(clip(unquote(match.group(3))), over, len(graph.messages) - 1, side))
            continue
        word = lowered.split()[0]
        if word in BLOCKS:
            label = line[len(word):].strip()
            if word in ("rect", "box"):
                open_blocks.append(None)                  # a background / a participant box: no fragment
            else:
                fragment = Fragment(word, clip(label), len(graph.messages), len(graph.messages) - 1)
                graph.add_fragment(fragment)
                open_blocks.append(fragment)
            continue
        if word in ("else", "and", "option"):
            fragment = next((f for f in reversed(open_blocks) if f is not None), None)
            if fragment is not None:
                fragment.sections.append((len(graph.messages), clip(line[len(word):].strip())))
            continue
        if lowered == "end":
            if open_blocks:
                fragment = open_blocks.pop()
                if fragment is not None:
                    fragment.end = len(graph.messages) - 1
            continue
        match = SEQ_MESSAGE.match(line)
        if match:
            source = _participant(graph, match.group(1).lstrip("+-"))
            target = _participant(graph, match.group(4))
            _, style, head = next(a for a in SEQ_ARROWS if a[0] == match.group(2))
            graph.add_message(Message(source.id, target.id, unquote(match.group(5)), style, head))
            continue
        graph.warnings.append(f"Mermaid line not understood: {line[:80]}")
