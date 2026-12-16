"""
The animated explanation kind's source and its layout (kinds/explainer.py draws it, assets/explainer.js plays it).
Diagrammatic only: shapes, arrows, labels and captions; no picture, no person, no scene.

  explainer.md  '# Title', an optional line under it (the subtitle), then:
                  'box: Name', 'circle: Name', 'diamond: Name', 'store: Name'   a shape (a box when only a step names
                                       it); 'box: Name | note' a short note under its name; Italian, French,
                                       Spanish and German words too ('cerchio:', 'rombo:', 'archivio:' ...)
                  'layout: flow | row | circle'   how the shapes are placed (flow when absent: by the arrows)
                  then one step per line:
                  'A -> B [label] | caption'   an arrow drawn from A to B (its label optional); 'A -> B -> C' two;
                                       '<-' the other way, '<->' both ways, '--' a plain line, '→' and '=>' too
                  'A | caption'        A lit; 'A, B | caption' both
                  '| caption' or a plain line after the first step   a caption alone
                  'say: words' (also 'narration:', 'narrazione:') under a step: what its narration says instead of
                                       its caption (kinds/explainer.py narration_texts)
                Forgiven: '1.', '-', 'step 3:' before a step, **bold**, ':' instead of '|' after an arrow, a step
                with no caption, a shape named again with other capitals.
  parse(text)       {"title", "subtitle", "layout", "shapes": [{"id", "name", "form", "note"}], "steps": [{"edges":
                    [[from, to, label, way]], "focus": [ids], "caption", "say"}]}
  to_markdown(data) the source written back
  placed(data, wide)  {id: [x, y]} in a WIDE (1000 x 560) or NARROW (400 x 760) frame: the page takes the one that
                    fits its window, so a phone gets a column instead of a squeezed row
  wrapped(name)     the name in at most three short lines
"""

from __future__ import annotations

import math
import re

from engine.assistant.artifacts.kinds.lenient import strip_fences

MAX_SHAPES = 24
MAX_STEPS = 40
MAX_NAME = 60
MAX_CAPTION = 320
MAX_SAY = 600
FORMS = ("box", "circle", "diamond", "store")
FORM_WORDS = {
    "box": ("box", "rect", "rectangle", "block", "riquadro", "scatola", "blocco", "rettangolo", "boîte", "bloc",
            "caja", "bloque", "kasten", "block"),
    "circle": ("circle", "round", "ellipse", "node", "cerchio", "nodo", "cercle", "nœud", "círculo", "nodo", "kreis"),
    "diamond": ("diamond", "decision", "choice", "rombo", "decisione", "scelta", "losange", "décision", "decisión",
                "raute", "entscheidung"),
    "store": ("store", "database", "db", "cylinder", "storage", "archivio", "deposito", "cilindro", "magazzino",
              "stockage", "base de données", "almacén", "speicher", "datenbank"),
}
_FORM = {word: form for form, words in FORM_WORDS.items() for word in words}
LAYOUTS = ("flow", "row", "circle")
_LAYOUT_WORDS = {"flow": "flow", "flusso": "flow", "flux": "flow", "flujo": "flow", "fluss": "flow",
                 "row": "row", "line": "row", "riga": "row", "linea": "row", "ligne": "row", "fila": "row",
                 "reihe": "row", "circle": "circle", "cycle": "circle", "ring": "circle", "cerchio": "circle",
                 "ciclo": "circle", "cercle": "circle", "círculo": "circle", "kreis": "circle", "zyklus": "circle"}
WIDE, NARROW = (1000, 560), (400, 760)

_HEADING = re.compile(r"^(#{1,6})\s*(.+?)\s*#*$")
_SHAPE = re.compile(r"^(?:[-*+]\s*)?([a-zà-ÿœ ]{2,18})\s*:\s*(.+)$", re.I)
_LAYOUT = re.compile(r"^(?:layout|disposizione|schema|disposition|diseño|anordnung)\s*:\s*(\S+)", re.I)
_LEAD = re.compile(r"^\s*(?:[-*+•·]|\d{1,3}[.)]|(?:step|passo|fase|étape|paso|schritt)\s*\d*\s*[:.)])\s*", re.I)
_ARROW = re.compile(r"\s*(<-->|<->|↔|<=>|-->|<-|←|<=|->|→|=>|--)\s*")
_LABEL = re.compile(r"\s*\[([^\]]{1,60})\]\s*$")
_MARKS = re.compile(r"\*\*|__|`")
_SAY = re.compile(r"^(?:say|narration|narrazione)\s*:\s*(.*)$", re.I)
_WAYS = {"->": "to", "-->": "to", "→": "to", "=>": "to", "<-": "back", "←": "back", "<=": "back", "<->": "both",
         "<-->": "both", "↔": "both", "<=>": "both", "--": "none"}


def _clean(text: str, limit: int) -> str:
    return " ".join(_MARKS.sub("", str(text or "")).split())[:limit]


def _id(name: str) -> str:
    return " ".join(name.lower().split())


class _Reader:
    def __init__(self):
        self.data = {"title": "", "subtitle": "", "layout": "flow", "shapes": [], "steps": []}
        self.by_id: dict[str, dict] = {}

    def shape(self, name: str, form: str = "", note: str = "") -> str | None:
        name = _clean(name, MAX_NAME).strip(" .,;")
        if not name:
            return None
        key = _id(name)
        found = self.by_id.get(key)
        if found is None:
            if len(self.data["shapes"]) >= MAX_SHAPES:
                return None
            found = {"id": f"s{len(self.data['shapes'])}", "name": name, "form": form or "box", "note": ""}
            self.by_id[key] = found
            self.data["shapes"].append(found)
        if form:
            found["form"] = form
        if note:
            found["note"] = _clean(note, 120)
        return found["id"]

    def step(self, line: str) -> None:
        if len(self.data["steps"]) >= MAX_STEPS:
            return
        head, bar, caption = line.partition("|")
        parts = _ARROW.split(head)
        if len(parts) == 1 and not bar:
            if not self.data["steps"] and not self.data["subtitle"] and not self.data["shapes"]:
                self.data["subtitle"] = _clean(line, 240)
                return
            self.data["steps"].append({"edges": [], "focus": [], "caption": _clean(line, MAX_CAPTION), "say": ""})
            return
        if len(parts) > 1 and not caption:             # 'A -> B: caption' (':' for '|' after an arrow)
            last, _, rest = parts[-1].partition(":")
            if rest.strip():
                parts[-1], caption = last, rest
        edges, focus = [], []
        label_match = _LABEL.search(parts[-1])
        label = _clean(label_match.group(1), 60) if label_match else ""
        if label_match:
            parts[-1] = parts[-1][:label_match.start()]
        names = parts[0::2]
        if len(names) == 1:
            focus = [found for name in re.split(r"\s*[,;&+]\s*", names[0]) if (found := self.shape(name))]
        else:
            ids = [self.shape(name) for name in names]
            for index, way in enumerate(parts[1::2]):
                first, second = ids[index], ids[index + 1]
                if first and second and first != second:
                    edges.append([first, second, label if index == len(names) - 2 else "", _WAYS.get(way, "to")])
            focus = [shape for shape in ids if shape]
        self.data["steps"].append({"edges": edges, "focus": list(dict.fromkeys(focus)),
                                   "caption": _clean(caption, MAX_CAPTION), "say": ""})


def parse(text: str) -> dict:
    reader = _Reader()
    data = reader.data
    for raw in strip_fences(str(text or "").strip()).splitlines():
        line = raw.strip()
        if not line or line.startswith("<!--") or re.fullmatch(r"[-*_=]{3,}", line):
            continue
        heading = _HEADING.match(line)
        if heading:
            if not data["title"]:
                data["title"] = _clean(heading.group(2), 160)
            continue
        if (said := _SAY.match(_LEAD.sub("", line))):         # the narration of the step above
            if data["steps"]:
                data["steps"][-1]["say"] = _clean(said.group(1), MAX_SAY)
            continue
        if (layout := _LAYOUT.match(line)):
            data["layout"] = _LAYOUT_WORDS.get(layout.group(1).lower().strip(".,;"), "flow")
            continue
        shape = _SHAPE.match(line)
        if shape and _FORM.get(shape.group(1).lower().strip()):
            name, _, note = shape.group(2).partition("|")
            reader.shape(name, _FORM[shape.group(1).lower().strip()], note)
            continue
        body = _LEAD.sub("", line)
        if body.startswith("|"):
            if len(data["steps"]) < MAX_STEPS:
                data["steps"].append({"edges": [], "focus": [], "caption": _clean(body[1:], MAX_CAPTION), "say": ""})
            continue
        reader.step(body)
    return data


def to_markdown(data: dict) -> str:
    lines = [f"# {data['title']}"] if data.get("title") else []
    lines += [data["subtitle"]] if data.get("subtitle") else []
    lines += ["", f"layout: {data.get('layout') or 'flow'}"]
    names = {shape["id"]: shape["name"] for shape in data.get("shapes") or []}
    lines += [f"{shape['form']}: {shape['name']}" + (f" | {shape['note']}" if shape["note"] else "")
              for shape in data.get("shapes") or []]
    lines.append("")
    arrows = {"to": "->", "back": "<-", "both": "<->", "none": "--"}
    for number, step in enumerate(data.get("steps") or [], 1):
        edges = step["edges"]
        if edges:                                   # a step's arrows are a chain: A -> B <- C [label of the last]
            head = names[edges[0][0]] + "".join(f" {arrows[way]} {names[b]}" for _, b, _, way in edges)
            head += f" [{edges[-1][2]}]" if edges[-1][2] else ""
        else:
            head = ", ".join(names[shape] for shape in step["focus"])
        lines.append(f"{number}. {head} | {step['caption']}".replace(". " + " |", ". |").rstrip()
                     if head or step["caption"] else f"{number}. |")
        if step.get("say"):
            lines.append(f"   say: {step['say']}")
    return "\n".join(lines).strip("\n") + "\n"


# ----- layout ------------------------------------------------------------------------------------------------------

def _ranks(data: dict) -> dict[str, int]:
    """Each shape's column: the longest chain of arrows that reaches it (an arrow back to an earlier shape is a
    loop and does not count), in the order the steps name them."""
    order = [shape["id"] for shape in data["shapes"]]
    seen_at = {shape: index for index, shape in enumerate(order)}
    rank = dict.fromkeys(order, 0)
    edges = [(a, b) if way != "back" else (b, a) for step in data["steps"] for a, b, _, way in step["edges"]]
    forward = [(a, b) for a, b in edges if seen_at[a] < seen_at[b]]
    for _ in range(len(order)):
        changed = False
        for a, b in forward:
            if rank[b] < rank[a] + 1:
                rank[b], changed = rank[a] + 1, True
        if not changed:
            break
    return rank


def _cycle(data: dict) -> bool:
    edges = [(a, b) for step in data["steps"] for a, b, _, way in step["edges"] if way in ("to", "both")]
    shapes = {shape["id"] for shape in data["shapes"]}
    if len(shapes) < 3 or not edges:
        return False
    following = {a: b for a, b in edges}
    start = edges[0][0]
    at, walked = start, []
    while at in following and at not in walked:
        walked.append(at)
        at = following[at]
    return at == start and len(walked) >= max(3, len(shapes) - 1)


def mode(data: dict) -> str:
    """The layout the source asks, else a circle for a loop, a flow when there are arrows, a row when not."""
    if data.get("layout") in ("row", "circle"):
        return data["layout"]
    if _cycle(data):
        return "circle"
    return "flow" if any(step["edges"] for step in data["steps"]) else "row"


def placed(data: dict, wide: bool = True) -> dict[str, list[float]]:
    width, height = WIDE if wide else NARROW
    ids = [shape["id"] for shape in data["shapes"]]
    if not ids:
        return {}
    how = mode(data)
    if how == "circle":
        radius_x, radius_y = (width * 0.36, height * 0.34) if wide else (width * 0.32, height * 0.36)
        return {shape: [round(width / 2 + radius_x * math.sin(2 * math.pi * index / len(ids)), 1),
                        round(height / 2 - radius_y * math.cos(2 * math.pi * index / len(ids)), 1)]
                for index, shape in enumerate(ids)}
    if how == "row":
        columns = {shape: index for index, shape in enumerate(ids)}
        if len(ids) > 5:                                  # two rows (wide) or columns (narrow) of a long row
            per = math.ceil(len(ids) / 2)
            columns = {shape: index % per for index, shape in enumerate(ids)}
            lanes = {shape: index // per for index, shape in enumerate(ids)}
        else:
            lanes = dict.fromkeys(ids, 0)
    else:
        columns = _ranks(data)
        lanes, used = {}, {}
        for shape in ids:
            lanes[shape] = used.get(columns[shape], 0)
            used[columns[shape]] = lanes[shape] + 1
    count = max(columns.values()) + 1
    depth = {column: sum(1 for shape in ids if columns[shape] == column) for column in set(columns.values())}
    found = {}
    for shape in ids:
        along = (columns[shape] + 0.5) / count
        size = depth[columns[shape]] if how != "row" else max(lanes.values()) + 1
        across = (lanes[shape] + 0.5) / size
        x, y = (along, across) if wide else (across, along)
        found[shape] = [round(70 + x * (width - 140), 1), round(56 + y * (height - 112), 1)]
    return found


def wrapped(name: str, width: int = 15) -> list[str]:
    words, lines = name.split(), [""]
    for word in words:
        if lines[-1] and len(lines[-1]) + 1 + len(word) > width:
            lines.append(word)
        else:
            lines[-1] = f"{lines[-1]} {word}".strip()
    if len(lines) > 3:
        lines = lines[:2] + [" ".join(lines[2:])[:width - 1] + "…"]
    return lines


__all__ = ["FORMS", "LAYOUTS", "MAX_STEPS", "NARROW", "WIDE", "mode", "parse", "placed", "to_markdown", "wrapped"]
