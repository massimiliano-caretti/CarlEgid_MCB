"""Writing a Graph as a draw.io file: shape and edge styles, plain graphs and sequence diagrams."""

from __future__ import annotations

import html
import re

from engine.formats.diagrams.model import Graph

from engine.formats.diagrams.drawio.containers import compress_page
from engine.formats.diagrams.drawio.reading import ER_ENDS


XML_FORBIDDEN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

SHAPE_STYLES = {
    "rect": "rounded=0;whiteSpace=wrap;html=1;", "round": "rounded=1;whiteSpace=wrap;html=1;",
    "stadium": "rounded=1;arcSize=50;whiteSpace=wrap;html=1;", "ellipse": "ellipse;whiteSpace=wrap;html=1;",
    "circle": "ellipse;aspect=fixed;whiteSpace=wrap;html=1;",
    "doublecircle": "ellipse;shape=doubleEllipse;aspect=fixed;whiteSpace=wrap;html=1;",
    "diamond": "rhombus;whiteSpace=wrap;html=1;", "hexagon": "shape=hexagon;perimeter=hexagonPerimeter2;whiteSpace=wrap;html=1;",
    "parallelogram": "shape=parallelogram;perimeter=parallelogramPerimeter;whiteSpace=wrap;html=1;",
    "trapezoid": "shape=trapezoid;perimeter=trapezoidPerimeter;whiteSpace=wrap;html=1;",
    "cylinder": "shape=cylinder3;whiteSpace=wrap;html=1;boundedLbl=1;size=8;",
    "subroutine": "shape=process;whiteSpace=wrap;html=1;", "note": "shape=note;whiteSpace=wrap;html=1;size=10;",
    "text": "text;html=1;align=center;verticalAlign=middle;", "flag": "shape=step;perimeter=stepPerimeter;whiteSpace=wrap;html=1;",
    "start": "ellipse;aspect=fixed;fillColor=#000000;html=1;", "end": "ellipse;shape=doubleEllipse;aspect=fixed;fillColor=#000000;html=1;",
    "fork": "shape=line;strokeWidth=6;html=1;", "actor": "shape=umlActor;verticalLabelPosition=bottom;verticalAlign=top;html=1;",
}
HEADS_OUT = {"arrow": ("block", "1"), "open": ("open", "0"), "triangle": ("block", "0"), "diamond": ("diamond", "1"),
             "odiamond": ("diamond", "0"), "circle": ("oval", "0"), "cross": ("cross", "0"), "none": ("none", "0")}
ER_OUT = {v: k for k, v in ER_ENDS.items() if k not in ("ERone", "ERmany")}


def _attr(text: str) -> str:
    """An XML attribute value (the characters XML 1.0 forbids, which a label read elsewhere may carry, dropped)."""
    return html.escape(XML_FORBIDDEN.sub("", str(text)), quote=True).replace("\n", "&#xa;")


def _html_value(text: str) -> str:
    """A label as draw.io's html=1 text: escaped, lines joined with <br>."""
    return "<br>".join(html.escape(line) for line in str(text).split("\n"))


def _num(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".")


def _edge_style(head: str, tail: str, style: str, head_label: str = "", tail_label: str = "",
                orthogonal: bool = True) -> str:
    parts = ["html=1", "rounded=0" if orthogonal else "rounded=1",
             "edgeStyle=orthogonalEdgeStyle" if orthogonal else "edgeStyle=none"]
    for which, kind, card in (("end", head, head_label), ("start", tail, tail_label)):
        if card in ER_OUT and kind == "none":
            parts += [f"{which}Arrow={ER_OUT[card]}", f"{which}Fill=0"]
        else:
            arrow, fill = HEADS_OUT.get(kind, ("block", "1"))
            parts += [f"{which}Arrow={arrow}", f"{which}Fill={fill}"]
    if style in ("dashed", "dotted"):
        parts.append("dashed=1")
    if style == "thick":
        parts.append("strokeWidth=3")
    return ";".join(parts) + ";"


def write(graph: Graph, layout=None, compressed: bool = False) -> str:
    """An mxfile of one page drawn with CarlEgid's layout (computed when not given)."""
    from engine.formats.diagrams.layout import layout_graph

    layout = layout or layout_graph(graph)
    cells: list[str] = ['<mxCell id="0"/>', '<mxCell id="1" parent="0"/>']
    ids: dict[str, str] = {}
    used = {"0", "1"}

    def cell_id(name: str, prefix: str) -> str:
        """The cell id of a node / group (its own id when free, so a round trip keeps it) or of an edge."""
        if name not in ids:
            candidate = name if prefix in ("n", "g", "p") and name and name not in used else ""
            number = len(ids) + 2
            while not candidate or candidate in used:
                candidate, number = f"{prefix}{number}", number + 1
            ids[name] = candidate
            used.add(candidate)
        return ids[name]

    # the nodes and groups claim their own ids first; edges, rows and labels get generated ones
    for name in list(graph.clusters) + list(graph.nodes):
        cell_id(name, "g" if name in graph.clusters else ("p" if graph.kind == "sequence" else "n"))

    if graph.kind == "sequence":
        _write_sequence(graph, layout, cells, cell_id)
    else:
        _write_graph(graph, layout, cells, cell_id)
    model = ('<mxGraphModel dx="800" dy="600" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" '
             f'fold="1" page="0" pageScale="1" pageWidth="{_num(max(850, layout.width))}" '
             f'pageHeight="{_num(max(1100, layout.height))}" math="0" shadow="0"><root>'
             + "".join(cells) + "</root></mxGraphModel>")
    name = _attr(graph.title or graph.attrs.get("page") or "Page-1")
    body = compress_page(model) if compressed else model
    return (f'<mxfile host="CarlEgid" type="device"><diagram id="carlegid-1" name="{name}">{body}</diagram>'
            "</mxfile>\n")


def _write_graph(graph: Graph, layout, cells: list[str], cell_id) -> None:
    depth = {cid: len(graph.cluster_chain(cid)) for cid in graph.clusters}
    origin: dict[str, tuple[float, float]] = {}
    for cid in sorted(graph.clusters, key=lambda c: depth[c]):
        box = layout.clusters.get(cid)
        if box is None:
            continue
        parent = graph.clusters[cid].parent if graph.clusters[cid].parent in layout.clusters else None
        px, py = origin.get(parent, (0.0, 0.0)) if parent else (0.0, 0.0)
        origin[cid] = (box.x, box.y)
        cells.append(f'<mxCell id="{cell_id(cid, "g")}" value="{_attr(_html_value(graph.clusters[cid].label))}" '
                     'style="rounded=1;arcSize=4;whiteSpace=wrap;html=1;dashed=1;fillColor=none;verticalAlign=top;'
                     'align=left;spacingLeft=8;container=1;collapsible=0;" vertex="1" '
                     f'parent="{cell_id(parent, "g") if parent else "1"}"><mxGeometry x="{_num(box.x - px)}" '
                     f'y="{_num(box.y - py)}" width="{_num(box.w)}" height="{_num(box.h)}" as="geometry"/></mxCell>')
    for node in graph.nodes.values():
        box = layout.nodes[node.id]
        parent = node.parent if node.parent in origin else None
        px, py = origin.get(parent, (0.0, 0.0)) if parent else (0.0, 0.0)
        parent_ref = cell_id(parent, "g") if parent else "1"
        node_ref = cell_id(node.id, "n")
        if node.shape in ("class", "entity") or node.members:
            header = (f"&lt;&lt;{html.escape(node.stereotype)}&gt;&gt;<br>" if node.stereotype else "") + \
                _html_value(node.text)
            rows = max(1, len(node.members))
            start = 26 + (18 if node.stereotype else 0)
            height = max(box.h, start + rows * 22 + 8)
            cells.append(f'<mxCell id="{node_ref}" value="{_attr(header)}" style="swimlane;fontStyle=1;'
                         f'childLayout=stackLayout;horizontal=1;startSize={start};horizontalStack=0;resizeParent=1;'
                         'resizeParentMax=0;resizeLast=0;collapsible=0;marginBottom=0;whiteSpace=wrap;html=1;" '
                         f'vertex="1" parent="{parent_ref}"><mxGeometry x="{_num(box.x - px)}" y="{_num(box.y - py)}" '
                         f'width="{_num(box.w)}" height="{_num(height)}" as="geometry"/></mxCell>')
            for row, member in enumerate(node.members):
                cells.append(f'<mxCell id="{node_ref}r{row}" value="{_attr(html.escape(member))}" style="text;'
                             'strokeColor=none;fillColor=none;align=left;verticalAlign=top;spacingLeft=4;'
                             'spacingRight=4;overflow=hidden;rotatable=0;points=[[0,0.5],[1,0.5]];'
                             f'portConstraint=eastwest;whiteSpace=wrap;html=1;" vertex="1" parent="{node_ref}">'
                             f'<mxGeometry y="{_num(start + row * 22)}" width="{_num(box.w)}" height="22" '
                             'as="geometry"/></mxCell>')
            continue
        style = node.attrs.get("drawio_style") or SHAPE_STYLES.get(node.shape, SHAPE_STYLES["rect"])
        value = "" if node.shape in ("start", "end", "fork") else _html_value(node.text)
        cells.append(f'<mxCell id="{node_ref}" value="{_attr(value)}" style="{_attr(style)}" vertex="1" '
                     f'parent="{parent_ref}"><mxGeometry x="{_num(box.x - px)}" y="{_num(box.y - py)}" '
                     f'width="{_num(box.w)}" height="{_num(box.h)}" as="geometry"/></mxCell>')
    routes = {route.index: route for route in layout.routes}
    for number, edge in enumerate(graph.edges):
        if edge.source not in graph.nodes or edge.target not in graph.nodes:
            continue
        route = routes.get(number)
        edge_ref = cell_id(f"\x00edge{number}", "e")
        style = _edge_style(edge.head, edge.tail, edge.style, edge.head_label, edge.tail_label, layout.orthogonal)
        points = ""
        if route is not None and len(route.points) > 2 and not layout.from_file:
            points = '<Array as="points">' + "".join(f'<mxPoint x="{_num(x)}" y="{_num(y)}"/>'
                                                       for x, y in route.points[1:-1]) + "</Array>"
        elif edge.points:
            points = '<Array as="points">' + "".join(f'<mxPoint x="{_num(x)}" y="{_num(y)}"/>'
                                                       for x, y in edge.points) + "</Array>"
        cells.append(f'<mxCell id="{edge_ref}" value="{_attr(_html_value(edge.label))}" style="{style}" edge="1" '
                     f'parent="1" source="{cell_id(edge.source, "n")}" target="{cell_id(edge.target, "n")}">'
                     f'<mxGeometry relative="1" as="geometry">{points}</mxGeometry></mxCell>')
        for position, text in ((-1, edge.tail_label), (1, edge.head_label)):
            if text and not (text in ER_OUT and (edge.head if position == 1 else edge.tail) == "none"):
                cells.append(f'<mxCell id="{edge_ref}l{position + 1}" value="{_attr(html.escape(text))}" '
                             'style="edgeLabel;resizable=0;html=1;align=left;verticalAlign=bottom;" vertex="1" '
                             f'connectable="0" parent="{edge_ref}"><mxGeometry x="{position}" relative="1" '
                             'as="geometry"><mxPoint as="offset"/></mxGeometry></mxCell>')


def _write_sequence(graph: Graph, layout, cells: list[str], cell_id) -> None:
    for node in graph.nodes.values():
        box = layout.nodes[node.id]
        x, top, bottom = layout.lifelines[node.id]
        participant = "participant=umlActor;" if node.shape == "actor" else ""
        cells.append(f'<mxCell id="{cell_id(node.id, "p")}" value="{_attr(_html_value(node.text))}" '
                     f'style="shape=umlLifeline;{participant}perimeter=lifelinePerimeter;whiteSpace=wrap;html=1;'
                     'container=1;collapsible=0;recursiveResize=0;outlineConnect=0;size='
                     f'{_num(box.h)};" vertex="1" parent="1"><mxGeometry x="{_num(box.x)}" y="{_num(box.y)}" '
                     f'width="{_num(box.w)}" height="{_num(bottom - box.y)}" as="geometry"/></mxCell>')
    routes = {route.index: route for route in layout.routes}
    for number, message in enumerate(graph.messages):
        route = routes[number]
        (x1, y1), (x2, y2) = route.points[0], route.points[-1]
        arrow, fill = HEADS_OUT.get(message.head, ("block", "1"))
        style = (f"html=1;verticalAlign=bottom;endArrow={arrow};endFill={fill};edgeStyle=none;"
                 + ("dashed=1;" if message.style in ("dashed", "dotted") else ""))
        middle = ""
        if message.source == message.target:
            style += "rounded=0;"
            middle = '<Array as="points">' + "".join(f'<mxPoint x="{_num(x)}" y="{_num(y)}"/>'
                                                       for x, y in route.points[1:-1]) + "</Array>"
        cells.append(f'<mxCell id="{cell_id(chr(0) + f"message{number}", "m")}" value="{_attr(_html_value(message.label))}" style="{style}" '
                     f'edge="1" parent="1" source="{cell_id(message.source, "p")}" '
                     f'target="{cell_id(message.target, "p")}"><mxGeometry relative="1" as="geometry">'
                     f'<mxPoint x="{_num(x1)}" y="{_num(y1)}" as="sourcePoint"/>'
                     f'<mxPoint x="{_num(x2)}" y="{_num(y2)}" as="targetPoint"/>{middle}</mxGeometry></mxCell>')
    for number, frame in enumerate(layout.frames):
        label = f"{frame.kind} [{frame.label}]" if frame.label else frame.kind
        box = frame.box
        cells.append(f'<mxCell id="{cell_id(chr(0) + f"frame{number}", "f")}" value="{_attr(html.escape(label))}" style="shape=umlFrame;'
                     'whiteSpace=wrap;html=1;width=90;height=22;boundedLbl=1;verticalAlign=middle;align=left;'
                     f'spacingLeft=5;fillColor=none;" vertex="1" parent="1"><mxGeometry x="{_num(box.x)}" '
                     f'y="{_num(box.y)}" width="{_num(box.w)}" height="{_num(box.h)}" as="geometry"/></mxCell>')
    for number, (box, text) in enumerate(layout.notes):
        cells.append(f'<mxCell id="{cell_id(chr(0) + f"note{number}", "t")}" value="{_attr(_html_value(text))}" style="shape=note;'
                     'whiteSpace=wrap;html=1;size=10;fillColor=#fff2cc;" vertex="1" parent="1">'
                     f'<mxGeometry x="{_num(box.x)}" y="{_num(box.y)}" width="{_num(box.w)}" height="{_num(box.h)}" '
                     'as="geometry"/></mxCell>')
