"""
I36 diagrams, the library (engine/formats/diagrams):

  - every syntax is read: Mermaid flowchart / sequence / class / ER / state, PlantUML sequence / class / activity /
    description, Graphviz DOT (clusters, records, attributes, HTML labels), draw.io plain, compressed, multi-page,
    .drawio.svg and .drawio.png (tEXt and zTXt);
  - round trips: each syntax written and read back gives the same nodes / edges / labels / groups; conversions
    between the syntaxes keep the structure; draw.io keeps the ids, shapes, cardinalities and sequence order;
  - untrusted input: DOCTYPE / entities refused, an inflated page bounded, sizes bounded;
  - layout: no two nodes overlap and no edge label sits on a node on sample graphs (cycles, clusters, LR, labels,
    random graphs), sequence participants apart; SVG without scripts with the light / dark variables; a PNG;
  - the real renderer: Graphviz dot (skipped when not installed) draws a .dot, and as the layout engine its
    positions feed CarlEgid's drawing; without a program the built-in drawing is used and nothing fails.
"""

from __future__ import annotations

import base64
import random
import urllib.parse
import zlib
from pathlib import Path

import pytest

from engine.formats.diagrams import dot, drawio, mermaid, plantuml, renderers
from engine.formats.diagrams.formats import file_format, normal_formats, parse_text, read_file, text_format, write_text
from engine.formats.diagrams.layout import layout_graph, overlapping_nodes
from engine.formats.diagrams.model import DiagramError, Edge, Graph, graph_from_json
from engine.formats.diagrams.render import to_png, to_svg

FLOW = """flowchart TD
  A[Start] --> B{Is it working?}
  B -->|Yes| C(Ship it)
  B -- No --> D[Debug]
  D --> E[(Logs DB)]
  D --> B
  C --> F([Done])
  C & D -.-> G[[Report]]
  subgraph team [Team work]
    D
    E
  end
  classDef hot fill:#f96
"""
SEQUENCE = """sequenceDiagram
  participant A as Alice
  actor B as Bob
  A->>B: Hello Bob
  B-->>A: Fine
  loop Every minute
    B->>A: ping
  end
  alt ok
    A-xB: bye
  else not ok
    A-)B: later
  end
  Note over A,B: they talked
"""
CLASS = """classDiagram
  Animal <|-- Duck
  Animal "1" *-- "many" Leg : has
  class Animal {
    <<abstract>>
    +int age
    +isMammal() bool
  }
  class Duck {
    +swim()
  }
"""
ER = """erDiagram
  CUSTOMER ||--o{ ORDER : places
  ORDER ||--|{ LINE-ITEM : contains
  CUSTOMER {
    string name PK
  }
"""
STATE = """stateDiagram-v2
  [*] --> Still
  Still --> Moving : push
  Moving --> Still : stop
  Moving --> [*]
  state Moving {
    [*] --> Slow
    Slow --> Fast : speed up
  }
"""
DOT = """// services
digraph "Shop" {
  rankdir=LR; label="Shop services"
  node [shape=box];
  web [label="Web\\nfront"];
  db [shape=cylinder, label=<<b>DB</b>>];
  subgraph cluster_back { label="Backend"; api; worker -> queue [style=dashed, label="jobs"]; }
  web -> api -> {db queue};
  queue -> web [dir=both, arrowtail=empty, taillabel="1"];
  rec [shape=record, label="{Order|+id\\l|+total()\\l}"];
}
"""
PUML_SEQ = """@startuml
title Login
actor User
participant "Web Server" as WS
User -> WS : login
WS --> User : ok
@enduml"""
PUML_CLASS = """@startuml
package Shapes {
  abstract class Shape {
    +area() : float
  }
  class Circle
}
interface Drawable
Shape <|-- Circle
Circle ..|> Drawable
@enduml"""
PUML_ACTIVITY = """@startuml
start
:Read input;
if (valid?) then (yes)
  :Process;
else (no)
  :Report error;
endif
while (more?) is (yes)
  :Next;
endwhile (no)
stop
@enduml"""


def structure(graph: Graph):
    """What a round trip must keep (ids aside): node labels / shapes / groups / members, edges, messages."""
    if graph.kind == "sequence":
        return (sorted((n.text, n.shape) for n in graph.nodes.values()),
                [(graph.nodes[m.source].text, graph.nodes[m.target].text, m.label, m.style, m.head) for m in graph.messages],
                [(f.kind, f.label, f.start, f.end) for f in graph.fragments], [(n.text, n.after) for n in graph.notes])
    group = {cid: c.label for cid, c in graph.clusters.items()}
    return (sorted((n.text, n.shape, group.get(n.parent), tuple(n.members)) for n in graph.nodes.values()),
            sorted((graph.nodes[e.source].text, graph.nodes[e.target].text, e.label, e.style, e.head, e.tail,
                    e.head_label, e.tail_label) for e in graph.edges))


def edges_by_text(graph: Graph):
    return sorted((graph.nodes[e.source].text, graph.nodes[e.target].text, e.label) for e in graph.edges)


# --------------------------------------------------------------------------- #
# Reading each syntax
# --------------------------------------------------------------------------- #

def test_mermaid_flowchart_shapes_links_chains_and_subgraphs():
    graph = mermaid.parse(FLOW)
    assert graph.kind == "flowchart" and graph.direction == "TB" and not graph.warnings
    shapes = {n.id: n.shape for n in graph.nodes.values()}
    assert shapes == {"A": "rect", "B": "diamond", "C": "round", "D": "rect", "E": "cylinder", "F": "stadium",
                      "G": "subroutine"}
    assert ("B", "C", "Yes") in [(e.source, e.target, e.label) for e in graph.edges]
    assert ("B", "D", "No") in [(e.source, e.target, e.label) for e in graph.edges]
    dashed = [(e.source, e.target) for e in graph.edges if e.style == "dashed"]
    assert sorted(dashed) == [("C", "G"), ("D", "G")]                       # C & D -.-> G
    assert graph.clusters["team"].label == "Team work" and graph.nodes["E"].parent == "team"
    assert graph.attrs["mermaid_extra"] == ["classDef hot fill:#f96"]


def test_mermaid_link_kinds():
    graph = mermaid.parse("graph LR\n a --- b\n b ==> c\n c --o d\n d --x e\n e <--> f\n f ~~~ g\n g -. note .-> h\n")
    kinds = {(e.source, e.target): (e.style, e.head, e.tail, e.label) for e in graph.edges}
    assert graph.direction == "LR"
    assert kinds[("a", "b")] == ("solid", "none", "none", "")
    assert kinds[("b", "c")] == ("thick", "arrow", "none", "")
    assert kinds[("c", "d")][1] == "circle" and kinds[("d", "e")][1] == "cross"
    assert kinds[("e", "f")][1:3] == ("arrow", "arrow")
    assert kinds[("f", "g")][0] == "invisible"
    assert kinds[("g", "h")] == ("dashed", "arrow", "none", "note")


def test_mermaid_markdown_fence_is_found():
    markdown = "# Notes\n\n```mermaid\ngraph TD\n x --> y\n```\n\ntext\n```mermaid\nsequenceDiagram\n a->>b: hi\n```\n"
    assert len(mermaid.fenced_blocks(markdown)) == 2
    assert text_format(markdown) == "mermaid"
    assert sorted(parse_text(markdown).nodes) == ["x", "y"]


def test_mermaid_sequence_class_er_state():
    sequence = mermaid.parse(SEQUENCE)
    assert [(m.source, m.target, m.style, m.head) for m in sequence.messages] == [
        ("A", "B", "solid", "arrow"), ("B", "A", "dashed", "arrow"), ("B", "A", "solid", "arrow"),
        ("A", "B", "solid", "cross"), ("A", "B", "solid", "open")]
    assert sequence.nodes["B"].shape == "actor" and sequence.nodes["A"].label == "Alice"
    assert [(f.kind, f.start, f.end, f.sections) for f in sequence.fragments] == [
        ("loop", 2, 2, []), ("alt", 3, 4, [(4, "not ok")])]
    assert sequence.notes[0].over == ["A", "B"]

    classes = mermaid.parse(CLASS)
    assert classes.nodes["Animal"].stereotype == "abstract" and classes.nodes["Animal"].members == ["+int age", "+isMammal() bool"]
    inherit = next(e for e in classes.edges if e.target == "Duck")
    assert inherit.tail == "triangle" and inherit.head == "none"
    has = next(e for e in classes.edges if e.target == "Leg")
    assert (has.tail, has.label, has.tail_label, has.head_label) == ("diamond", "has", "1", "many")

    er = mermaid.parse(ER)
    places = er.edges[0]
    assert (places.tail_label, places.head_label, places.label) == ("1", "0..*", "places")
    assert er.nodes["CUSTOMER"].members == ["string name PK"] and "LINE-ITEM" in er.nodes

    state = mermaid.parse(STATE)
    assert "Moving" in state.clusters and "Moving" not in state.nodes
    assert state.nodes["Slow"].parent == "Moving"
    push = next(e for e in state.edges if e.label == "push")
    assert push.attrs["lhead"] == "Moving" and state.nodes[push.target].shape == "start"


def test_dot_reader():
    graph = dot.parse(DOT)
    assert graph.directed and graph.direction == "LR" and graph.title == "Shop services"
    assert graph.nodes["web"].label == "Web\nfront" and graph.nodes["db"].label == "DB"
    assert graph.nodes["db"].shape == "cylinder" and graph.nodes["web"].shape == "rect"
    assert graph.clusters["back"].label == "Backend" and graph.nodes["api"].parent == "back"
    assert sorted((e.source, e.target) for e in graph.edges if e.source == "api") == [("api", "db"), ("api", "queue")]
    back = next(e for e in graph.edges if e.source == "queue")
    assert (back.head, back.tail, back.tail_label) == ("arrow", "triangle", "1")
    assert graph.nodes["rec"].label == "Order" and graph.nodes["rec"].members == ["+id", "+total()"]
    undirected = dot.parse("graph { a -- b; b -- c }")
    assert not undirected.directed and all(e.head == "none" for e in undirected.edges)


def test_plantuml_reader_kinds():
    sequence = plantuml.parse(PUML_SEQ)
    assert sequence.kind == "sequence" and sequence.title == "Login"
    assert sequence.nodes["WS"].label == "Web Server" and sequence.nodes["User"].shape == "actor"
    assert [(m.source, m.target, m.style) for m in sequence.messages] == [("User", "WS", "solid"), ("WS", "User", "dashed")]
    classes = plantuml.parse(PUML_CLASS)
    assert classes.kind == "class" and classes.nodes["Shape"].stereotype == "abstract"
    assert classes.nodes["Circle"].parent == "Shapes" and classes.nodes["Drawable"].stereotype == "interface"
    realise = next(e for e in classes.edges if e.target == "Drawable")
    assert realise.style == "dashed" and realise.head == "triangle"
    activity = plantuml.parse(PUML_ACTIVITY)
    assert activity.attrs["plantuml_kind"] == "activity"
    shapes = sorted(n.shape for n in activity.nodes.values())
    assert shapes.count("diamond") == 2 and "start" in shapes and "end" in shapes
    labels = {(activity.nodes[e.source].text, activity.nodes[e.target].text, e.label) for e in activity.edges}
    assert ("valid?", "Process", "yes") in labels and ("valid?", "Report error", "no") in labels
    assert ("Next", "more?", "") in labels                         # the loop back
    description = plantuml.parse("@startuml\n:User: --> (Login)\n[Web] ..> [DB] : uses\n@enduml")
    assert description.nodes["User"].shape == "actor" and description.nodes["Login"].shape == "ellipse"
    with pytest.raises(DiagramError, match="not supported"):
        plantuml.parse("@startmindmap\n* a\n@endmindmap")


# --------------------------------------------------------------------------- #
# draw.io: plain, compressed, pages, SVG / PNG exports
# --------------------------------------------------------------------------- #

def test_drawio_compressed_page_and_multi_page():
    model = ('<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
             '<mxCell id="a" value="Start &lt;b&gt;here&lt;/b&gt;" style="rounded=1;html=1;" vertex="1" parent="1">'
             '<mxGeometry x="10" y="10" width="120" height="40" as="geometry"/></mxCell>'
             '<mxCell id="b" value="Choice" style="rhombus;html=1;" vertex="1" parent="1">'
             '<mxGeometry x="10" y="100" width="80" height="80" as="geometry"/></mxCell>'
             '<mxCell id="e" value="go" style="endArrow=block;endFill=0;dashed=1;" edge="1" parent="1" source="a" target="b">'
             '<mxGeometry relative="1" as="geometry"/></mxCell></root></mxGraphModel>')
    compressed = drawio.compress_page(model)
    assert "<" not in compressed and drawio.decompress_page(compressed) == model
    document = (f'<mxfile host="test"><diagram id="p1" name="Flow">{compressed}</diagram>'
                f'<diagram id="p2" name="Second">{model}</diagram></mxfile>')
    pages = drawio.read_bytes(document.encode())
    assert [g.attrs["page"] for g in pages] == ["Flow", "Second"]
    for graph in pages:
        assert graph.nodes["a"].label == "Start here" and graph.nodes["a"].shape == "round"
        assert graph.nodes["b"].shape == "diamond" and graph.nodes["b"].geometry == (10.0, 100.0, 80.0, 80.0)
        edge = graph.edges[0]
        assert (edge.label, edge.style, edge.head) == ("go", "dashed", "triangle")


def test_drawio_containers_classes_object_wrappers_and_edge_labels():
    model = ('<mxfile><diagram name="P"><mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
             '<mxCell id="g" value="Backend" style="swimlane;" vertex="1" parent="1"><mxGeometry x="100" y="100" width="300" height="200" as="geometry"/></mxCell>'
             '<object id="s" label="Service" owner="x"><mxCell style="rounded=0;" vertex="1" parent="g"><mxGeometry x="20" y="40" width="80" height="40" as="geometry"/></mxCell></object>'
             '<mxCell id="c" value="User" style="swimlane;childLayout=stackLayout;" vertex="1" parent="1"><mxGeometry x="500" y="100" width="140" height="90" as="geometry"/></mxCell>'
             '<mxCell id="c1" value="+name: str" style="text;" vertex="1" parent="c"><mxGeometry y="26" width="140" height="26" as="geometry"/></mxCell>'
             '<mxCell id="c2" value="" style="line;" vertex="1" parent="c"><mxGeometry y="52" width="140" height="8" as="geometry"/></mxCell>'
             '<mxCell id="c3" value="+login()" style="text;" vertex="1" parent="c"><mxGeometry y="60" width="140" height="26" as="geometry"/></mxCell>'
             '<mxCell id="e" value="" style="endArrow=ERmany;startArrow=ERmandOne;" edge="1" parent="1" source="s" target="c"><mxGeometry relative="1" as="geometry"><Array as="points"><mxPoint x="300" y="50"/></Array></mxGeometry></mxCell>'
             '<mxCell id="el" value="uses" style="edgeLabel;" vertex="1" connectable="0" parent="e"><mxGeometry relative="1" as="geometry"/></mxCell>'
             '</root></mxGraphModel></diagram></mxfile>')
    graph = drawio.parse(model)
    assert graph.clusters["g"].label == "Backend" and graph.nodes["s"].parent == "g"
    assert graph.nodes["s"].label == "Service" and graph.nodes["s"].geometry == (120.0, 140.0, 80.0, 40.0)   # absolute
    assert graph.nodes["c"].members == ["+name: str", "+login()"]
    edge = graph.edges[0]
    assert (edge.label, edge.tail_label, edge.head_label, edge.points) == ("uses", "1", "*", [(300.0, 50.0)])
    assert graph.kind == "er" and graph.nodes["c"].shape == "entity"


def test_drawio_svg_and_png_exports(tmp_path):
    from PIL import Image
    from PIL.PngImagePlugin import PngInfo

    source = drawio.write(mermaid.parse(FLOW))
    svg = tmp_path / "flow.drawio.svg"
    escaped = source.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")
    svg.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" content="{escaped}"><rect/></svg>')
    # a plain-named SVG export is recognised by its content too
    plain_svg = tmp_path / "flow.svg"
    plain_svg.write_text(svg.read_text())
    for zipped, name in ((False, "flow.drawio.png"), (True, "flow.png")):
        info = PngInfo()
        info.add_text("mxfile", urllib.parse.quote(source), zip=zipped)
        Image.new("RGB", (4, 4), "white").save(tmp_path / name, pnginfo=info)
    expected = structure(mermaid.parse(FLOW))
    for path in (svg, plain_svg, tmp_path / "flow.drawio.png", tmp_path / "flow.png"):
        assert file_format(path) == "drawio", path.name
        fmt, graphs = read_file(path)
        assert structure(graphs[0]) == expected, path.name
    ordinary = tmp_path / "photo.png"
    Image.new("RGB", (4, 4), "red").save(ordinary)
    other_svg = tmp_path / "icon.svg"
    other_svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><circle r="3"/></svg>')
    assert file_format(ordinary) is None and file_format(other_svg) is None


def test_drawio_sequence_page_round_trip():
    graph = mermaid.parse(SEQUENCE)
    again = drawio.parse(drawio.write(graph))
    assert again.kind == "sequence"
    assert structure(again) == structure(graph)


# --------------------------------------------------------------------------- #
# Round trips and conversions
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("source", [FLOW, SEQUENCE, CLASS, ER, STATE])
@pytest.mark.parametrize("compressed", [False, True])
def test_mermaid_and_drawio_round_trips(source, compressed):
    graph = mermaid.parse(source)
    assert structure(mermaid.parse(mermaid.write(graph))) == structure(graph)
    from_drawio = drawio.parse(drawio.write(graph, compressed=compressed))
    assert structure(from_drawio) == structure(graph)
    assert set(from_drawio.nodes) == set(graph.nodes)                 # the ids survive draw.io


def test_dot_round_trip_keeps_everything():
    graph = dot.parse(DOT)
    again = dot.parse(dot.write(graph))
    assert structure(again) == structure(graph)
    assert set(again.clusters) == set(graph.clusters) and again.title == graph.title and again.direction == "LR"


@pytest.mark.parametrize("source", [PUML_SEQ, PUML_CLASS, PUML_ACTIVITY])
def test_plantuml_round_trips(source):
    graph = plantuml.parse(source)
    assert structure(plantuml.parse(plantuml.write(graph))) == structure(graph)


@pytest.mark.parametrize("target", ["mermaid", "plantuml", "dot", "drawio"])
@pytest.mark.parametrize("source", [FLOW, CLASS])
def test_conversions_keep_nodes_edges_and_labels(source, target):
    graph = mermaid.parse(source)
    converted = parse_text(write_text(graph, target), target)
    assert sorted(n.text for n in converted.nodes.values()) == sorted(n.text for n in graph.nodes.values())
    assert edges_by_text(converted) == edges_by_text(graph)
    if source is CLASS:
        assert {n.text: n.members for n in converted.nodes.values()} == {n.text: n.members for n in graph.nodes.values()}


def test_sequence_converts_to_every_syntax():
    graph = mermaid.parse(SEQUENCE)
    for target in ("mermaid", "plantuml", "drawio"):
        converted = parse_text(write_text(graph, target), target)
        assert [m.label for m in converted.messages] == [m.label for m in graph.messages], target
    as_dot = dot.parse(write_text(graph, "dot"))
    assert [e.label for e in as_dot.edges] == [f"{i}. {m.label}" for i, m in enumerate(graph.messages, 1)]


def test_json_graph_form():
    graph = graph_from_json({"kind": "flowchart", "direction": "lr", "nodes": [
        {"id": "a", "label": "Start", "shape": "stadium", "group": "g"}, {"id": "b", "shape": "nonsense"}],
        "edges": [{"from": "a", "to": "b", "label": "go", "arrow": "both"}, ["b", "c"]],
        "groups": [{"id": "g", "label": "Group"}]})
    assert graph.direction == "LR" and graph.nodes["b"].shape == "rect" and "c" in graph.nodes
    assert (graph.edges[0].head, graph.edges[0].tail) == ("arrow", "arrow")
    sequence = graph_from_json({"kind": "sequence", "participants": ["a", "b"],
                                "messages": [{"from": "a", "to": "b", "label": "hi"}, ["b", "a", "ok"]]})
    assert [m.label for m in sequence.messages] == ["hi", "ok"]
    for bad in ({"nodes": [{"label": "no id"}]}, {"edges": [{"from": "a"}]}, [], {"nodes": []}):
        with pytest.raises(DiagramError):
            graph_from_json(bad)


def test_format_defaults_and_aliases():
    assert normal_formats(None, "mermaid") == ["mermaid", "drawio", "svg", "png"]
    assert normal_formats(None, "json") == ["mermaid", "drawio", "svg", "png"]
    assert normal_formats(None, "drawio", from_file=True) == ["mermaid", "svg", "png"]
    assert normal_formats("puml, gv", "mermaid") == ["plantuml", "dot", "svg", "png"]
    with pytest.raises(DiagramError):
        normal_formats(["visio"])


# --------------------------------------------------------------------------- #
# Untrusted input
# --------------------------------------------------------------------------- #

def test_entities_and_bombs_are_refused():
    with pytest.raises(DiagramError, match="entity"):
        drawio.read_bytes(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><mxfile><diagram>&a;</diagram></mxfile>')
    bomb = zlib.compressobj(9, zlib.DEFLATED, -15)
    data = bomb.compress(b"A" * (20 * 1024 * 1024)) + bomb.flush()
    with pytest.raises(DiagramError, match="larger than"):
        drawio.decompress_page(base64.b64encode(data).decode())
    with pytest.raises(DiagramError):
        dot.parse("digraph { a -> ")
    with pytest.raises(DiagramError):
        parse_text("just some words")


def test_dot_extension_is_shared_with_word_templates(tmp_path):
    template = tmp_path / "letter.dot"
    template.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64)       # an OLE2 Word 97 template
    graph_file = tmp_path / "graph.dot"
    graph_file.write_text("digraph { a -> b }")
    assert file_format(template) is None and file_format(graph_file) == "dot"


# --------------------------------------------------------------------------- #
# Layout and drawing
# --------------------------------------------------------------------------- #

def random_graph(seed: int, nodes: int, edges: int, labelled: bool, clusters: bool) -> Graph:
    rng = random.Random(seed)
    graph = Graph(direction=rng.choice(["TB", "LR"]))
    for i in range(nodes):
        node = graph.node(f"n{i}", f"node {i}" + (" with a longer label" if i % 5 == 0 else ""),
                          rng.choice(["rect", "diamond", "ellipse", "round", "cylinder"]))
        if clusters and i % 3 == 0:
            from engine.formats.diagrams.model import Cluster

            graph.clusters.setdefault(f"c{i % 2}", Cluster(f"c{i % 2}", f"group {i % 2}"))
            node.parent = f"c{i % 2}"
    for _ in range(edges):
        a, b = rng.randrange(nodes), rng.randrange(nodes)
        graph.add_edge(Edge(f"n{a}", f"n{b}", f"e{a}{b}" if labelled and rng.random() < 0.4 else ""))
    return graph


def assert_clean(graph: Graph, layout) -> None:
    assert overlapping_nodes(layout) == []
    for route in layout.routes:
        if route.label_box:
            for node_id, box in layout.nodes.items():
                assert not route.label_box.overlaps(box), (route.label, node_id)
    for box in layout.nodes.values():
        assert box.x >= 0 and box.y >= 0 and box.x + box.w <= layout.width + 0.5 and box.y + box.h <= layout.height + 0.5


@pytest.mark.parametrize("source", [FLOW, CLASS, ER, STATE, DOT])
@pytest.mark.parametrize("orthogonal", [True, False])
def test_layout_has_no_overlaps_on_samples(source, orthogonal):
    graph = parse_text(source)
    layout = layout_graph(graph, orthogonal)
    assert_clean(graph, layout)
    assert len(layout.routes) == len(graph.edges)
    for cid in graph.clusters:
        box = layout.clusters[cid]
        for node in graph.nodes.values():
            if node.parent == cid:
                inner = layout.nodes[node.id]
                assert box.x <= inner.x and box.y <= inner.y and inner.x + inner.w <= box.x + box.w


@pytest.mark.parametrize("seed", range(8))
def test_layout_has_no_overlaps_on_random_graphs(seed):
    graph = random_graph(seed, 25 + seed * 5, 40 + seed * 8, labelled=seed % 2 == 0, clusters=seed % 3 == 0)
    assert_clean(graph, layout_graph(graph))


def test_layered_layout_reduces_crossings_and_flows_downward():
    graph = mermaid.parse("graph TD\n a --> c\n b --> d\n a --> d2\n c --> e\n d --> f\n")
    layout = layout_graph(graph)
    for edge in graph.edges:
        assert layout.nodes[edge.source].cy < layout.nodes[edge.target].cy
    lr = layout_graph(mermaid.parse("graph LR\n a --> b --> c\n"))
    assert lr.nodes["a"].cx < lr.nodes["b"].cx < lr.nodes["c"].cx


def test_sequence_layout_and_drawio_positions():
    layout = layout_graph(mermaid.parse(SEQUENCE))
    assert overlapping_nodes(layout) == [] and len(layout.lifelines) == 2 and len(layout.frames) == 2
    ys = [route.points[0][1] for route in layout.routes]
    assert ys == sorted(ys)
    positioned = drawio.parse(drawio.write(mermaid.parse(FLOW)))
    from_file = layout_graph(positioned)
    assert from_file.from_file and len(from_file.routes) == len(positioned.edges)


def test_svg_is_safe_and_themed_and_png_is_written(tmp_path):
    graph = mermaid.parse('graph TD\n a["<script>alert(1)</script> & co"] --> b\n')
    layout = layout_graph(graph)
    svg = to_svg(graph, layout)
    assert "<script" not in svg and "&lt;script&gt;" in svg and "href" not in svg
    assert "prefers-color-scheme: dark" in svg and "--gdg-bg" in svg and 'class="gdg"' in svg
    png = to_png(graph, layout, tmp_path / "a.png", "dark")
    from PIL import Image

    with Image.open(png) as image:
        assert image.size[0] > 50 and image.getpixel((1, 1)) == (0x1e, 0x1f, 0x22)


# --------------------------------------------------------------------------- #
# Real renderers (D21): Graphviz when installed
# --------------------------------------------------------------------------- #

needs_dot = pytest.mark.skipif(renderers.find_dot() is None, reason="Graphviz dot not installed")


@needs_dot
def test_dot_renders_a_dot_file_faithfully(tmp_path):
    written = renderers.render("dot", DOT, {"svg": tmp_path / "shop.svg", "png": tmp_path / "shop.png"})
    assert [p.name for p in written] == ["shop.svg", "shop.png"]
    svg = (tmp_path / "shop.svg").read_text()
    assert "<svg" in svg and "Backend" in svg and "Shop services" in svg
    assert (tmp_path / "shop.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    with pytest.raises(DiagramError):
        renderers.render("dot", "digraph { a -> }", {"svg": tmp_path / "bad.svg"})


@needs_dot
def test_dot_as_layout_engine_for_carlegids_drawing():
    graph = mermaid.parse(FLOW)
    layout = renderers.dot_layout(graph)
    assert set(layout.nodes) == set(graph.nodes) and len(layout.routes) == len(graph.edges)
    assert overlapping_nodes(layout) == []
    assert "team" in layout.clusters
    svg = to_svg(graph, layout)
    assert "--gdg-bg" in svg                                   # still CarlEgid's themed drawing


def test_missing_programs_fall_back_to_the_builtin_drawing(tmp_path, monkeypatch):
    from engine.core.settings import DiagramsSettings
    from engine.formats.diagrams.produce import produce

    monkeypatch.setattr(renderers, "find_dot", lambda settings=None: None)

    class Settings:
        diagrams = DiagramsSettings(layout_engine="graphviz")

    result = produce(dot.parse(DOT), tmp_path, "shop", ["dot", "svg", "png"], Settings(), "dot", DOT)
    assert result.drawn_by == "CarlEgid's layout" and "dot is not installed" in result.notes[0]
    assert [p.name for p in result.files] == ["shop.dot", "shop.svg", "shop.png"]
    again = produce(dot.parse(DOT), tmp_path, "shop", ["svg"], Settings(), "dot", DOT)
    assert [p.name for p in again.files] == ["shop_2.svg"]                     # never overwritten


def test_programs_are_found_in_the_tools_environment(tmp_path, monkeypatch):
    folder = tmp_path / "miniforge3" / "envs" / "carlegid_tools" / "bin"
    folder.mkdir(parents=True)
    program = folder / "dot"
    program.write_text("#!/bin/sh\n")
    program.chmod(0o755)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.delenv("CONDA_EXE", raising=False)
    assert renderers.find_executable("dot") == str(program)

    class Tools:
        extra_program_dirs = [str(tmp_path / "elsewhere")]

    class Settings:
        tools = Tools()

    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "mmdc").write_text("#!/bin/sh\n")
    (other / "mmdc").chmod(0o755)
    assert renderers.find_executable("mmdc", "", Settings()) == str(other / "mmdc")
    assert renderers.find_plantuml() is None or isinstance(renderers.find_plantuml(), list)
