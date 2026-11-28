"""Regression tests of the CAD defects found by the review of 2026-10-29."""

from __future__ import annotations

import pytest

from engine.formats.cad import dxf, gerber, kicad


@pytest.mark.parametrize("name, text", [
    ("a.kicad_pcb", '(kicad_pcb (version 20240108) (gr_poly (pts (xy 1)) (layer "Edge.Cuts")))'),
    ("b.kicad_pcb", '(kicad_pcb (version 20240108) (footprint "x" (at 0 0) (fp_poly (pts (xy)) (layer "Edge.Cuts"))))'),
    ("c.kicad_sch", '(kicad_sch (version 20231120) (wire (pts (xy 1e306 0) (xy 0 0))))'),
    ("d.kicad_sch", '(kicad_sch (version 20231120) (lib_symbols (symbol "R" (symbol "R_' + "9" * 5000 + '_1"))))'),
])
def test_malformed_kicad_files_raise_kicad_error_at_most(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text)
    try:
        assert kicad.describe(kicad.load(path))
    except kicad.KicadError:
        pass


def test_kicad_project_with_lists_for_tables(tmp_path):
    path = tmp_path / "p.kicad_pro"
    path.write_text('{"meta": [1], "net_settings": [2], "board": {"design_settings": [3]}, "text_variables": [4]}')
    assert "KiCad project" in kicad.describe(kicad.load(path))[0]


def test_kicad_nickname_stays_in_the_kicad_folders(tmp_path):
    from engine.formats.cad.kicad_lib import SymbolSources

    inside, outside = tmp_path / "symbols", tmp_path / "secret"
    inside.mkdir()
    outside.mkdir()
    (outside / "x.kicad_sym").write_text("(kicad_symbol_lib (version 20231120))")
    sources = SymbolSources(kicad_dirs=[inside])
    assert sources.kicad_library("../secret/x") is None


def test_gerber_arc_with_huge_offsets_is_a_gerber_error(tmp_path):
    path = tmp_path / "b.gbr"
    path.write_text("%FSLAX24Y24*%\n%MOMM*%\n%ADD10C,0.1*%\nD10*\nX0Y0D02*\nG75*\nG03X100Y0I" + "9" * 400
                    + "J0D01*\nM02*\n")
    with pytest.raises(gerber.GerberError):
        gerber.read_gerber(path)


def test_gerber_inch_polygon_keeps_its_vertex_count(tmp_path):
    from engine.formats.cad.render import Plot

    path = tmp_path / "a.gbr"
    path.write_text("%FSLAX24Y24*%\n%MOIN*%\n%ADD10P,0.0500X6X30*%\nD10*\nX10000Y10000D03*\nM02*\n")
    layer = gerber.read_gerber(path)
    assert "D10 polygon 1.27 mm" in gerber.describe_gerber(layer)
    drawn = []

    class Recorder(Plot):
        def __init__(self):
            pass

        def polygon(self, points, fill=None, outline=None):
            drawn.append(points)
    gerber._plot_layer(Recorder(), layer, "#fff", "#000")
    assert len(drawn[0]) == 6


def _doc(entities: str) -> str:
    return "0\nSECTION\n2\nENTITIES\n" + entities + "0\nENDSEC\n0\nEOF\n"


def test_dxf_outline_check_of_huge_coordinates():
    drawing = dxf.parse_drawing(_doc("0\nLINE\n8\n0\n10\n1e300\n20\n0\n11\n1e300\n21\n0.0001\n"))
    assert dxf.describe_drawing(drawing)


def test_dxf_mirrored_rotated_insert():
    text = ("0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nB\n10\n0\n20\n0\n0\nLINE\n8\n0\n10\n0\n20\n0\n11\n1\n21\n0\n"
            "0\nENDBLK\n"
            "0\nENDSEC\n0\nSECTION\n2\nENTITIES\n0\nINSERT\n2\nB\n10\n0\n20\n0\n50\n90\n230\n-1\n0\nENDSEC\n0\nEOF\n")
    (start, end), = [s.points for s in dxf.shapes_of(dxf.parse_drawing(text))]
    assert start == pytest.approx((0, 0)) and end == pytest.approx((0, 1))
