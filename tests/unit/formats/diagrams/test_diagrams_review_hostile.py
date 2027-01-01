"""
Diagram readers, layout and drawing against hostile or very large input (code review): each case was quadratic,
backtracked, recursed without bound, wrote broken output or reached the user's files.

  - Mermaid: ```mermaid fences found in one pass, very long lines skipped (the line regexes backtrack on them);
  - draw.io: page count and inflated-size budget, edges to containers and unconnected edges in linear time;
  - DOT: subgraph nesting bounded, kept attributes written back only under a valid name;
  - PlantUML: very long lines skipped, run with its SANDBOX security profile (also through a wrapper script);
  - sequence layout and writers: notes and blocks indexed once; the PNG bounded by max_px; XML-safe text;
  - the JSON form: message numbers that are not numbers give a DiagramError.
"""

from __future__ import annotations

import base64
import time
import zlib
from pathlib import Path

import pytest

from engine.formats.diagrams import dot, drawio, mermaid, plantuml
from engine.formats.diagrams.model import DiagramError, Fragment, Graph, Message, Note, graph_from_json


def test_mermaid_fences_match_the_markdown_rules():
    text = ("intro\n```mermaid\ngraph TD\nA-->B\n```\ntext\n~~~mermaid title\nsequenceDiagram\n~~~\n"
            "````mermaid\nX\n```\nstill inside\n````\n```mermaid\nnever closed\n")
    assert mermaid.fenced_blocks(text) == ["graph TD\nA-->B\n", "sequenceDiagram\n", "X\n```\nstill inside\n"]
    assert mermaid.fenced_blocks("```mermaid\n```\n") == [""]


def test_many_unclosed_mermaid_fences_are_scanned_once():
    text = "```mermaid\nA\n" * 100_000
    started = time.monotonic()
    assert mermaid.fenced_blocks(text) == []
    assert time.monotonic() - started < 5


def test_mermaid_very_long_line_is_skipped_quickly():
    line = "A->" * 200_000                                           # a sequence line with no colon: backtracking
    started = time.monotonic()
    graph = mermaid.parse("sequenceDiagram\nAlice->>Bob: hi\n" + line + "\n")
    assert time.monotonic() - started < 5
    assert len(graph.messages) == 1 and any("longer than" in w for w in graph.warnings)


def _compressed(xml: str) -> str:
    return base64.b64encode(zlib.compress(xml.encode(), 9)[2:-4]).decode()


def test_drawio_page_count_and_inflated_size_are_bounded(monkeypatch):
    many = "<mxfile>" + "".join(f'<diagram name="p{n}"><mxGraphModel><root/></mxGraphModel></diagram>'
                                for n in range(drawio.MAX_PAGES + 1)) + "</mxfile>"
    with pytest.raises(DiagramError, match="too many pages"):
        drawio.read_bytes(many.encode())
    monkeypatch.setattr(drawio, "MAX_INFLATED_BYTES", 10_000)
    page = _compressed('<mxGraphModel><root><mxCell id="0"/>' + " " * 6000 + "</root></mxGraphModel>")
    bomb = "<mxfile>" + f'<diagram name="a">{page}</diagram><diagram name="b">{page}</diagram>' + "</mxfile>"
    with pytest.raises(DiagramError, match="expand beyond"):
        drawio.read_bytes(bomb.encode())


def test_drawio_edges_to_containers_and_unconnected_edges():
    cells = ['<mxCell id="0"/>', '<mxCell id="1" parent="0"/>',
             '<mxCell id="box" value="Box" style="container=1" vertex="1" parent="1"><mxGeometry width="200" height="200" as="geometry"/></mxCell>',
             '<mxCell id="in1" value="In" vertex="1" parent="box"><mxGeometry x="10" y="10" width="40" height="20" as="geometry"/></mxCell>',
             '<mxCell id="out" value="Out" vertex="1" parent="1"><mxGeometry x="300" width="40" height="20" as="geometry"/></mxCell>',
             '<mxCell id="e1" edge="1" parent="1" source="out" target="box"><mxGeometry relative="1" as="geometry"/></mxCell>']
    cells += [f'<mxCell id="x{n}" edge="1" parent="1" source="out"><mxGeometry relative="1" as="geometry"/></mxCell>'
              for n in range(3000)]
    graph = drawio.parse("<mxGraphModel><root>" + "".join(cells) + "</root></mxGraphModel>")
    assert [(e.source, e.target) for e in graph.edges] == [("out", "in1")]
    assert len(graph.warnings) == 1 and graph.warnings[0].startswith("3000 draw.io edge(s)")


def test_drawio_writer_drops_xml_forbidden_characters():
    graph = graph_from_json({"nodes": [{"id": "a", "label": "bad\x01label"}, "b"], "edges": [["a", "b", "x\x02"]]})
    text = drawio.write(graph)
    assert drawio.read_bytes(text.encode())[0].nodes["a"].label == "badlabel"


def test_dot_nesting_is_bounded_and_attribute_names_are_checked():
    deep = "digraph G {" + "subgraph {" * (dot.MAX_NESTING + 5) + "a" + "}" * (dot.MAX_NESTING + 5) + "}"
    with pytest.raises(DiagramError, match="nested"):
        dot.parse(deep)
    graph = dot.parse('digraph G { a ["evil] ; b -> c [x"="1", color=red] }')
    text = dot.write(graph)
    assert "evil" not in text and "color=red" in text
    dot.parse(text)                                                   # what is written reads back


def test_plantuml_long_lines_skipped_and_lanes_reused():
    long_line = "if (" + ")" * 100_000
    started = time.monotonic()
    graph = plantuml.parse("@startuml\nstart\n" + long_line + "\n|Lane|\n:a;\n|Lane|\n:b;\nstop\n@enduml\n")
    assert time.monotonic() - started < 5
    assert len(graph.clusters) == 1 and any("longer than" in w for w in graph.warnings)


def test_plantuml_runs_with_its_sandbox_profile(tmp_path, monkeypatch):
    from engine.formats.diagrams import renderers

    seen = {}

    def fake_run(command, work, readable, extra_env=None):
        seen["env"] = extra_env
        (Path(work) / "in.svg").write_text("<svg/>")
        return ""

    monkeypatch.setattr(renderers, "find_plantuml", lambda settings=None: ["plantuml"])
    monkeypatch.setattr(renderers, "_run", fake_run)
    renderers.render("plantuml", "@startuml\na -> b\n@enduml\n", {"svg": tmp_path / "out.svg"})
    assert seen["env"] == {"PLANTUML_SECURITY_PROFILE": "SANDBOX"}


def _long_sequence(messages: int, notes: int) -> Graph:
    graph = Graph(kind="sequence")
    graph.node("a")
    graph.node("b")
    graph.messages = [Message("a", "b", "m") for _ in range(messages)]
    graph.notes = [Note("n", ["a"], index % messages) for index in range(notes)]
    graph.fragments = [Fragment("loop", "x", index, index) for index in range(0, messages, 2)]
    return graph


def test_sequence_layout_and_writers_index_notes_and_blocks_once():
    from engine.formats.diagrams.layout import sequence

    graph = _long_sequence(3000, 3000)
    started = time.monotonic()
    layout = sequence(graph)
    mermaid_text = mermaid.write(graph)
    plantuml_text = plantuml.write(graph)
    assert time.monotonic() - started < 10
    assert len(layout.notes) == 3000 and len(layout.frames) == 1500
    assert mermaid_text.count("\n    loop x") == 1500 and plantuml_text.count("\nend\n") >= 1500


def test_png_is_bounded_by_max_px(tmp_path):
    from PIL import Image

    from engine.formats.diagrams.layout import grid
    from engine.formats.diagrams.render import to_png

    graph = graph_from_json({"nodes": [f"n{i}" for i in range(4000)], "edges": []})
    layout = grid(graph)
    layout.width *= 50                                                # a drawing far wider than max_px / 0.25
    target = to_png(graph, layout, tmp_path / "big.png", max_px=800)
    with Image.open(target) as image:
        assert max(image.size) <= 801


def test_json_message_numbers_must_be_numbers():
    with pytest.raises(DiagramError, match="after"):
        graph_from_json({"kind": "sequence", "messages": [["a", "b"]], "notes": [{"text": "x", "after": "later"}]})
