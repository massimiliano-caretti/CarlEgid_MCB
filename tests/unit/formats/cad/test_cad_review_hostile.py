"""
CAD readers, writers and plots against hostile or odd input (code review): each case crashed (OverflowError on
"inf", a lone surrogate), hung (a 1e300-degree arc, a billion-sided aperture, dimension blocks of dimensions) or
wrote a broken / dangerous file ("inf" into a KiCad file, a formula into a BOM).
"""

from __future__ import annotations

import time

import pytest

from engine.formats.cad import dxf, gerber, kicad
from engine.formats.cad.render import Plot
from engine.formats.cad.sexpr import SexprError, finite_numbers, number, parse, quote
from tests.support.samples.cad_samples import blink_schematic, write
from tests.unit.formats.cad.test_cad_dxf import entity, pairs, section


def test_sexpr_numbers_are_finite_and_strings_round_trip():
    assert finite_numbers(["1", "2.5", "inf", "3"]) == [1.0, 2.5]
    assert finite_numbers(["nan"]) == []
    with pytest.raises(SexprError):
        number(float("inf"))
    text = "a\r\nb \"c\" \\ d"
    assert parse(f"(x {quote(text)})").items[1].text == text


def test_kicad_schematic_with_infinite_numbers_is_read(tmp_path):
    text = blink_schematic().replace("(version 20231120)", "(version inf)", 1).replace("(unit 1)", "(unit inf)", 1)
    text = text.replace("(at ", "(at inf ", 1)
    path = write(tmp_path / "inf.kicad_sch", text)
    doc = kicad.load(path)
    sch = kicad.read_schematic(doc)
    kicad.schematic_nets(sch)
    assert doc.version == 0 and sch.components


def test_kicad5_arc_of_an_absurd_angle_is_one_turn():
    node = parse("(fp_arc (start 0 0) (end 10 0) (angle 1e300) (layer Edge.Cuts))")
    started = time.monotonic()
    points = kicad._shape_points(node)
    assert time.monotonic() - started < 1 and len(points) == 49


def test_gerber_hostile_apertures_and_coordinates(tmp_path):
    text = ("%FSLAX46Y46*%\n%MOMM*%\n%ADD10P,1X1000000000*%\n%ADD11C,inf*%\n%ADD12C,0.5*%\n"
            "D10*\nX0Y0D03*\nD11*\nX1000000Y0D03*\nD12*\nX" + "9" * 400 + "Y0D02*\nX0Y1000000D01*\nM02*\n")
    path = write(tmp_path / "hostile.gbr", text)
    started = time.monotonic()
    layer = gerber.read_gerber(path)
    gerber.render_set([layer], [], tmp_path / "out.png")
    assert time.monotonic() - started < 10
    assert layer.apertures["D11"].params == [] and layer.flashes == 2


def test_excellon_malformed_numbers_do_not_break_the_set(tmp_path):
    drill = write(tmp_path / "bad.drl", "M48\nMETRIC,TZ\nT1C1.2.3\nT2C0.8\n%\nT2\nX1.2.3Y4\nX5Y6\nM30\n")
    other = write(tmp_path / "ok.gbr", "%FSLAX46Y46*%\n%MOMM*%\n%ADD10C,0.5*%\nD10*\nX0Y0D03*\nM02*\n")
    text, layers, drills = gerber.describe_set([drill, other])
    assert len(layers) == 1 and len(drills) == 1 and drills[0].holes


def test_dxf_infinite_values_and_degenerate_splines_are_read():
    body = (entity("LINE", (8, "0"), (10, "inf"), (20, 0), (11, 5), (21, "nan"))
            + entity("CIRCLE", (8, "0"), (10, 0), (20, 0), (40, "1e999"))
            + entity("ELLIPSE", (8, "0"), (10, 0), (20, 0), (11, 5), (21, 0), (40, 0.5), (41, "inf"), (42, "nan"))
            + entity("LWPOLYLINE", (8, "0"), (90, 2), (10, "abc"), (20, 1), (10, 3), (20, 4), (42, "x"))
            + entity("SPLINE", (8, "0"), (71, 0), (10, 0), (20, 0), (10, 1), (20, 1), (40, 0), (40, 1))
            + entity("TEXT", (8, "0"), (10, 0), (20, 0), (40, 1), (1, "bad \\U+D800 surrogate \x01")))
    drawing = dxf.parse_drawing(section("HEADER", "") + section("ENTITIES", body) + pairs((0, "EOF")))
    text, shapes = dxf.describe_drawing(drawing)
    assert shapes and "Extents" in text


def test_dxf_svg_of_a_lone_surrogate_and_control_codes(tmp_path):
    body = entity("TEXT", (8, "0"), (10, 0), (20, 0), (40, 1), (1, "x \\U+D800 y \x01"))
    drawing = dxf.parse_drawing(section("HEADER", "") + section("ENTITIES", body) + pairs((0, "EOF")))
    shapes = dxf.shapes_of(drawing)
    target = dxf.render_svg(drawing, shapes, tmp_path / "t.svg")
    assert "�" in target.read_text(encoding="utf-8") and "\x01" not in target.read_text(encoding="utf-8")


def test_dxf_dimension_blocks_of_dimensions_are_bounded():
    blocks = entity("BLOCK", (2, "B0"), (10, 0), (20, 0)) + entity("LINE", (8, "0"), (10, 0), (20, 0), (11, 1), (21, 1)) \
        + pairs((0, "ENDBLK"))
    for level in range(1, 8):
        blocks += entity("BLOCK", (2, f"B{level}"), (10, 0), (20, 0))
        blocks += "".join(entity("DIMENSION", (8, "0"), (2, f"B{level - 1}")) for _ in range(30))
        blocks += pairs((0, "ENDBLK"))
    body = entity("DIMENSION", (8, "0"), (2, "B7"))
    drawing = dxf.parse_drawing(section("HEADER", "") + section("BLOCKS", blocks) + section("ENTITIES", body)
                                + pairs((0, "EOF")))
    started = time.monotonic()
    shapes = dxf.shapes_of(drawing)
    assert time.monotonic() - started < 20 and len(shapes) <= dxf.MAX_COPIES
    assert any("too many shapes" in problem for problem in drawing.problems)


def test_plot_clamps_absurd_coordinates_and_widths(tmp_path):
    plot = Plot((0.0, 0.0, 10.0, 10.0), 400, "t", "c")
    plot.line([(0, 0), (1e300, float("nan"))], "red", world_width=1e300)
    plot.circle(5, 5, 1e300, fill="blue")
    plot.save(tmp_path / "p.png")
    assert plot.length(float("inf")) == 2 * max(plot.width, plot.height)


def test_kicad_writer_refuses_infinite_positions_and_neutralises_formulas():
    from engine.formats.cad.kicad import KicadError
    from engine.formats.cad.kicad_write import _csv_cell, _pair

    with pytest.raises(KicadError):
        _pair(["inf", 0], "to")
    with pytest.raises(KicadError):
        _pair([1e9, 0], "to")
    assert _csv_cell("=HYPERLINK(\"x\")") == "'=HYPERLINK(\"x\")" and _csv_cell("+5V") == "+5V"
    assert _csv_cell("-2+3+cmd|' /C calc'!A0").startswith("'") and _csv_cell("10k") == "10k"


def test_dxf_writer_escapes_without_five_digit_codes():
    from engine.formats.cad.dxf_write import _ansi

    assert _ansi("é😀\n") == "\\U+00E9? "

