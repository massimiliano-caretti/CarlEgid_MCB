"""Regression tests of the diagram defects found by the review of 2026-10-29."""

import pytest

from engine.formats.diagrams import drawio, mermaid, plantuml
from engine.formats.diagrams.formats import write_text
from engine.formats.diagrams.layout import layout_graph
from engine.formats.diagrams.model import MAX_CLUSTER_DEPTH, DiagramError
from engine.formats.diagrams.render import to_png


def _page(cells: str) -> str:
    return f'<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>{cells}</root></mxGraphModel>'


def test_drawio_lifeline_parent_cycle_ends():
    xml = _page('<mxCell id="L" value="a" style="shape=umlLifeline;" vertex="1" parent="1">'
                '<mxGeometry x="0" y="0" width="10" height="10" as="geometry"/></mxCell>'
                '<mxCell id="A" vertex="1" parent="B"/><mxCell id="B" vertex="1" parent="A"/>')
    graph = drawio.parse(xml)
    assert graph.kind == "sequence" and list(graph.nodes) == ["L"]


@pytest.mark.parametrize("x", ["nan", "inf", "1e12"])
def test_drawio_absurd_coordinates_are_not_positions(x, tmp_path):
    xml = _page('<mxCell id="a" value="A" vertex="1" parent="1"><mxGeometry x="0" y="0" width="40" height="40" '
                f'as="geometry"/></mxCell><mxCell id="b" value="B" vertex="1" parent="1"><mxGeometry x="{x}" y="0" '
                'width="40" height="40" as="geometry"/></mxCell><mxCell id="e" edge="1" source="a" target="b" '
                'style="dashed=1;" parent="1"><mxGeometry relative="1" as="geometry"/></mxCell>')
    graph = drawio.parse(xml)
    assert graph.nodes["b"].geometry is None
    to_png(graph, layout_graph(graph), tmp_path / "o.png")


def test_dashed_line_of_huge_length_is_drawn_solid():
    from engine.formats.diagrams.render import _dashed

    calls = []

    class Draw:
        def line(self, *args, **kwargs):
            calls.append(args)
    _dashed(Draw(), (0, 0), (1e9, 0), 1e-6, 1e-6, "#000", 1)
    assert len(calls) == 1


def _nested(depth: int) -> str:
    cells = []
    for i in range(depth):
        parent = "1" if i == 0 else f"c{i - 1}"
        cells.append(f'<mxCell id="c{i}" value="g{i}" style="container=1;" vertex="1" parent="{parent}">'
                     '<mxGeometry x="1" y="1" width="10" height="10" as="geometry"/></mxCell>')
    cells.append(f'<mxCell id="leaf" value="x" vertex="1" parent="c{depth - 1}">'
                 '<mxGeometry x="1" y="1" width="10" height="10" as="geometry"/></mxCell>')
    return _page("".join(cells))


@pytest.mark.parametrize("fmt", ["mermaid", "plantuml", "dot", "drawio"])
def test_too_deep_groups_are_refused_by_the_writers(fmt):
    graph = drawio.parse(_nested(MAX_CLUSTER_DEPTH + 5))
    with pytest.raises(DiagramError, match="nested too deep"):
        write_text(graph, fmt, None)
    assert write_text(drawio.parse(_nested(20)), fmt, None)


def test_too_deep_groups_are_refused_by_the_layered_layout():
    graph = drawio.parse(_nested(MAX_CLUSTER_DEPTH + 5))
    for node in graph.nodes.values():
        node.geometry = None
    with pytest.raises(DiagramError, match="nested too deep"):
        layout_graph(graph)


def test_mermaid_and_plantuml_notes_and_blocks_are_bounded(monkeypatch):
    from engine.formats.diagrams import model

    monkeypatch.setattr(model, "MAX_EDGES", 50)
    with pytest.raises(DiagramError, match="too many notes"):
        mermaid.parse("sequenceDiagram\n" + "loop\n" * 60 + "a->>b: x\n")
    with pytest.raises(DiagramError, match="too many notes"):
        plantuml.parse("@startuml\n" + "note over a: x\n" * 60 + "a -> b: x\n@enduml\n")


def test_many_self_loops_layout():
    src = "flowchart TB\n" + "a --> a\n" * 300 + "a --> b\n"
    graph = mermaid.parse(src)
    assert len(layout_graph(graph).routes) == 301
