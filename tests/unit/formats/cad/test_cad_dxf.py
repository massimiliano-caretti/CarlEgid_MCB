"""
I38: DXF drawings (engine/formats/cad/dxf/, dxf_write.py) through inspect_file / summarize_document / uploads and the
create_dxf tool; DWG is only detected (decision D19 on hold: "not supported yet, export it as DXF"). Every drawing
is written by hand in the tests.
"""

from __future__ import annotations

import asyncio
import json
import math

import pytest

from engine.formats.cad import cad_kind, dxf
from engine.formats.cad.dxf import DxfError, outline_check, parse_drawing, shapes_of
from engine.formats.cad.dxf_write import create, write_drawing
from tests.support.samples.cad_samples import write
from tests.unit.formats.cad.test_cad_kicad_gerber import make_context


def pairs(*items) -> str:
    """DXF text from (code, value) pairs."""
    return "".join(f"{code:>3}\n{value}\n" for code, value in items)


def entity(kind, *tags):
    return pairs((0, kind), *tags)


def section(name, body):
    return pairs((0, "SECTION"), (2, name)) + body + pairs((0, "ENDSEC"))


def sample_dxf() -> str:
    header = pairs((9, "$ACADVER"), (1, "AC1015"), (9, "$INSUNITS"), (70, 4),
                   (9, "$EXTMIN"), (10, 0), (20, 0), (30, 0), (9, "$EXTMAX"), (10, 100), (20, 50), (30, 0))
    tables = (pairs((0, "TABLE"), (2, "LAYER"), (70, 3))
              + entity("LAYER", (2, "0"), (70, 0), (62, 7), (6, "CONTINUOUS"))
              + entity("LAYER", (2, "CUT"), (70, 0), (62, 1), (6, "CONTINUOUS"))
              + entity("LAYER", (2, "ENGRAVE"), (70, 1), (62, -5), (6, "CONTINUOUS"))
              + pairs((0, "ENDTAB")))
    blocks = (entity("BLOCK", (8, "0"), (2, "HOLE"), (70, 0), (10, 0), (20, 0), (3, "HOLE"))
              + entity("CIRCLE", (8, "CUT"), (10, 0), (20, 0), (40, 2))
              + entity("ENDBLK", (8, "0")))
    entities = (
        # closed outline 100 x 50
        entity("LWPOLYLINE", (8, "CUT"), (90, 4), (70, 1), (10, 0), (20, 0), (10, 100), (20, 0), (10, 100), (20, 50),
               (10, 0), (20, 50))
        # an open chain: line + arc, the arc ends 0.5 short of the line's start
        + entity("LINE", (8, "CUT"), (10, 60), (20, 10), (30, 0), (11, 80), (21, 10), (31, 0))
        + entity("ARC", (8, "CUT"), (10, 70), (20, 10), (40, 10), (50, 0), (51, 177.1350))
        # two holes: a block reference with a 2 x 1 array, spacing 10
        + entity("INSERT", (8, "CUT"), (2, "HOLE"), (10, 20), (20, 25), (41, 1), (42, 1), (50, 0), (70, 2), (71, 1),
                 (44, 10), (45, 0))
        + entity("TEXT", (8, "ENGRAVE"), (10, 5), (20, 40), (40, 3), (1, "Lid %%c20"))
        + entity("MTEXT", (8, "ENGRAVE"), (10, 5), (20, 30), (40, 2.5), (1, "\\fArial|b0;Size \\U+00D8 4\\Pmm"))
        + entity("SPLINE", (8, "0"), (70, 8), (71, 2), (72, 6), (73, 3), (40, 0), (40, 0), (40, 0), (40, 1), (40, 1),
                 (40, 1), (10, 0), (20, 60), (10, 5), (20, 70), (10, 10), (20, 60))
        + entity("ELLIPSE", (8, "0"), (10, 50), (20, 80), (11, 10), (21, 0), (40, 0.5), (41, 0), (42, 2 * math.pi))
        + entity("POINT", (8, "0"), (10, 1), (20, 1))
        + entity("3DSOLID", (8, "0"), (1, "acis data"))
        + entity("LINE", (8, "0"), (67, 1), (10, 0), (20, 0), (11, 500), (21, 500))       # paper space
    )
    return (section("HEADER", header) + section("TABLES", tables) + section("BLOCKS", blocks)
            + section("ENTITIES", entities) + pairs((0, "EOF")))


@pytest.fixture
def dxf_file(tmp_path):
    return write(tmp_path / "lid.dxf", sample_dxf())


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def test_detection(tmp_path, dxf_file):
    assert dxf.detect(dxf_file) == "dxf" and cad_kind(dxf_file) == "dxf"
    binary = tmp_path / "b.dxf"
    binary.write_bytes(b"AutoCAD Binary DXF\r\n\x1a\x00" + b"\x00" * 20)
    assert dxf.detect(binary) == "dxf_binary"
    with pytest.raises(DxfError, match="binary DXF"):
        dxf.read_drawing(binary)


def test_header_layers_blocks_entities(dxf_file):
    drawing = dxf.read_drawing(dxf_file)
    assert drawing.version == "AutoCAD R2000 (AC1015)" and drawing.units == 4
    assert set(drawing.layers) == {"0", "CUT", "ENGRAVE"}
    assert drawing.layers["ENGRAVE"].off and drawing.layers["ENGRAVE"].frozen
    assert list(drawing.blocks) == ["HOLE"] and len(drawing.blocks["HOLE"].entities) == 1
    assert len(drawing.model_entities()) == 10 and len(drawing.paper_entities()) == 1


def test_description(dxf_file):
    text, shapes = dxf.describe_drawing(dxf.read_drawing(dxf_file))
    assert "Units: millimetres" in text
    assert "Extents (computed from the geometry): 100 x 85" in text            # outline + ellipse top at y = 85
    assert "1 in paper space" in text and "- CUT: 4 entities, colour 1" in text
    assert "- ENGRAVE: 2 entities, colour 5, off, frozen" in text
    assert "Blocks (1): HOLE (1 entities, 1 references)" in text
    assert "Lid Ø20" in text and "Size Ø 4 mm" in text
    assert "Counted but not drawn: 3DSOLID" in text and "ACIS" in text
    holes = [s for s in shapes if s.source == "CIRCLE"]
    assert sorted(round(min(x for x, _ in s.points)) for s in holes) == [18, 28]    # the array of two holes


def test_units_not_stated_is_said(tmp_path):
    text = sample_dxf().replace(pairs((9, "$INSUNITS"), (70, 4)), "")
    drawing = parse_drawing(text)
    assert drawing.units is None and "ask what one unit means" in drawing.units_text()


def test_spline_ellipse_bulge_geometry():
    spline = parse_drawing(section("ENTITIES", entity(
        "SPLINE", (70, 8), (71, 2), (40, 0), (40, 0), (40, 0), (40, 1), (40, 1), (40, 1), (10, 0), (20, 0), (10, 5),
        (20, 10), (10, 10), (20, 0))) + pairs((0, "EOF")))
    points = shapes_of(spline)[0].points
    assert points[0] == pytest.approx((0, 0)) and points[-1] == pytest.approx((10, 0))
    assert max(y for _, y in points) == pytest.approx(5)                       # quadratic Bezier apex
    semicircle = dxf.bulge_points((0, 0), (10, 0), 1.0)
    assert min(y for _, y in semicircle) == pytest.approx(-5, abs=0.05)         # bulge 1 = half circle, to the right
    ellipse = parse_drawing(section("ENTITIES", entity("ELLIPSE", (10, 0), (20, 0), (11, 10), (21, 0), (40, 0.5),
                                                       (41, 0), (42, 2 * math.pi))) + pairs((0, "EOF")))
    box = dxf.extents(shapes_of(ellipse))
    assert box.size == pytest.approx((20, 10), abs=0.05)


def test_mirrored_ocs_arc():
    arc = parse_drawing(section("ENTITIES", entity("CIRCLE", (10, 10), (20, 0), (40, 1), (230, -1)))
                        + pairs((0, "EOF")))
    box = dxf.extents(shapes_of(arc))
    assert (box.xmin, box.xmax) == pytest.approx((-11, -9), abs=1e-3)


def test_broken_files(tmp_path):
    with pytest.raises(DxfError, match="expected a group code"):
        parse_drawing("hello\nworld\nthis is text\n")
    with pytest.raises(DxfError, match="no SECTION"):
        parse_drawing(pairs((999, "comment")))
    truncated = parse_drawing(sample_dxf().rsplit("  0\nEOF", 1)[0])
    assert any("truncated" in p for p in truncated.problems)
    with pytest.raises(DxfError, match="read limit"):
        dxf.read_drawing(write(tmp_path / "big.dxf", sample_dxf()), max_bytes=100)


def test_block_recursion_is_bounded():
    blocks = (entity("BLOCK", (2, "A"), (10, 0), (20, 0)) + entity("INSERT", (2, "A"), (10, 1), (20, 0))
              + entity("LINE", (10, 0), (20, 0), (11, 1), (21, 0)) + entity("ENDBLK"))
    drawing = parse_drawing(section("BLOCKS", blocks) + section("ENTITIES", entity("INSERT", (2, "A"), (10, 0), (20, 0)))
                            + pairs((0, "EOF")))
    shapes = shapes_of(drawing)
    assert len(shapes) == dxf.MAX_INSERT_DEPTH                     # one line per nesting level, then it stops


# --------------------------------------------------------------------------- #
# Outline check
# --------------------------------------------------------------------------- #

def test_outline_check_on_the_sample(dxf_file):
    drawing = dxf.read_drawing(dxf_file)
    report = outline_check(shapes_of(drawing), ["CUT"])
    assert report.closed == 3 and report.open_chains == 1 and len(report.loose_ends) == 2
    assert report.smallest_gap == pytest.approx(0.5, abs=0.01) and not report.ok
    assert "Smallest gap between two loose ends: 0.5" in report.text("mm")


def test_outline_check_branches_duplicates_and_closed_chains():
    square = [entity("LINE", (8, "C"), (10, a[0]), (20, a[1]), (11, b[0]), (21, b[1]))
              for a, b in (((0, 0), (10, 0)), ((10, 0), (10, 10)), ((10, 10), (0, 10)), ((0, 10), (0, 0)))]
    drawing = parse_drawing(section("ENTITIES", "".join(square)) + pairs((0, "EOF")))
    report = outline_check(shapes_of(drawing))
    assert report.ok and report.closed == 1 and report.open_chains == 0
    extra = square + [square[0], entity("LINE", (8, "C"), (10, 5), (20, 0), (11, 5), (21, -5))]
    report = outline_check(shapes_of(parse_drawing(section("ENTITIES", "".join(extra)) + pairs((0, "EOF")))))
    assert report.duplicates == 1 and report.open_chains == 1
    assert "cut twice" in report.text()


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

SPEC = {"units": "mm", "layers": {"CUT": {"color": 1}, "ENGRAVE": {"color": 5}}, "entities": [
    {"type": "rectangle", "corner": [0, 0], "size": [80, 40], "layer": "CUT"},
    {"type": "circle", "center": [20, 20], "radius": 4, "layer": "CUT"},
    {"type": "polyline", "points": [[50, 10], [70, 10], [70, 30]], "closed": True, "bulges": [0, 0.4142, 0],
     "layer": "CUT"},
    {"type": "arc", "center": [40, 30], "radius": 5, "start_angle": 0, "end_angle": 180, "layer": "ENGRAVE"},
    {"type": "line", "start": [35, 30], "end": [45, 30], "layer": "ENGRAVE"},
    {"type": "text", "at": [5, 5], "height": 3, "text": "Box Ø4", "layer": "ENGRAVE"},
]}


@pytest.mark.parametrize("version", ["R12", "R2000"])
def test_write_and_read_back(version):
    written = create(dict(SPEC, version=version))
    drawing = parse_drawing(written.text)
    assert drawing.header_value("$ACADVER") == ("AC1009" if version == "R12" else "AC1015")
    types = sorted(e.type for e in drawing.model_entities())
    polyline = "POLYLINE" if version == "R12" else "LWPOLYLINE"
    assert types == sorted(["ARC", "CIRCLE", "LINE", polyline, polyline, "TEXT"])
    assert {"CUT", "ENGRAVE", "0"} <= set(drawing.layers) and drawing.layers["CUT"].colour == 1
    assert written.report.ok and written.report.closed == 4                   # 3 cut outlines + the D on ENGRAVE
    assert "\\U+00D8" in written.text and written.text.isascii()
    box = dxf.extents(shapes_of(drawing))
    assert box.size == pytest.approx((80, 40), abs=1e-6)
    if version == "R2000":
        assert drawing.units == 4 and "$HANDSEED" in drawing.header and "OBJECTS" in written.text
        body = written.text.split("ENDSEC", 1)[1]                              # after the header ($HANDSEED)
        handles = [value for code, value in dxf.read_pairs(body.split("\n", 1)[1]) if code in (5, 105)]
        assert len(handles) == len(set(handles))                                # every handle unique
        seed = int(drawing.header_value("$HANDSEED"), 16)
        assert seed > max(int(h, 16) for h in handles)
    else:
        assert "R12 has no unit field" in written.warnings[0]


def test_write_only_cut_layers_checked_and_require_closed():
    spec = dict(SPEC, entities=SPEC["entities"] + [{"type": "line", "start": [0, 50], "end": [10, 50], "layer": "CUT"}])
    written = create(dict(spec, check_layers=["CUT"]))
    assert written.report.open_chains == 1 and written.report.layers == ["CUT"]
    with pytest.raises(DxfError, match="require_closed"):
        create(dict(spec, require_closed=True))


@pytest.mark.parametrize("entity_spec, message", [
    ({"type": "circle", "center": [0, 0], "radius": -1}, "radius must be positive"),
    ({"type": "line", "start": [0, 0]}, "end must be"),
    ({"type": "spline"}, "unknown type"),
    ({"type": "line", "start": [0, "x"], "end": [1, 1]}, "not a number"),
    ({"type": "line", "start": [0, float("inf")], "end": [1, 1]}, "out of range"),
    ({"type": "line", "start": [0, 0], "end": [1, 1], "layer": "a/b"}, "invalid layer name"),
])
def test_write_validation(entity_spec, message):
    with pytest.raises(DxfError, match=message):
        write_drawing({"entities": [entity_spec]})


# --------------------------------------------------------------------------- #
# DWG: detected only
# --------------------------------------------------------------------------- #

def test_dwg_is_detected_and_answered_clearly(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool

    path = tmp_path / "plan.dwg"
    path.write_bytes(b"AC1032" + b"\x00" * 100)
    assert dxf.detect(path) == "dwg" and dxf.dwg_version(path) == "AutoCAD 2018 (AC1032)"
    with pytest.raises(DxfError, match="not supported yet"):
        dxf.read_drawing(path)
    result = asyncio.run(InspectFileTool().run({"path": str(path)}, make_context(services)))
    assert not result.ok and "AutoCAD 2018" in result.output and "export it as DXF" in result.output.replace(
        "Export it as DXF", "export it as DXF")
    assert "not supported yet" in dxf.short_description(path)


# --------------------------------------------------------------------------- #
# Through the tools
# --------------------------------------------------------------------------- #

def test_inspect_file_and_summarize_document(services, dxf_file):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    context = make_context(services)
    result = asyncio.run(InspectFileTool().run({"path": str(dxf_file)}, context))
    assert result.ok and "Outline check (laser/CNC)" in result.output
    assert [f.suffix for f in result.files] == [".png", ".svg"]
    svg = result.files[1].read_text()
    assert svg.startswith("<svg") and "<polygon" in svg and "Lid Ø20" not in svg     # ENGRAVE is off: not drawn
    summary = asyncio.run(SummarizeDocumentTool().run({"path": str(dxf_file)}, context))
    assert summary.ok and "Blocks (1): HOLE" in summary.output


def test_upload_description(services, dxf_file):
    from engine.api.routes.files.files import describe_cad_upload

    conversation = services.conversations.create_conversation(model="m")
    info = services.files.save_bytes(conversation["id"], "lid.dxf", dxf_file.read_bytes(), origin="upload")
    described = asyncio.run(describe_cad_upload(services, info))
    assert described.get("description") == "DXF drawing (AutoCAD R2000 (AC1015)): 10 entities, 3 layers, 100 x 85 millimetres"
    dwg = services.files.save_bytes(conversation["id"], "plan.dwg", b"AC1027" + b"\x00" * 50, origin="upload")
    assert "export it as DXF" in asyncio.run(describe_cad_upload(services, dwg)).get("description")


def test_create_dxf_tool(services):
    from engine.tools.formats.cad import CreateDxfTool

    context = make_context(services)
    result = asyncio.run(CreateDxfTool().run(dict(SPEC, filename="box", check_layers=["CUT"]), context))
    assert result.ok, result.output
    assert [f.name for f in result.files] == ["box.dxf", "box_preview.png", "box_preview.svg"]
    assert "DXF R12 written" in result.output and "OK, every outline is closed" in result.output
    assert b"\r\n" in result.files[0].read_bytes()
    again = asyncio.run(CreateDxfTool().run(dict(SPEC, filename="box"), context))
    assert again.files[0].name == "box_2.dxf"
    refused = asyncio.run(CreateDxfTool().run({"entities": [{"type": "line", "start": [0, 0], "end": [5, 0]}],
                                               "require_closed": True}, context))
    assert not refused.ok and "nothing written" in refused.output


def test_registered_with_the_document_policy(services):
    tool = services.tools.get("create_dxf")
    assert tool is not None and tool.group == "documents"
    assert services.permissions.policy_for("create_dxf") == services.permissions.policy_for("create_document") == "auto"


DXF_TOOLS = {"create_dxf"}


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?",
                                  "summarize this pdf report", "open my KiCad project", "laser pointer for my cat"])
@pytest.mark.parametrize("coding", [False, True])
def test_unrelated_turns_send_byte_identical_tools(text, coding):
    from engine.agents.tool_choice.tool_selector import CORE_TOOLS
    from engine.tools.framework.registry import ToolRegistry, default_tools
    from tests.unit.formats.fritzing.test_fritzing_write import selected

    assert not DXF_TOOLS & set(CORE_TOOLS)
    with_tools = selected(ToolRegistry(), text, "c1", coding)
    without = selected(ToolRegistry([t for t in default_tools() if t.name not in DXF_TOOLS]), text, "c1", coding)
    assert not DXF_TOOLS & {t.name for t in with_tools}
    assert json.dumps([t.schema() for t in with_tools]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["open lid.dxf", "convert my DWG", "draw a box for laser cutting",
                                  "file per il taglio laser", "découpe laser d'une boîte", "export for my CNC",
                                  "a plate in AutoCAD format"])
def test_dxf_requests_get_the_tools(text):
    from engine.tools.framework.registry import ToolRegistry
    from tests.unit.formats.fritzing.test_fritzing_write import selected

    names = {t.name for t in selected(ToolRegistry(), text)}
    assert DXF_TOOLS | {"inspect_file"} <= names


def test_chat_turn_where_the_model_draws_a_part(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("inspect_file"), services.tools.get("create_dxf")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("create_dxf", filename="plate", units="mm", entities=[
                            {"type": "rectangle", "corner": [0, 0], "size": [60, 30], "layer": "CUT"},
                            {"type": "line", "start": [10, 10], "end": [20, 10], "layer": "CUT"}]),
                        {"message": {"content": "Written; one cut line is open, see the check."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                               language="en", message="Draw a 60x30 plate for laser cutting")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first

    conversation, events = asyncio.run(scenario())
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert "1 closed contours, 1 open chains" in tool_messages[0]["content"]
    names = {a.get("name") for m in services.conversations.list_messages(conversation["id"])
             for a in (m.get("attachments") or [])}
    assert {"plate.dxf", "plate_preview.png"} <= names
