"""Reading draw.io pages (mxGraphModel cells) into Graphs: shapes, edges, ER ends, sequence diagrams."""

from __future__ import annotations

import bisect
import html
import re
from xml.etree import ElementTree

from engine.formats.diagrams import drawio
from engine.formats.diagrams.drawio_numbers import _coordinate, _float, _geometry
from engine.formats.diagrams.model import (
    MAX_SOURCE_BYTES, Cluster, DiagramError, Edge, Fragment, Graph, Message, Note, clip,
)

from engine.formats.diagrams.drawio.containers import PNG_SIGNATURE, _xml, decompress_page, png_mxfile, svg_mxfile


MAX_PAGES = 200
MAX_INFLATED_BYTES = 4 * MAX_SOURCE_BYTES   # the compressed pages of one file together (each tiny page could
                                            # inflate to the per-page limit: a bomb of thousands of pages)
MAX_CELLS = 60_000                          # cells of one page: vertices, edges, labels, layers


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def read_bytes(data: bytes) -> list[Graph]:
    """Every page of a draw.io file (plain or compressed), SVG or PNG export, as Graphs."""
    if len(data) > 4 * MAX_SOURCE_BYTES:
        raise DiagramError(f"file too large ({len(data):,} bytes)")
    if data.startswith(PNG_SIGNATURE):
        text = png_mxfile(data)
        if text is None:
            raise DiagramError("this PNG carries no draw.io diagram (not exported with 'Include a copy of my diagram')")
        data = text.encode("utf-8")
    elif b"<svg" in data[:4096] and b"<mxfile" not in data[:256]:
        text = svg_mxfile(data)
        if text is None:
            raise DiagramError("this SVG carries no draw.io diagram")
        data = text.encode("utf-8")
    root = _xml(data)
    pages: list[tuple[str, ElementTree.Element]] = []
    if root.tag == "mxGraphModel":
        pages.append(("", root))
    elif root.tag == "mxfile":
        inflated = 0
        for diagram in root.findall("diagram"):
            if len(pages) >= MAX_PAGES:
                raise DiagramError(f"too many pages in the draw.io file (limit {MAX_PAGES})")
            name = diagram.get("name") or f"Page-{len(pages) + 1}"
            model = diagram.find("mxGraphModel")
            if model is None:
                if not (diagram.text or "").strip():
                    continue
                text = decompress_page(diagram.text)
                inflated += len(text)
                limit = drawio.MAX_INFLATED_BYTES   # read on the package at call time: a caller may tune it there
                if inflated > limit:
                    raise DiagramError(f"the compressed pages expand beyond {limit:,} bytes together")
                model = _xml(text)
            pages.append((name, model))
    elif root.tag == "diagram":
        model = root.find("mxGraphModel")
        pages.append((root.get("name") or "", model if model is not None else _xml(decompress_page(root.text or ""))))
    else:
        raise DiagramError(f"not a draw.io file (root element <{root.tag}>)")
    if not pages:
        raise DiagramError("the draw.io file has no pages")
    return [_page(name, model) for name, model in pages]


def parse(text: str) -> Graph:
    """The first page of a draw.io document given as text."""
    return read_bytes(text.encode("utf-8"))[0]


def style_of(text: str) -> dict[str, str]:
    style: dict[str, str] = {}
    for part in (text or "").split(";"):
        if not part:
            continue
        key, sep, value = part.partition("=")
        style[key.strip()] = value.strip() if sep else ""
    return style


def plain_label(value: str, is_html: bool) -> str:
    if not value:
        return ""
    if is_html or re.search(r"<(br|div|p|span|b|i|font)\b", value, re.IGNORECASE):
        value = re.sub(r"<br\s*/?>|</div>|</p>|</li>", "\n", value, flags=re.IGNORECASE)
        value = re.sub(r"<[^>]+>", "", value)
        value = html.unescape(value)
    return "\n".join(line.strip() for line in value.split("\n") if line.strip()).strip()


VERTEX_SHAPES = (("umlActor", "actor"), ("ellipse", "ellipse"), ("doubleEllipse", "doublecircle"),
                 ("rhombus", "diamond"), ("cylinder", "cylinder"), ("datastore", "cylinder"), ("hexagon", "hexagon"),
                 ("parallelogram", "parallelogram"), ("trapezoid", "trapezoid"), ("process", "subroutine"),
                 ("note", "note"), ("text", "text"), ("label", "text"), ("step", "flag"), ("document", "rect"),
                 ("cloud", "round"), ("triangle", "diamond"), ("line", "fork"))
ARROWS_IN = {"classic": "arrow", "block": "arrow", "blockThin": "arrow", "classicThin": "arrow", "open": "open",
             "openThin": "open", "diamond": "diamond", "diamondThin": "diamond", "oval": "circle", "dash": "cross",
             "cross": "cross", "none": "none", "": "none", "async": "open", "openAsync": "open", "box": "diamond",
             "halfCircle": "circle", "doubleBlock": "arrow"}
ER_ENDS = {"ERmandOne": "1", "ERone": "1", "ERzeroToOne": "0..1", "ERoneToMany": "1..*", "ERzeroToMany": "0..*",
           "ERmany": "*"}


def _shape(style: dict[str, str]) -> str:
    names = [style.get("shape", "")] + [key for key, value in style.items() if value == ""]
    black = style.get("fillColor", "").lower() in ("#000000", "#000", "black")
    shape = next((shape for n in names if n for name, shape in VERTEX_SHAPES       # shape= first, then bare words
                  if n == name or n.endswith("." + name) or (n.startswith(name) and n[len(name):].isdigit())), None)
    if shape == "ellipse":
        return "start" if black else "circle" if style.get("aspect") == "fixed" else "ellipse"
    if shape == "doublecircle":
        return "end" if black else "doublecircle"
    if shape:
        return shape
    if style.get("rounded") == "1":
        return "stadium" if style.get("arcSize") == "50" else "round"
    return "rect"


def _end(style: dict[str, str], which: str) -> tuple[str, str]:
    """(head kind, ER cardinality text) of one end (which = start | end)."""
    arrow = style.get(f"{which}Arrow", "classic" if which == "end" else "none")
    if arrow in ER_ENDS:
        return "none", ER_ENDS[arrow]
    kind = ARROWS_IN.get(arrow, "arrow")
    if style.get(f"{which}Fill") == "0":
        kind = {"arrow": "triangle", "diamond": "odiamond"}.get(kind, kind)
    return kind, ""


def _cells(model) -> list[dict]:
    root = model.find("root")
    if root is None:
        raise DiagramError("draw.io page without a <root>")
    cells = []
    for element in root:
        if element.tag == "mxCell":
            cell, label = element, element.get("value", "")
        elif element.tag in ("object", "UserObject"):
            cell = element.find("mxCell")
            if cell is None:
                continue
            label = element.get("label", "")
            cell.set("id", element.get("id", cell.get("id", "")))
        else:
            continue
        if len(cells) >= MAX_CELLS:
            raise DiagramError(f"too many cells in the draw.io page (limit {MAX_CELLS:,})")
        cells.append({"id": cell.get("id", ""), "parent": cell.get("parent"), "label": label, "cell": cell,
                      "style": style_of(cell.get("style", "")), "vertex": cell.get("vertex") == "1",
                      "edge": cell.get("edge") == "1", "source": cell.get("source"), "target": cell.get("target")})
    return cells


def _page(name: str, model) -> Graph:
    cells = _cells(model)
    by_id = {c["id"]: c for c in cells}
    graph = Graph(kind="flowchart", title="", source_format="drawio")
    graph.attrs["page"] = name
    if len([c for c in cells if c["vertex"]]) > 5000:
        raise DiagramError("too many cells in the draw.io page")
    layers = {c["id"] for c in cells if c["parent"] in (None, "", "0") and not c["vertex"] and not c["edge"]}
    edges = {c["id"] for c in cells if c["edge"]}

    def absolute(cell_id: str) -> tuple[float, float, float, float] | None:
        cell = by_id.get(cell_id)
        if cell is None:
            return None
        geometry = _geometry(cell["cell"])
        if geometry is None:
            return None
        x, y, w, h = geometry
        seen = {cell_id}
        parent = cell["parent"]
        while parent in by_id and parent not in layers and parent not in seen:
            seen.add(parent)
            parent_geometry = _geometry(by_id[parent]["cell"])
            if parent_geometry and by_id[parent]["vertex"]:
                x, y = x + parent_geometry[0], y + parent_geometry[1]
            parent = by_id[parent]["parent"]
        return x, y, w, h

    children: dict[str, list[dict]] = {}
    for cell in cells:
        if cell["vertex"] and cell["parent"] in by_id and cell["parent"] not in layers:
            children.setdefault(cell["parent"], []).append(cell)
    lifelines = [c for c in cells if c["vertex"] and "umlLifeline" in (c["style"].get("shape", "") + str(c["style"]))]
    if lifelines:
        return _sequence_page(graph, cells, by_id, lifelines, absolute)
    # classes: swimlanes whose children are text rows (stackLayout)
    class_rows: dict[str, list[str]] = {}
    for cell in cells:
        style = cell["style"]
        if cell["vertex"] and "swimlane" in style and style.get("childLayout") == "stackLayout":
            rows = [plain_label(child["label"], True) for child in children.get(cell["id"], [])
                    if "line" not in child["style"] and child["style"].get("shape") != "line"]
            class_rows[cell["id"]] = [row for r in rows for row in r.split("\n") if row]
    row_cells = {child["id"] for cid in class_rows for child in children.get(cid, [])}
    containers = {c["id"] for c in cells if c["vertex"] and c["id"] not in class_rows and c["id"] not in row_cells
                  and (any(ch["vertex"] and ch["id"] not in row_cells for ch in children.get(c["id"], []))
                       or "swimlane" in c["style"] or c["style"].get("container") == "1"
                       or "group" in c["style"])}
    edge_labels: dict[str, list[tuple[float, str]]] = {}
    for cell in cells:
        if cell["vertex"] and cell["parent"] in edges:
            geometry = cell["cell"].find("mxGeometry")
            position = _float(geometry.get("x", 0)) if geometry is not None and geometry.get("relative") == "1" else 0.0
            edge_labels.setdefault(cell["parent"], []).append((position, plain_label(cell["label"], True)))
    for cell in cells:
        if not cell["vertex"] or cell["id"] in row_cells or cell["parent"] in edges:
            continue
        label = plain_label(cell["label"], cell["style"].get("html") == "1")
        parent = cell["parent"] if cell["parent"] in containers else None
        if cell["id"] in containers:
            graph.clusters[cell["id"]] = Cluster(cell["id"], clip(label), parent, absolute(cell["id"]))
            continue
        node = graph.node(cell["id"], label, "class" if cell["id"] in class_rows else _shape(cell["style"]))
        node.parent = parent
        node.geometry = absolute(cell["id"])
        node.members = [clip(m) for m in class_rows.get(cell["id"], [])]
        if node.label.startswith("«") or node.label.startswith("<<"):
            first, _, rest = node.label.partition("\n")
            if rest:
                node.stereotype, node.label = first.strip("«»<> "), rest
        node.attrs["drawio_style"] = cell["cell"].get("style", "")
    first_inside: dict[str, str] = {}                 # a container's first node: where an edge to it is attached
    for node in graph.nodes.values():
        if node.parent is not None:
            first_inside.setdefault(node.parent, node.id)
    unconnected: list[str] = []
    for cell in cells:
        if not cell["edge"]:
            continue
        source, target = cell["source"], cell["target"]
        ends = []
        for end in (source, target):
            if end in row_cells:
                end = by_id[end]["parent"]
            if end in containers and end in graph.clusters:
                end = first_inside.get(end)
            ends.append(end if end in graph.nodes else None)
        if None in ends:
            unconnected.append(cell["id"])
            continue
        style = cell["style"]
        head, head_card = _end(style, "end")
        tail, tail_card = _end(style, "start")
        texts = [plain_label(cell["label"], style.get("html") == "1")]
        head_label, tail_label = head_card, tail_card
        for position, text in sorted(edge_labels.get(cell["id"], [])):
            if position <= -0.5 and not tail_label:
                tail_label = text
            elif position >= 0.5 and not head_label:
                head_label = text
            else:
                texts.append(text)
        edge = Edge(ends[0], ends[1], clip("\n".join(t for t in texts if t)),
                    "dashed" if style.get("dashed") == "1" else "thick" if _float(style.get("strokeWidth")) >= 2.5
                    else "solid", head, tail, head_label, tail_label)
        geometry = cell["cell"].find("mxGeometry")
        if geometry is not None:
            array = geometry.find("Array")
            if array is not None:
                offset = absolute(cell["parent"])[:2] if cell["parent"] in by_id and absolute(cell["parent"]) else (0, 0)
                for point in array.findall("mxPoint"):
                    try:
                        edge.points.append((_coordinate(point.get("x", 0)) + offset[0],
                                            _coordinate(point.get("y", 0)) + offset[1]))
                    except ValueError:
                        continue
        if any(card for card in (head_card, tail_card)):
            graph.kind = "er"
        graph.add_edge(edge)
    if unconnected:
        graph.warnings.append(f"{len(unconnected)} draw.io edge(s) not connected at both ends skipped ("
                              + ", ".join(unconnected[:5]) + (" ..." if len(unconnected) > 5 else "") + ")")
    if graph.kind != "er" and graph.nodes and sum(1 for n in graph.nodes.values() if n.shape == "class") * 2 >= len(graph.nodes):
        graph.kind = "class"
    if graph.kind == "er":
        for node in graph.nodes.values():
            if node.shape == "class":
                node.shape = "entity"
    if not graph.nodes and not graph.clusters:
        raise DiagramError(f"draw.io page {name or '1'} is empty")
    for cid, cluster in list(graph.clusters.items()):
        if not any(n.parent == cid for n in graph.nodes.values()) and not any(
                c.parent == cid for c in graph.clusters.values()):
            # an empty container is a box of its own
            del graph.clusters[cid]
            node = graph.node(cid, cluster.label, "rect")
            node.geometry = cluster.geometry
            node.parent = cluster.parent if cluster.parent in graph.clusters else None
    return graph


def _sequence_page(graph: Graph, cells, by_id, lifelines, absolute) -> Graph:
    graph.kind = "sequence"
    lifelines.sort(key=lambda c: (absolute(c["id"]) or (0, 0, 0, 0))[0])
    owner: dict[str, str] = {}
    for cell in lifelines:
        node = graph.node(cell["id"], plain_label(cell["label"], True), "actor"
                          if cell["style"].get("participant") == "umlActor" else "rect")
        owner[cell["id"]] = node.id
    for cell in cells:                       # activation boxes and other children of a lifeline
        parent, seen = cell["parent"], set()
        while parent in by_id and parent not in owner and by_id[parent]["vertex"] and parent not in seen:
            seen.add(parent)                 # a parent cycle (A in B, B in A) ends the walk (review 2026-10-29)
            parent = by_id[parent]["parent"]
        if cell["vertex"] and parent in owner:
            owner[cell["id"]] = owner[parent]
    messages = []
    for cell in cells:
        if not cell["edge"]:
            continue
        source, target = owner.get(cell["source"] or ""), owner.get(cell["target"] or "")
        geometry = cell["cell"].find("mxGeometry")
        y = None
        if geometry is not None:
            for point in geometry.iter("mxPoint"):
                if point.get("as") in ("sourcePoint", "targetPoint") or point.get("as") is None:
                    try:
                        y = _coordinate(point.get("y", 0))
                        break
                    except ValueError:
                        continue
        if y is None and cell["source"] in by_id:
            exit_y = cell["style"].get("exitY")
            box = absolute(cell["source"])
            if exit_y and box:
                y = box[1] + _float(exit_y) * box[3]
        if source is None or target is None:
            graph.warnings.append(f"draw.io message {cell['id']} not attached to two lifelines: skipped")
            continue
        style = cell["style"]
        head, _ = _end(style, "end")
        if head == "triangle":
            head = "arrow"
        messages.append((y if y is not None else float(len(messages)), Message(
            source, target, plain_label(cell["label"], True), "dashed" if style.get("dashed") == "1" else "solid",
            head)))
    messages.sort(key=lambda item: item[0])
    heights = [y for y, _ in messages]
    graph.messages = [m for _, m in messages]

    def index_at(y: float) -> int:
        return bisect.bisect_left(heights, y)             # the messages above y (heights are sorted)
    for cell in cells:
        style = cell["style"]
        box = absolute(cell["id"]) if cell["vertex"] else None
        if box is None or cell["id"] in owner:
            continue
        if style.get("shape") == "umlFrame":
            label = plain_label(cell["label"], True)
            kind, _, rest = label.partition(" ")
            start, end = index_at(box[1]), index_at(box[1] + box[3]) - 1
            graph.add_fragment(Fragment(kind or "group", rest.strip("[] "), start, end))
        elif style.get("shape") == "note" or "note" in style:
            over = [n for n, lifeline in zip(graph.nodes, lifelines) if (absolute(lifeline["id"]) or (0, 0, 0, 0))[0]
                    <= box[0] + box[2] and box[0] <= sum((absolute(lifeline["id"]) or (0, 0, 0, 0))[0:3:2])]
            graph.add_note(Note(plain_label(cell["label"], True), over or list(graph.nodes)[:1],
                                    index_at(box[1]) - 1))
    return graph
