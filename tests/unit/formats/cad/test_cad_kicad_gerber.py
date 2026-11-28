"""
I37: KiCad files (engine/formats/cad/kicad*.py) and Gerber + Excellon (engine/formats/cad/gerber.py), through inspect_file /
summarize_document / uploads, edit_kicad and create_kicad_schematic. Every file is written by hand in the tests
(tests/support/samples/cad_samples.py): no KiCad on this computer.
"""

from __future__ import annotations

import asyncio
import json
import zipfile

import pytest

from engine.formats.cad import is_cad_file, kicad
from engine.formats.cad import gerber
from engine.formats.cad.kicad import KicadError
from engine.formats.cad.kicad_lib import sources_from
from engine.formats.cad.kicad_write import create_schematic, edit_file, export
from engine.formats.cad.sexpr import SexprError, parse
from engine.core.settings import CadSettings
from tests.support.samples.cad_samples import (
    EXCELLON, EXCELLON_INCH_TZ, GERBER_ARCS, GERBER_OUTLINE, GERBER_TOP, LEGACY_SCH, RS274D, blink_schematic, board,
    symbol_library, write,
)

NO_KICAD = CadSettings(auto_detect_kicad=False)


@pytest.fixture
def sch_file(tmp_path):
    return write(tmp_path / "blink.kicad_sch", blink_schematic())


@pytest.fixture
def pcb_file(tmp_path):
    return write(tmp_path / "blink.kicad_pcb", board())


def nets_of(path):
    sch = kicad.read_schematic(kicad.load(path))
    return {net.name: sorted(f"{p.ref}.{p.number}" for p in net.pins) for net in kicad.schematic_nets(sch)[0]}


# --------------------------------------------------------------------------- #
# S-expressions
# --------------------------------------------------------------------------- #

def test_sexpr_offsets_and_escapes():
    text = '(a "x \\"y\\"" (b 1 2) c)'
    root = parse(text)
    assert root.head == "a" and root.items[1].text == 'x "y"' and root.items[1].quoted
    b = root.child("b")
    assert text[b.start:b.end] == "(b 1 2)" and root.end == len(text)


@pytest.mark.parametrize("text, message", [("(a (b)", "not closed"), ("(a))", "unbalanced"), ('(a "x', "not closed"),
                                           ("(a) (b)", "after the end"), ("", "no S-expression"),
                                           ("(" * 300 + ")" * 300, "nested")])
def test_sexpr_refuses_malformed_input(text, message):
    with pytest.raises(SexprError, match=message):
        parse(text)


def test_sexpr_token_limit():
    with pytest.raises(SexprError, match="too large"):
        parse("(a " + "1 " * 50 + ")", max_tokens=20)


# --------------------------------------------------------------------------- #
# Versions and detection
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("kind, version, expected", [
    ("schematic", 20211123, "KiCad 6"), ("schematic", 20230121, "KiCad 7"), ("schematic", 20231120, "KiCad 8"),
    ("schematic", 20250114, "KiCad 9"), ("pcb", 20171130, "KiCad 5"), ("pcb", 20221018, "KiCad 7"),
    ("pcb", 20241229, "KiCad 9"), ("schematic", 20290101, "newer than KiCad 9"), ("pcb", 20100101, "older than")])
def test_release_names(kind, version, expected):
    assert expected in kicad.release_of(kind, version)


def test_detection(tmp_path, sch_file):
    assert kicad.detect(sch_file) == "schematic" and is_cad_file(sch_file)
    legacy = write(tmp_path / "old.sch", LEGACY_SCH)
    assert kicad.detect(legacy) == "legacy_schematic"
    other = write(tmp_path / "eagle.sch", '<?xml version="1.0"?><eagle/>')
    assert kicad.detect(other) is None and not is_cad_file(other)
    assert not is_cad_file(write(tmp_path / "notes.txt", "hello"))


def test_legacy_schematic_is_listed_and_said_to_need_conversion(tmp_path):
    legacy = write(tmp_path / "old.sch", LEGACY_SCH)
    text, model = kicad.describe(kicad.load(legacy))
    assert model is None and "R1: 10k | Resistor_SMD:R_0603_1608Metric | Device:R" in text
    assert "not the S-expression format" in text and "KiCad 6 or newer" in text
    assert "convert" in kicad.short_description(legacy)


def test_legacy_symbol_library(tmp_path):
    path = write(tmp_path / "old.lib", "EESchema-LIBRARY Version 2.4\n#encoding utf-8\nDEF R R 0 0 N Y 1 F N\nENDDEF\n#End Library\n")
    text, _model = kicad.describe(kicad.load(path))
    assert "1 symbols" in text and "- R (reference R)" in text and ".kicad_sym" in text


def test_truncated_file_is_refused_clearly(tmp_path):
    path = write(tmp_path / "cut.kicad_sch", blink_schematic()[:500])
    with pytest.raises(KicadError, match="truncated"):
        kicad.load(path)


def test_size_limit(tmp_path, sch_file):
    with pytest.raises(KicadError, match="read limit"):
        kicad.load(sch_file, max_bytes=100)


# --------------------------------------------------------------------------- #
# Schematics
# --------------------------------------------------------------------------- #

def test_schematic_components_and_computed_nets(sch_file):
    text, sch = kicad.describe(kicad.load(sch_file))
    assert "KiCad 8" in text and "Title: Blink" in text
    assert [c.ref for c in sch.parts()] == ["R1", "D1"]
    assert nets_of(sch_file) == {"GND": ["D1.2"], "VCC": ["R1.1"], "Net-(D1-Pad1)": ["D1.1", "R1.2"]}
    assert "Power symbols: GND" in text and "Without a footprint (needed for the board): D1" in text
    assert "computed by CarlEgid" in text


def test_pin_positions_follow_rotation_and_mirror():
    assert kicad.transform(0, 3.81, (100, 50, 0)) == pytest.approx((100, 46.19))
    assert kicad.transform(0, 3.81, (100, 50, 90)) == pytest.approx((96.19, 50))
    assert kicad.transform(3.81, 0, (100, 50, 0), "y") == pytest.approx((96.19, 50))
    assert kicad.transform(0, 3.81, (100, 50, 0), "x") == pytest.approx((100, 53.81))


def test_label_in_the_middle_of_a_wire_and_unconnected_pins(tmp_path):
    text = blink_schematic().replace(
        '(label "VCC" (at 100 46.19 0)',
        '(wire (pts (xy 100 46.19) (xy 100 40)) (stroke (width 0) (type default)) (uuid "bbbbbbbb-0000-0000-0000-000000000009"))\n'
        '  (label "VCC" (at 100 43 0)')
    path = write(tmp_path / "mid.kicad_sch", text)
    assert nets_of(path)["VCC"] == ["R1.1"]
    sch = kicad.read_schematic(kicad.load(path))
    _nets, unconnected, full = kicad.schematic_nets(sch)
    assert full and unconnected == []


def test_missing_embedded_symbol_is_a_problem(tmp_path):
    text = blink_schematic().replace('(lib_id "Device:LED")', '(lib_id "Device:LED_missing")')
    sch = kicad.read_schematic(kicad.load(write(tmp_path / "m.kicad_sch", text)))
    assert any("Device:LED_missing" in p for p in sch.problems)


def test_symbol_library_and_project(tmp_path):
    library = write(tmp_path / "mine.kicad_sym", symbol_library())
    text, _ = kicad.describe(kicad.load(library))
    assert "3 symbols" in text and "R_Small: 2 pins, derived from R | Small resistor" in text
    project = write(tmp_path / "blink.kicad_pro", json.dumps({
        "meta": {"filename": "blink.kicad_pro", "version": 1},
        "net_settings": {"classes": [{"name": "Default", "clearance": 0.2, "track_width": 0.25, "via_diameter": 0.6,
                                      "via_drill": 0.3}]},
        "board": {"design_settings": {"rules": {"min_clearance": 0.15}}}, "text_variables": {"REV": "B"}}))
    write(tmp_path / "blink.kicad_sch", blink_schematic())
    text, _ = kicad.describe(kicad.load(project))
    assert "Default (clearance 0.2 mm, track 0.25 mm" in text and "min_clearance 0.15" in text
    assert "blink.kicad_sch" in text and "REV=B" in text
    legacy = write(tmp_path / "old.kicad_pro", "update=22/05/2015\n[eeschema]\n")
    assert "KiCad 5" in kicad.describe(kicad.load(legacy))[0]


def test_footprint_file(tmp_path):
    path = write(tmp_path / "R_0603.kicad_mod", '''(footprint "R_0603" (version 20240108) (generator "pcbnew")
  (layer "F.Cu") (descr "Resistor SMD 0603") (tags "resistor")
  (fp_rect (start -1.48 -0.73) (end 1.48 0.73) (stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd"))
  (pad "1" smd roundrect (at -0.825 0) (size 0.8 0.95) (layers "F.Cu" "F.Paste" "F.Mask"))
  (pad "2" smd roundrect (at 0.825 0) (size 0.8 0.95) (layers "F.Cu" "F.Paste" "F.Mask"))
)''')
    text, _ = kicad.describe(kicad.load(path))
    assert "2 pads (2 smd)" in text and "Courtyard: 2.96 x 1.46 mm" in text and "Resistor SMD 0603" in text


# --------------------------------------------------------------------------- #
# Boards
# --------------------------------------------------------------------------- #

def test_board_outline_layers_footprints_nets(pcb_file):
    text, pcb = kicad.describe(kicad.load(pcb_file))
    assert "Board outline (Edge.Cuts): 50.00 x 30.00 mm" in text and "thickness 1.6 mm" in text
    assert "Copper layers: 2 (F.Cu, B.Cu)" in text
    assert kicad.board_nets(pcb) == {"GND": ["D1.2"], "Net-(D1-K)": ["D1.1", "R1.2"], "VCC": ["R1.1"]}
    r1 = next(f for f in pcb.footprints if f.ref == "R1")
    assert (r1.pads[0].x, r1.pads[0].y) == pytest.approx((110, 60.825))       # rotated 90 degrees
    assert next(f for f in pcb.footprints if f.ref == "D1").value == "red"      # KiCad 5-7 fp_text
    assert "probably not routed" not in text and "GND on B.Cu" in text


def test_unrouted_net_is_reported(tmp_path):
    text = board().replace('(segment (start 110 60.825) (end 120 60) (width 0.25) (layer "F.Cu") (net 2) '
                           '(uuid "eeeeeeee-0000-0000-0000-000000000002"))', "")
    described, _ = kicad.describe(kicad.load(write(tmp_path / "u.kicad_pcb", text)))
    assert "probably not routed yet" in described and "Net-(D1-K)" in described.split("probably not routed")[1]


def test_kicad5_board(tmp_path):
    path = write(tmp_path / "old.kicad_pcb", '''(kicad_pcb (version 20171130) (host pcbnew 5.1.9)
  (general (thickness 1.6))
  (layers (0 F.Cu signal) (31 B.Cu signal) (44 Edge.Cuts user))
  (net 0 "") (net 1 GND)
  (module Resistor_SMD:R_0603 (layer F.Cu) (tedit 5F68FEEE) (at 10 10)
    (fp_text reference R1 (at 0 -1.43) (layer F.SilkS) (effects (font (size 1 1) (thickness 0.15))))
    (fp_text value 1k (at 0 1.43) (layer F.Fab) (effects (font (size 1 1) (thickness 0.15))))
    (pad 1 smd rect (at -0.8 0) (size 0.8 0.9) (layers F.Cu F.Paste F.Mask) (net 1 GND))
  )
  (gr_arc (start 20 20) (end 30 20) (angle 90) (layer Edge.Cuts) (width 0.1))
  (gr_line (start 0 0) (end 40 0) (layer Edge.Cuts) (width 0.1))
)''')
    text, pcb = kicad.describe(kicad.load(path))
    assert "KiCad 5" in text and pcb.footprints[0].ref == "R1" and pcb.footprints[0].value == "1k"
    assert kicad.board_nets(pcb) == {"GND": ["R1.1"]}
    width, height = pcb.outline_box().size
    assert width == pytest.approx(40, abs=0.01) and height == pytest.approx(30, abs=0.01)   # arc reaches y = 30


# --------------------------------------------------------------------------- #
# Edits (a copy)
# --------------------------------------------------------------------------- #

def test_schematic_edits_are_byte_preserving(sch_file, tmp_path):
    target = tmp_path / "out.kicad_sch"
    result = edit_file(sch_file, [{"op": "set_property", "ref": "R1", "name": "Value", "value": "1k"}], target)
    before, after = sch_file.read_text(), target.read_text()
    assert after == before.replace('(property "Value" "330"', '(property "Value" "1k"')
    assert result.diff == [] and result.log == ["R1: Value = 1k"]
    assert sch_file.read_text() == blink_schematic()                      # the original is untouched


def test_schematic_new_property_rename_move_remove(sch_file, tmp_path):
    target = tmp_path / "out.kicad_sch"
    result = edit_file(sch_file, [{"op": "set_property", "ref": "R1", "name": "MPN", "value": "RC0603FR-07330RL"},
                                  {"op": "rename", "ref": "R1", "to": "R10"}], target)
    sch = kicad.read_schematic(kicad.load(target))
    r10 = sch.component("R10")
    assert r10.properties["MPN"] == "RC0603FR-07330RL" and '(reference "R10")' in target.read_text()
    assert "+ net VCC: R10.1" in result.diff
    moved = edit_file(target, [{"op": "move", "ref": "D1", "by": [0, 5.08]}], tmp_path / "moved.kicad_sch")
    assert any("D1.1" in line for line in moved.diff) and "Pins connected to nothing now" in moved.warnings[0]
    removed = edit_file(target, [{"op": "remove", "ref": "D1"}], tmp_path / "removed.kicad_sch")
    assert kicad.read_schematic(kicad.load(tmp_path / "removed.kicad_sch")).component("D1") is None
    assert "- net GND: D1.2" in removed.diff


@pytest.mark.parametrize("operation, message", [
    ({"op": "set_property", "ref": "R9", "name": "Value", "value": "1"}, "no component R9"),
    ({"op": "rename", "ref": "R1", "to": "D1"}, "already exists"),
    ({"op": "explode", "ref": "R1"}, "unknown operation"),
    ({"op": "move", "ref": "R1"}, "move needs"),
])
def test_edit_errors(sch_file, tmp_path, operation, message):
    with pytest.raises(KicadError, match=message):
        edit_file(sch_file, [operation], tmp_path / "x.kicad_sch")
    assert not (tmp_path / "x.kicad_sch").exists()


def test_board_edits(pcb_file, tmp_path):
    target = tmp_path / "out.kicad_pcb"
    result = edit_file(pcb_file, [{"op": "set_property", "ref": "D1", "name": "Value", "value": "green"},
                                  {"op": "rename", "ref": "D1", "to": "D2"},
                                  {"op": "move", "ref": "R1", "by": [1, 0]}], target)
    pcb = kicad.read_board(kicad.load(target))
    d2 = next(f for f in pcb.footprints if f.ref == "D2")
    assert d2.value == "green" and next(f for f in pcb.footprints if f.ref == "R1").at[:2] == (111, 60)
    assert "+ net GND: D2.2" in result.diff and "re-route" in result.warnings[0]
    with pytest.raises(KicadError, match="Update PCB from Schematic"):
        edit_file(pcb_file, [{"op": "set_footprint", "ref": "R1", "value": "R_0805"}], tmp_path / "y.kicad_pcb")


def test_exports(sch_file, pcb_file, tmp_path):
    sch = kicad.read_schematic(kicad.load(sch_file))
    files = export(sch, ["bom_csv", "netlist_txt", "netlist_json"], tmp_path, "blink")
    assert [f.name for f in files] == ["blink_bom.csv", "blink_netlist.txt", "blink_netlist.json"]
    assert "R1,330,Resistor_SMD:R_0603_1608Metric" in files[0].read_text()
    assert json.loads(files[2].read_text())["Net-(D1-Pad1)"] == ["D1.1", "R1.2"]
    board_files = export(kicad.read_board(kicad.load(pcb_file)), ["bom_csv"], tmp_path, "board")
    assert "R1,330,Resistor_SMD:R_0603_1608Metric,top,110,60,90" in board_files[0].read_text()


# --------------------------------------------------------------------------- #
# New schematics from verifiable symbols
# --------------------------------------------------------------------------- #

def test_create_from_template_and_library(sch_file, tmp_path):
    library = write(tmp_path / "mine.kicad_sym", symbol_library())
    sources = sources_from(sch_file, [library], NO_KICAD)
    created = create_schematic({"components": [{"ref": "R1", "symbol": "Device:R", "value": "330",
                                                "footprint": "Resistor_SMD:R_0603_1608Metric"},
                                               {"ref": "R2", "symbol": "R_Small"},
                                               {"ref": "D1", "symbol": "mine:LED", "value": "red"}],
                                "nets": {"VCC": ["R1.1", "R2.1"]}, "connections": [["R1.2", "D1.A"], ["D1.K", "R2.2"]],
                                "title": "Two resistors"}, sources, "new")
    path = write(tmp_path / "new.kicad_sch", created.text)
    assert nets_of(path) == {"VCC": ["R1.1", "R2.1"], "N1": ["D1.2", "R1.2"], "N2": ["D1.1", "R2.2"]}
    sch = kicad.read_schematic(kicad.load(path))
    assert sch.doc.release == "KiCad 8" and not sch.problems and sch.title == "Two resistors"
    assert sch.component("R2").lib_id == "mine:R_Small" and sch.component("R2").value == "R_Small"
    assert len(sch.component("R2").pins) == 2                     # derived symbol flattened with the parent's pins
    assert "R_Small_1_1" in created.text and "R_1_1" in created.text
    assert sch.component("R1").footprint == "Resistor_SMD:R_0603_1608Metric"
    assert created.warnings == []


def test_create_refuses_unverifiable_symbols(sch_file):
    sources = sources_from(sch_file, [], NO_KICAD)
    with pytest.raises(KicadError, match="not verifiable") as error:
        create_schematic({"components": [{"ref": "Q1", "symbol": "Device:Q_NPN_BEC"}]}, sources, "x")
    assert "never invented" in str(error.value) and "kicad_symbols_dir" in str(error.value)
    with pytest.raises(KicadError, match="Did you mean Device:LED"):
        create_schematic({"components": [{"ref": "D1", "symbol": "Device:LEDD"}]}, sources, "x")


def test_create_validates_pins_and_nets(sch_file):
    sources = sources_from(sch_file, [], NO_KICAD)
    base = [{"ref": "R1", "symbol": "Device:R"}, {"ref": "D1", "symbol": "Device:LED"}]
    with pytest.raises(KicadError, match="has no pin 7"):
        create_schematic({"components": base, "connections": [["R1.7", "D1.1"]]}, sources, "x")
    with pytest.raises(KicadError, match="share a pin"):
        create_schematic({"components": base, "nets": {"A": ["R1.1", "D1.1"], "B": ["R1.1", "D1.2"]}}, sources, "x")
    with pytest.raises(KicadError, match="used twice"):
        create_schematic({"components": base + [{"ref": "R1", "symbol": "Device:R"}]}, sources, "x")


def test_create_from_installed_kicad_libraries(tmp_path, sch_file):
    folder = tmp_path / "kicad" / "symbols"
    write(folder / "Device.kicad_sym", symbol_library())
    sources = sources_from(None, [], CadSettings(kicad_symbols_dir=str(folder), auto_detect_kicad=False))
    created = create_schematic({"components": [{"ref": "R1", "symbol": "Device:R"}, {"ref": "R2", "symbol": "Device:R"}],
                                "connections": [["R1.2", "R2.1"]]}, sources, "lib")
    assert "KiCad library Device" in created.sources[0]
    assert nets_of(write(tmp_path / "lib.kicad_sch", created.text))["N1"] == ["R1.2", "R2.1"]
    with pytest.raises(KicadError, match="KiCad has no library Transistor_BJT"):
        sources.resolve("Transistor_BJT:BC547")


# --------------------------------------------------------------------------- #
# Gerber and Excellon
# --------------------------------------------------------------------------- #

def test_gerber_copper_layer(tmp_path):
    layer = gerber.read_gerber(write(tmp_path / "board-F_Cu.gtl", GERBER_TOP))
    assert layer.function == "Copper, L1, Top" and layer.units == "MM" and layer.format == "4.6"
    assert (layer.draws, layer.flashes, layer.regions) == (1, 3, 1)
    assert set(layer.apertures) == {"D10", "D11", "D12", "D13"} and layer.macros == ["RoundRect"]
    text = gerber.describe_gerber(layer)
    assert "D11 rectangle 1.8x1.8 mm (1 uses)" in text and "KiCad Pcbnew 8.0.0" in text


def test_gerber_outline_gives_the_board_size(tmp_path):
    layer = gerber.read_gerber(write(tmp_path / "board.gm1", GERBER_OUTLINE))
    assert layer.board_size_mm() == pytest.approx((50, 30))
    assert "Board size (outline layer, centre of the lines): 50.00 x 30.00 mm" in gerber.describe_gerber(layer)


def test_gerber_function_from_the_file_name(tmp_path):
    text = GERBER_OUTLINE.replace("%TF.FileFunction,Profile,NP*%\n", "")
    layer = gerber.read_gerber(write(tmp_path / "board-Edge_Cuts.gbr", text))
    assert layer.function == "Profile (board outline)" and layer.function_source == "file name"


def test_gerber_arcs(tmp_path):
    layer = gerber.read_gerber(write(tmp_path / "arcs.gbr", GERBER_ARCS))
    assert layer.arcs == 2
    assert layer.path_box.size == pytest.approx((20, 20), abs=0.05)     # the full circle of radius 10


def test_rs274d_and_broken_gerbers(tmp_path):
    old = gerber.read_gerber(write(tmp_path / "old.gbr", RS274D))
    assert old.rs274d and "RS-274D" in gerber.describe_gerber(old)
    with pytest.raises(gerber.GerberError, match="not closed"):
        gerber.read_gerber(write(tmp_path / "cut.gbr", "%FSLAX46Y46*%\n%MOMM*\n"))
    truncated = gerber.read_gerber(write(tmp_path / "t.gbr", GERBER_OUTLINE.replace("M02*\n", "")))
    assert any("truncated" in p for p in truncated.problems)
    with pytest.raises(gerber.GerberError, match="read limit"):
        gerber.read_gerber(write(tmp_path / "big.gbr", GERBER_TOP), max_bytes=50)


def test_excellon(tmp_path):
    drill = gerber.read_excellon(write(tmp_path / "board-PTH.drl", EXCELLON))
    assert drill.units == "METRIC" and drill.plated == "plated"
    assert drill.tools["T1"].diameter == 0.9 and drill.tools["T1"].hits == 2 and drill.tools["T1"].slots == 1
    assert len(drill.holes) == 3 and drill.slots == [(140.0, -50.0, 142.0, -50.0, 0.9)]
    inch = gerber.read_excellon(write(tmp_path / "inch.txt", EXCELLON_INCH_TZ))
    assert inch.holes[0][:2] == pytest.approx((0.4724 * 25.4, -0.2362 * 25.4))        # TZ: 4 implied decimals
    assert inch.tools["T1"].diameter == pytest.approx(0.889)
    assert gerber.detect(tmp_path / "inch.txt") == "drill"
    assert gerber.detect(write(tmp_path / "readme.txt", "hello")) is None


def test_gerber_set_and_preview(tmp_path):
    from PIL import Image

    paths = [write(tmp_path / "b-F_Cu.gtl", GERBER_TOP), write(tmp_path / "b.gm1", GERBER_OUTLINE),
             write(tmp_path / "b.drl", EXCELLON)]
    text, layers, drills = gerber.describe_set(paths)
    assert "2 layers (1 copper), 1 drill files" in text and "50.00 x 30.00 mm" in text
    target = gerber.render_set(layers, drills, tmp_path / "set.png", 900)
    with Image.open(target) as image:
        assert image.size[0] == 900


# --------------------------------------------------------------------------- #
# Through the tools
# --------------------------------------------------------------------------- #

def make_context(services, conversation_id="cad"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


@pytest.mark.parametrize("name, text, expected", [
    ("blink.kicad_sch", blink_schematic(), "Net-(D1-Pad1): D1.1 (K), R1.2"),
    ("blink.kicad_pcb", board(), "Board outline (Edge.Cuts): 50.00 x 30.00 mm"),
    ("blink-F_Cu.gtl", GERBER_TOP, "Copper, L1, Top"),
    ("blink.drl", EXCELLON, "3 holes"),
])
def test_inspect_file_and_summarize_document(services, tmp_path, name, text, expected):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    path = write(tmp_path / name, text)
    context = make_context(services)
    result = asyncio.run(InspectFileTool().run({"path": str(path)}, context))
    assert result.ok and expected in result.output
    assert len(result.files) == 1 and result.files[0].suffix == ".png" and "not the original program's" in result.output
    summary = asyncio.run(SummarizeDocumentTool().run({"path": str(path)}, context))
    assert summary.ok and expected in summary.output


def test_inspect_file_legacy_and_broken(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool

    context = make_context(services)
    legacy = asyncio.run(InspectFileTool().run({"path": str(write(tmp_path / "old.sch", LEGACY_SCH))}, context))
    assert legacy.ok and "legacy format" in legacy.output and not legacy.files
    broken = asyncio.run(InspectFileTool().run({"path": str(write(tmp_path / "x.kicad_pcb", "(kicad_pcb (version"))},
                                               context))
    assert not broken.ok and "CAD file not read" in broken.output


def test_gerber_zip_gets_a_combined_preview(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool

    archive = tmp_path / "gerbers.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("b-F_Cu.gtl", GERBER_TOP)
        handle.writestr("b-Edge_Cuts.gm1", GERBER_OUTLINE)
        handle.writestr("b.drl", EXCELLON)
    result = asyncio.run(InspectFileTool().run({"path": str(archive)}, make_context(services)))
    assert result.ok and "Gerber set: 2 layers" in result.output and "Board size" in result.output
    assert [f.name for f in result.files] == ["gerbers_board_preview.png"]


def test_upload_description(services, sch_file, pcb_file):
    from engine.api.routes.files.files import describe_cad_upload

    conversation = services.conversations.create_conversation(model="m")
    info = services.files.save_bytes(conversation["id"], "blink.kicad_sch", sch_file.read_bytes(), origin="upload")
    described = asyncio.run(describe_cad_upload(services, info))
    assert described.get("description") == "KiCad schematic (KiCad 8): 2 components, 3 nets"
    board_info = services.files.save_bytes(conversation["id"], "b.kicad_pcb", pcb_file.read_bytes(), origin="upload")
    assert "50.0 x 30.0 mm" in asyncio.run(describe_cad_upload(services, board_info)).get("description")
    gerber_info = services.files.save_bytes(conversation["id"], "b.gtl", GERBER_TOP.encode(), origin="upload")
    assert "Gerber layer (Copper, L1, Top)" in asyncio.run(describe_cad_upload(services, gerber_info))["description"]
    services.settings.cad.describe_attachments = False
    other = services.files.save_bytes(conversation["id"], "again.kicad_sch", sch_file.read_bytes(), origin="upload")
    assert not asyncio.run(describe_cad_upload(services, other)).get("description")
    services.settings.cad.describe_attachments = True
    text = services.files.save_bytes(conversation["id"], "notes.txt", b"hello", origin="upload")
    assert not asyncio.run(describe_cad_upload(services, text)).get("description")


def test_edit_kicad_tool(services, tmp_path):
    from engine.tools.formats.cad import EditKicadTool

    context = make_context(services)
    path = write(tmp_path / "blink.kicad_sch", blink_schematic())
    arguments = {"path": str(path), "operations": [{"op": "set_property", "ref": "R1", "name": "Value", "value": "1k"}],
                 "export": ["bom_csv"]}
    result = asyncio.run(EditKicadTool().run(arguments, context))
    assert result.ok, result.output
    names = [f.name for f in result.files]
    assert names[0] == "blink_edited.kicad_sch" and "blink_edited_bom.csv" in names and "blink_edited_preview.png" in names
    assert "not opened in KiCad" in result.output and "none (the connections are the same)" in result.output
    again = asyncio.run(EditKicadTool().run(arguments, context))
    assert again.files[0].name == "blink_edited_2.kicad_sch"                   # never overwritten
    assert path.read_text() == blink_schematic()
    legacy = asyncio.run(EditKicadTool().run({"path": str(write(tmp_path / "o.sch", LEGACY_SCH)),
                                              "operations": [{"op": "remove", "ref": "R1"}]}, context))
    assert not legacy.ok and "KiCad 5 legacy format" in legacy.output
    bad = asyncio.run(EditKicadTool().run({"path": str(path), "operations": [{"op": "nope", "ref": "R1"}]}, context))
    assert not bad.ok and "unknown operation" in bad.output


def test_create_kicad_schematic_tool(services, tmp_path):
    from engine.tools.formats.cad import CreateKicadSchematicTool

    services.settings.cad.auto_detect_kicad = False
    services.settings.cad.kicad_symbols_dir = ""
    context = make_context(services)
    template = write(tmp_path / "blink.kicad_sch", blink_schematic())
    refused = asyncio.run(CreateKicadSchematicTool().run({"components": [{"ref": "U1", "symbol": "MCU:ATmega328P"}]},
                                                         context))
    assert not refused.ok and "not verifiable" in refused.output
    result = asyncio.run(CreateKicadSchematicTool().run({
        "template": str(template), "filename": "led", "components": [
            {"ref": "R1", "symbol": "Device:R", "value": "330"}, {"ref": "D1", "symbol": "Device:LED"}],
        "connections": [["R1.2", "D1.A"]], "export": ["netlist_json"]}, context))
    assert result.ok, result.output
    assert [f.name for f in result.files] == ["led.kicad_sch", "led_preview.png", "led_netlist.json"]
    assert "Device:R from template schematic blink.kicad_sch" in result.output and "not opened in KiCad" in result.output
    assert json.loads(result.files[2].read_text())["N1"] == ["D1.2", "R1.2"]


def test_registered_with_the_document_policy(services):
    for name in ("edit_kicad", "create_kicad_schematic"):
        tool = services.tools.get(name)
        assert tool is not None and tool.group == "documents"
        assert services.permissions.policy_for(name) == services.permissions.policy_for("create_document") == "auto"


def test_settings_defaults(services):
    settings = services.settings.cad
    assert settings.describe_attachments is True and settings.preview_px == 1200 and settings.max_file_mb == 64
    assert settings.kicad_symbols_dir == "" and settings.auto_detect_kicad is True


# --------------------------------------------------------------------------- #
# Tool selection: keyword only, unrelated prompts byte-identical
# --------------------------------------------------------------------------- #

KICAD_TOOLS = {"edit_kicad", "create_kicad_schematic"}


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?",
                                  "summarize this pdf report", "fammi lo schema elettrico con un LED",
                                  "the drill sergeant shouted", "open my Fritzing sketch"])
@pytest.mark.parametrize("coding", [False, True])
def test_unrelated_turns_send_byte_identical_tools(text, coding):
    from engine.agents.tool_choice.tool_selector import CORE_TOOLS
    from engine.tools.framework.registry import ToolRegistry, default_tools
    from tests.unit.formats.fritzing.test_fritzing_write import selected

    assert not KICAD_TOOLS & set(CORE_TOOLS)
    with_tools = selected(ToolRegistry(), text, "c1", coding)
    without = selected(ToolRegistry([t for t in default_tools() if t.name not in KICAD_TOOLS]), text, "c1", coding)
    assert not KICAD_TOOLS & {t.name for t in with_tools}
    assert json.dumps([t.schema() for t in with_tools]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["open my KiCad project", "change R1 in blink.kicad_sch", "check the gerber files",
                                  "how big is the board in board.kicad_pcb", "read the Excellon drill file",
                                  "apri il file di foratura", "le schéma KiCad"])
def test_kicad_requests_get_the_tools(text):
    from engine.tools.framework.registry import ToolRegistry
    from tests.unit.formats.fritzing.test_fritzing_write import selected

    names = {t.name for t in selected(ToolRegistry(), text)}
    assert KICAD_TOOLS | {"inspect_file"} <= names


# --------------------------------------------------------------------------- #
# Multi-turn through the ChatRunner
# --------------------------------------------------------------------------- #

def test_chat_turns_where_the_model_reads_and_edits_a_schematic(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("inspect_file"), services.tools.get("edit_kicad")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        folder = services.files.conversation_dir(conversation["id"])
        sch = write(folder / "blink.kicad_sch", blink_schematic())
        fake.scripts = [call("inspect_file", path=str(sch)),
                        {"message": {"content": "R1 (330) drives D1; D1 has no footprint."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                               language="en", message="What is in blink.kicad_sch?")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        fake.scripts = [call("edit_kicad", path=str(sch), operations=[
                            {"op": "set_property", "ref": "D1", "name": "Footprint", "value": "LED_THT:LED_D5.0mm"}]),
                        {"message": {"content": "Done: D1 now has the 5 mm LED footprint."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                                language="en", message="Give D1 a 5 mm LED footprint")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second

    conversation, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"]
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert "Without a footprint (needed for the board): D1" in tool_messages[0]["content"]
    assert "D1: Footprint = LED_THT:LED_D5.0mm" in tool_messages[1]["content"]
    names = {a.get("name") for m in services.conversations.list_messages(conversation["id"])
             for a in (m.get("attachments") or [])}
    assert {"blink_kicad_sch_preview.png", "blink_edited.kicad_sch"} <= names
    assert any("Without a footprint" in str(m.get("content")) for m in fake.calls[-2])
