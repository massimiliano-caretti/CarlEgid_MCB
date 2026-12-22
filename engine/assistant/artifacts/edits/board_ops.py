"""
Edit operations of a whiteboard (board.json, kinds/whiteboard.py) in the line form of its simple source
(kinds/board_text.py), so a small model edits a board without coordinates.

  things(board)       the board's things numbered: a note / box / circle / text (a box's label is its own text, or on
                      a board made before shapes had labels, the text inside it), and each arrow / line with the two
                      things its ends touch
  view(board, limit)  "#1 title: Trasloco", "#2 note yellow: Scatoloni", "#5 arrow: #2 -> #3"...
  apply(text, ops)    {"board.json": the new board} or Problem
    add      text = board lines ("note: Pulizie", "box: Budget", "arrow: Trasporto -> Pulizie", "note pink: ..."):
             new things in a row under the drawing, arrows from edge to edge (by text or #n, new or old things)
    delete   at = a thing (#n or its text): its arrows go with it
    replace  at = a thing, text = its new text (rename too); a line "note pink: ..." changes its kind of colour too
    color    at = a thing, text = yellow | pink | blue | green | orange | purple (or #rrggbb)
    move     at = a thing, to = another: placed right of it
"""

from __future__ import annotations

import json
import math
import re

from engine.assistant.artifacts.edits.common import Problem, label, text_of
from engine.assistant.artifacts.kinds import board_text, whiteboard

COLOUR_WORDS = {"giallo": "yellow", "gialla": "yellow", "rosa": "pink", "blu": "blue", "azzurro": "blue",
                "azzurra": "blue", "verde": "green", "arancione": "orange", "arancio": "orange", "viola": "purple",
                "lilla": "purple", "rosso": "pink", "rossa": "pink", "red": "pink"}
SHAPES = ("note", "rect", "ellipse", "text")
WORD = {"note": "note", "rect": "box", "ellipse": "circle", "text": "text"}
REACH = 40                                            # how far an arrow's end may be from a thing it touches


def _inside(inner: dict, outer: dict) -> bool:
    cx, cy = inner["x"] + inner["w"] / 2, inner["y"] + inner["h"] / 2
    return outer["x"] <= cx <= outer["x"] + outer["w"] and outer["y"] <= cy <= outer["y"] + outer["h"]


def _distance(point, item: dict) -> float:
    dx = max(item["x"] - point[0], 0, point[0] - (item["x"] + item["w"]))
    dy = max(item["y"] - point[1], 0, point[1] - (item["y"] + item["h"]))
    return math.hypot(dx, dy)


def things(board: dict) -> tuple[list[dict], list[dict]]:
    """(the things: {item, label, kind word}, the links: {item, start, end} as indexes of the things or None)."""
    items = board.get("items", [])
    shapes = [item for item in items if item["type"] in ("rect", "ellipse")]
    labels = {id(text): shape for text in items if text["type"] == "text" for shape in shapes if _inside(text, shape)}
    found = []
    for item in items:
        if item["type"] in ("rect", "ellipse", "note") or (item["type"] == "text" and id(item) not in labels):
            text = item.get("text", "")
            if item["type"] in ("rect", "ellipse") and not text:
                text = next((label_item.get("text", "") for label_item in items if labels.get(id(label_item)) is item), "")
            kind = "title" if item["type"] == "text" and item.get("size", 0) >= 30 else WORD[item["type"]]
            found.append({"item": item, "label": " ".join(str(text).split()), "kind": kind})

    def near(point):
        best = min(((_distance(point, thing["item"]), at) for at, thing in enumerate(found)), default=(math.inf, None))
        return best[1] if best[0] <= REACH else None

    links = [{"item": item, "start": near(item["points"][0]), "end": near(item["points"][-1])}
             for item in items if item["type"] in ("arrow", "line")]
    return found, links


def _colour_name(value: str) -> str:
    return next((name for name, hexa in board_text.NOTE_COLOURS.items() if hexa.lower() == str(value).lower()), "")


def view(board: dict, limit: int = 6000) -> str:
    found, links = things(board)
    lines = [f"{len(found)} things, {len(links)} arrows / lines:"]
    for at, thing in enumerate(found, 1):
        colour = _colour_name(thing["item"].get("color", "")) if thing["kind"] == "note" else ""
        lines.append(f"#{at} {thing['kind']}{' ' + colour if colour else ''}: {thing['label'] or '(no text)'}")
    for link in links:
        ends = [f"#{end + 1}" if end is not None else "(loose end)" for end in (link["start"], link["end"])]
        lines.append(f"{link['item']['type']}: {ends[0]} -> {ends[1]}")
    out = "\n".join(lines)
    return out if len(out) <= limit else out[:limit] + "\n[...] (artifact_read for the rest)"


def _find(found: list[dict], value, item: dict, index: int) -> int:
    text = str(value if value is not None else "").strip().strip("«»\"'")
    if re.fullmatch(r"#?\d+", text):
        at = int(text.lstrip("#")) - 1
        if 0 <= at < len(found):
            return at
        raise Problem(f"{label(index, item)}: there is no #{at + 1} (the board has {len(found)} things)")
    key = " ".join(re.sub(r"^\w+(?:\s+\w+)?\s*:\s*", "", text).lower().split()) if ":" in text else " ".join(
        text.lower().split())
    exact = [at for at, thing in enumerate(found) if thing["label"].lower() == key]
    partial = exact or [at for at, thing in enumerate(found) if key and key in thing["label"].lower()]
    if len(partial) == 1 or exact:
        return partial[0]
    raise Problem(f"{label(index, item)}: {'several things match' if partial else 'nothing on the board is'} "
                  f"{text[:60]!r}; name it #n")


def _edge_points(a: dict, b: dict) -> list[list[float]]:
    centre = lambda item: (item["x"] + item["w"] / 2, item["y"] + item["h"] / 2)   # noqa: E731
    return [list(board_text._edge(a, centre(b))), list(board_text._edge(b, centre(a)))]


def _remove(board: dict, thing: dict, links: list[dict], found: list[dict]) -> None:
    gone = {id(thing["item"])}
    gone |= {id(text) for text in board["items"] if text["type"] == "text" and thing["item"]["type"] in ("rect", "ellipse")
             and _inside(text, thing["item"])}
    at = found.index(thing)
    gone |= {id(link["item"]) for link in links if at in (link["start"], link["end"])}
    board["items"] = [item for item in board["items"] if id(item) not in gone]


def _relabel(board: dict, thing: dict, text: str) -> None:
    item = thing["item"]
    if item["type"] in ("rect", "ellipse"):
        label_item = None if item.get("text") else next(
            (entry for entry in board["items"] if entry["type"] == "text" and _inside(entry, item)), None)
        if label_item is not None:                    # a board made before shapes had labels: its text inside
            label_item["text"] = text
        else:                                          # the shape's own label, the shape grown to it
            item["text"] = text
            item.setdefault("size", board_text.LABEL_SIZE)
            item["h"] = max(item["h"], board_text.label_height(item))
    else:
        item["text"] = board_text._wrapped(text, 17) if item["type"] == "note" else text


def _colour(value: str, item: dict, index: int) -> str:
    word = str(value or "").strip().lower()
    word = COLOUR_WORDS.get(word, word)
    if word in board_text.NOTE_COLOURS:
        return board_text.NOTE_COLOURS[word]
    if re.fullmatch(r"#[0-9a-fA-F]{6}", word):
        return word
    raise Problem(f"{label(index, item)}: the colours are {', '.join(board_text.NOTE_COLOURS)} (or #rrggbb)")


def _add(board: dict, text: str, item: dict, index: int) -> None:
    found, _ = things(board)
    names = {thing["label"].lower(): thing["item"] for thing in found if thing["label"]}
    numbered = {f"#{at}": thing["item"] for at, thing in enumerate(found, 1)}
    lines, links = [], []
    for line in text.splitlines():
        match = re.match(r"^\s*(arrow|freccia|line|linea|link)\s*:\s*(.*)$", line, re.I)
        if match:
            parts = [part.strip().strip("«»\"'") for part in board_text._LINK.split(match.group(2)) if part.strip()]
            if len(parts) < 2:
                raise Problem(f"{label(index, item)}: write {match.group(1)}: A -> B")
            links.append(("line" if match.group(1).lower().startswith("lin") else "arrow", parts))
        elif line.strip():
            lines.append(line)
    new, problems = board_text.parse("\n".join(lines))
    if problems:
        raise Problem(f"{label(index, item)}: {problems[0]}")
    left, top, _, bottom = whiteboard.bounds(board["items"]) if board["items"] else (0, 0, 0, -board_text.GAP)
    # a note already on the board is not drawn twice (a model re-sends the whole list with the new line)
    existing = {thing["label"].lower() for thing in found if thing["label"]}
    added = [entry for entry in new["items"] if entry.get("type") != "note"
             or " ".join(str(entry.get("text", "")).lower().split()) not in existing]
    for entry in added:                                   # the new row under the drawing
        if "points" not in entry:
            entry["x"] += left
            entry["y"] += bottom + board_text.GAP
        entry.pop("id", None)
    board["items"] += added
    labels = {" ".join(str(entry.get("text", "")).lower().split()): entry for entry in added if entry.get("text")}
    for kind, parts in links:
        ends = []
        for part in parts:
            key = " ".join(part.lower().split())
            target = numbered.get(part) or labels.get(key) or names.get(key) or next(
                (thing for name, thing in names.items() if key and key in name), None)
            if target is None:
                raise Problem(f"{label(index, item)}: there is no {part[:40]!r} to link (add it as a note first)")
            ends.append(target)
        for start, end in zip(ends, ends[1:]):
            if start.get("type") == "text":
                start = next((shape for shape in board["items"] if shape["type"] in ("rect", "ellipse")
                              and _inside(start, shape)), start)
            if end.get("type") == "text":
                end = next((shape for shape in board["items"] if shape["type"] in ("rect", "ellipse")
                            and _inside(end, shape)), end)
            board["items"].append({"type": kind, "points": _edge_points(start, end), "color": "#2a2520", "width": 3})


def apply(text: str, ops: list[dict]) -> dict[str, str]:
    board = whiteboard.load({whiteboard.ENTRY: text})
    for index, item in enumerate(ops, 1):
        name = item.get("op")
        if name in board_text.ALIASES and name not in ("note",) and item.get("text") is not None:
            # {"op": "box", "text": "Budget"}: the kind of thing as the op, an add of that line
            line = str(item["text"]) if ":" in str(item["text"]).split("\n")[0] else f"{name}: {item['text']}"
            item, name = {**item, "op": "add", "text": line}, "add"
        if name in ("add", "notes"):
            _add(board, text_of(item, "board lines like note: ..., arrow: A -> B"), item, index)
            continue
        found, links = things(board)
        thing = found[_find(found, item.get("at"), item, index)]
        if name == "delete":
            _remove(board, thing, links, found)
        elif name in ("replace", "rename", "set"):
            new = re.sub(r"^#\d+\s+", "", text_of(item, "the new text").strip())   # "#1 title: ..." copied from the view
            match = re.match(r"^\s*(note|nota)(?:\s+(\w+))?\s*:\s*(.*)$", new, re.I)
            if match:
                new = match.group(3).strip()
                if match.group(2) and thing["item"]["type"] == "note":
                    thing["item"]["color"] = _colour(match.group(2), item, index)
            elif re.match(r"^\s*(title|titolo|box|text|testo|circle|ellipse)(?:\s+\w+)?\s*:", new, re.I):
                new = new.split(":", 1)[1].strip()
            _relabel(board, thing, new)
        elif name == "color":
            colour = _colour(item.get("text") or item.get("color"), item, index)
            key = "color" if thing["item"]["type"] in ("note", "text") else "fill"
            thing["item"][key] = colour
        elif name == "move":
            other = found[_find(found, item.get("to") or item.get("text"), item, index)]["item"]
            moved = thing["item"]
            at = found.index(thing)
            attached = [(link, found[link["end"] if link["start"] == at else link["start"]]["item"], link["start"] == at)
                        for link in links if at in (link["start"], link["end"])
                        and None not in (link["start"], link["end"])]
            dx = other["x"] + other["w"] + board_text.GAP - moved["x"]
            dy = other["y"] - moved["y"]
            moved["x"], moved["y"] = moved["x"] + dx, moved["y"] + dy
            for entry in board["items"]:
                if entry["type"] == "text" and moved["type"] in ("rect", "ellipse") and entry is not moved and _inside(
                        {**entry, "x": entry["x"] + dx, "y": entry["y"] + dy}, moved):
                    entry["x"], entry["y"] = entry["x"] + dx, entry["y"] + dy
            for link, far, outgoing in attached:              # its arrows follow it
                link["item"]["points"] = _edge_points(moved, far) if outgoing else _edge_points(far, moved)
        else:
            raise Problem(f"{label(index, item)}: a board takes add, delete, replace, color, move")
    taken = {entry.get("id") for entry in board["items"] if entry.get("id")}
    serial = 0
    for entry in board["items"]:
        while not entry.get("id"):
            serial += 1
            entry["id"] = f"e{serial}" if f"e{serial}" not in taken else None
        taken.add(entry["id"])
    clean = whiteboard.load({whiteboard.ENTRY: json.dumps(board)})
    return {whiteboard.ENTRY: json.dumps(clean, ensure_ascii=False)}
