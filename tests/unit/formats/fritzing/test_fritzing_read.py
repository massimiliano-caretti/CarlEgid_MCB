"""
Reading Fritzing files (engine/formats/fritzing, inspect_file / summarize_document / upload descriptions): small sketches
crafted here (a resistor + a bundled custom LED + breadboard wires, a schematic trace, a breadboard with strips, net
labels), the BOM, the netlist through chains of wires, the differences between the views, dangling and one-sided
connections, unconnected pins from the part definitions, .fzp / .fzpz part files, the connection diagram, a parts
library folder, and the refusals: hostile zips (zip-slip, bombs) and XML with DTD / entities.
"""

from __future__ import annotations

import asyncio
import zipfile
from pathlib import Path

import pytest

from engine.formats.fritzing import FritzingError
from engine.formats.fritzing.parts import load_library, parse_fzp, parts_dirs
from engine.formats.fritzing.sketch import (
    bom, checks, describe_file, load_sketch, netlist, netlist_dict, short_description, view_differences,
)
from engine.formats.fritzing.xmlsafe import parse

LED_FZP = """<?xml version="1.0" encoding="UTF-8"?>
<module fritzingVersion="0.9.6" moduleId="MyLEDModuleID">
    <version>1</version>
    <title>My Red LED</title>
    <label>LED</label>
    <properties>
        <property name="family">LED</property>
        <property name="color">Red (633nm)</property>
        <property name="package">5 mm [THT]</property>
    </properties>
    <views>
        <breadboardView><layers image="breadboard/my_led.svg"><layer layerId="breadboard"/></layers></breadboardView>
        <schematicView><layers image="schematic/my_led.svg"><layer layerId="schematic"/></layers></schematicView>
        <pcbView><layers image="pcb/my_led.svg"><layer layerId="copper0"/><layer layerId="copper1"/></layers></pcbView>
    </views>
    <connectors>
        <connector id="connector0" name="cathode" type="male"><description>cathode pin</description></connector>
        <connector id="connector1" name="anode" type="male"><description>anode pin</description></connector>
    </connectors>
</module>
"""

BOARD_FZP = """<?xml version="1.0" encoding="UTF-8"?>
<module moduleId="MyBoardModuleID">
    <title>Mini board</title>
    <properties><property name="family">board</property></properties>
    <views><breadboardView><layers image="breadboard/b.svg"><layer layerId="breadboard"/></layers></breadboardView></views>
    <connectors>
        <connector id="connector0" name="GND"/><connector id="connector1" name="GND2"/><connector id="connector2" name="5V"/>
    </connectors>
    <buses><bus id="gnd"><nodeMember connectorId="connector0"/><nodeMember connectorId="connector1"/></bus></buses>
</module>
"""


def connect(cid: str, index: str, layer: str) -> str:
    return f'<connect connectorId="{cid}" modelIndex="{index}" layer="{layer}"/>'


def connector(cid: str, layer: str, connects: list[str]) -> str:
    inner = "\n".join("                            " + c for c in connects)
    return (f'                    <connector connectorId="{cid}" layer="{layer}">\n'
            f'                        <geometry x="0" y="0"/>\n                        <connects>\n{inner}\n'
            f'                        </connects>\n                    </connector>')


def view(tag: str, layer: str, x: float, y: float, connectors: list[str], extra: str = "") -> str:
    body = "\n".join(connectors)
    block = f"\n                <connectors>\n{body}\n                </connectors>" if connectors else ""
    return (f'            <{tag} layer="{layer}">\n                <geometry z="2.5" x="{x}" y="{y}"{extra}/>{block}\n'
            f'            </{tag}>')


def instance(module: str, index: str, title: str, views: list[str], properties: dict | None = None,
             path: str = "", text: str = "") -> str:
    props = "".join(f'\n        <property name="{k}" value="{v}"/>' for k, v in (properties or {}).items())
    note = f"\n        <text>{text}</text>" if text else ""
    return (f'    <instance moduleIdRef="{module}" modelIndex="{index}" path="{path or ":/resources/parts/core/x.fzp"}">'
            f'{props}\n        <title>{title}</title>{note}\n        <views>\n' + "\n".join(views)
            + "\n        </views>\n    </instance>")


def wire(index: str, title: str, tag: str, layer: str, flags: int, end0: list[str], end1: list[str]) -> str:
    extra = f' x1="0" y1="0" x2="40" y2="0" wireFlags="{flags}"'
    connectors = []
    if end0:
        connectors.append(connector("connector0", layer, end0))
    if end1:
        connectors.append(connector("connector1", layer, end1))
    return instance("WireModuleID", index, title, [view(tag, layer, 10, 10, connectors, extra)],
                    path=":/resources/parts/core/wire.fzp")


def sample_fz(schematic_trace: bool = True, one_sided: bool = False, dangling: bool = False) -> str:
    """R1 (core resistor) + LED1 (custom) in a loop through breadboard wires (Wire2 -> Wire3 chained), a schematic
    trace for one of the two nets only."""
    bb, sch = "breadboard", "schematic"
    r1_bb = [connector("connector1", bb, [connect("connector0", "101", "breadboardWire")]),
             connector("connector0", bb, [connect("connector1", "103", "breadboardWire")])]
    led_bb = [connector("connector1", bb, [connect("connector1", "101", "breadboardWire")]),
              connector("connector0", bb, [connect("connector0", "102", "breadboardWire")])]
    r1_sch = [connector("connector1", sch, [connect("connector0", "104", "schematicTrace")])] if schematic_trace else []
    led_sch = [connector("connector1", sch, [connect("connector1", "104", "schematicTrace")])] if schematic_trace else []
    if one_sided:
        led_bb = led_bb[1:]           # LED1.anode no longer lists Wire1: the connection is written on one side only
    parts = [
        instance("ResistorModuleID", "1", "R1", [view("breadboardView", bb, 100, 100, r1_bb),
                                                 view("schematicView", sch, 100, 100, r1_sch),
                                                 view("pcbView", "copper0", 100, 100, [])],
                 {"resistance": "220Ω", "pin spacing": "400 mil"}, path=":/resources/parts/core/resistor.fzp"),
        instance("MyLEDModuleID", "2", "LED1", [view("breadboardView", bb, 200, 100, led_bb),
                                                view("schematicView", sch, 200, 100, led_sch),
                                                view("pcbView", "copper0", 200, 100, [])]),
        wire("101", "Wire1", "breadboardView", "breadboardWire", 64, [connect("connector1", "1", bb)],
             [connect("connector1", "2", bb)]),
        wire("102", "Wire2", "breadboardView", "breadboardWire", 64, [connect("connector0", "2", bb)],
             [connect("connector0", "103", "breadboardWire")]),
        wire("103", "Wire3", "breadboardView", "breadboardWire", 64, [connect("connector1", "102", "breadboardWire")],
             [connect("connector0", "1", bb)]),
        instance("NoteModuleID", "200", "Note1", [view("breadboardView", "breadboardNote", 0, 300, [])],
                 text="&lt;!DOCTYPE HTML PUBLIC &quot;-//W3C//DTD HTML 4.0//EN&quot;&gt;&lt;html&gt;&lt;body&gt;"
                      "&lt;p&gt;Check the LED polarity&lt;/p&gt;&lt;/body&gt;&lt;/html&gt;",
                 path=":/resources/parts/core/note.fzp"),
    ]
    if schematic_trace:
        parts.append(wire("104", "Wire4", "schematicView", "schematicTrace", 128, [connect("connector1", "1", sch)],
                          [connect("connector1", "2", sch)]))
    if dangling:
        parts.append(wire("105", "Wire5", "breadboardView", "breadboardWire", 64, [connect("connector1", "1", bb)], []))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<module fritzingVersion="0.9.6b.2021">\n    <instances>\n'
            + "\n".join(parts) + "\n    </instances>\n</module>\n")


def write_fzz(path: Path, fz: str, extra: dict[str, bytes | str] | None = None) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(path.stem + ".fz", fz)
        archive.writestr("part.my_led.fzp", LED_FZP)
        archive.writestr("svg.breadboard.my_led.svg", "<svg xmlns='http://www.w3.org/2000/svg'/>")
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return path


@pytest.fixture()
def sketch_file(tmp_path) -> Path:
    return write_fzz(tmp_path / "blink.fzz", sample_fz())


def labels(sketch, net):
    return {sketch.connector_label(*e) for e in net}


# --------------------------------------------------------------------------- #
# Located XML
# --------------------------------------------------------------------------- #

def test_located_tree_offsets_cover_the_source():
    data = b'<a x="1>2"><b/>text<c k="v">inner</c></a>'
    root = parse(data)
    b, c = root.children
    assert data[root.start:root.start_end] == b'<a x="1>2">' and data[root.end_start:root.end] == b"</a>"
    assert b.self_closing and data[b.start:b.end] == b"<b/>"
    assert data[c.start:c.end] == b'<c k="v">inner</c>' and c.text == "inner" and root.text == "text"


@pytest.mark.parametrize("data", [
    b'<?xml version="1.0"?><!DOCTYPE module [<!ENTITY x "boom">]><module>&x;</module>',
    b'<module><!ENTITY x "y"></module>',
    b'<!doctype module SYSTEM "file:///etc/passwd"><module/>',
    "<module/>".encode("utf-16"),
])
def test_dtd_entities_and_utf16_refused(data):
    with pytest.raises(FritzingError):
        parse(data)


def test_escaped_doctype_in_a_note_is_fine(sketch_file):
    sketch, _ = load_sketch(sketch_file)
    note = next(i for i in sketch.instances if i.kind == "note")
    assert note.text == "Check the LED polarity"


# --------------------------------------------------------------------------- #
# Sketch reading: BOM, netlist, view differences
# --------------------------------------------------------------------------- #

def test_bom_counts_and_properties(sketch_file):
    sketch, _ = load_sketch(sketch_file)
    rows = {row["refs"][0]: row for row in bom(sketch)}
    assert set(rows) == {"R1", "LED1"}
    assert rows["R1"]["properties"]["resistance"] == "220Ω" and rows["R1"]["definition"] == "not in the file"
    assert rows["LED1"]["title"] == "My Red LED" and rows["LED1"]["properties"]["color"] == "Red (633nm)"
    assert sketch.version == "0.9.6b.2021" and "MyLEDModuleID" in sketch.bundled


def test_netlist_follows_chains_of_wires(sketch_file):
    sketch, _ = load_sketch(sketch_file)
    nets = netlist(sketch)
    breadboard = [labels(sketch, n) for n in nets["breadboard"].nets]
    assert {"R1.connector1", "LED1.connector1 (anode)"} in breadboard
    assert {"R1.connector0", "LED1.connector0 (cathode)"} in breadboard        # through Wire2 -> Wire3
    assert len(breadboard) == 2 and nets["breadboard"].wires == 3
    assert [labels(sketch, n) for n in nets["schematic"].nets] == [{"R1.connector1", "LED1.connector1 (anode)"}]
    assert nets["pcb"].nets == []


def test_view_differences_name_the_missing_connections(sketch_file):
    sketch, _ = load_sketch(sketch_file)
    differences = view_differences(sketch, netlist(sketch))
    schematic = [d for d in differences if d["connected_in"] == "breadboard" and d["missing_in"] == "schematic"]
    assert len(schematic) == 1 and set(schematic[0]["net"]) == {"R1.connector0", "LED1.connector0 (cathode)"}
    assert len([d for d in differences if d["missing_in"] == "pcb"]) == 3   # 2 breadboard nets + 1 schematic net
    text, _ = describe_file(sketch_file)
    assert "connected in breadboard, NOT in schematic: LED1.connector0 (cathode) | R1.connector0" in text
    assert "pcb: nothing connected/routed yet (2 nets of breadboard, schematic still to route)" in text


def test_description_lists_parts_nets_notes_custom_parts(sketch_file):
    text, sketch = describe_file(sketch_file)
    assert "Fritzing sketch blink.fzz (saved by Fritzing 0.9.6b.2021)" in text
    assert "1x My Red LED [MyLEDModuleID] LED1" in text and "1x ResistorModuleID [ResistorModuleID] R1" in text
    assert "Check the LED polarity" in text
    assert "Custom parts included in the file:" in text and "connector1 (anode)" in text
    assert "Part definitions not in the file" in text and "ResistorModuleID" in text
    # LED1 has a definition and both pins are used: nothing unconnected
    assert "Unconnected pins" not in text


def test_dangling_and_one_sided_connections(tmp_path):
    path = write_fzz(tmp_path / "bad.fzz", sample_fz(one_sided=True, dangling=True))
    sketch, _ = load_sketch(path)
    found = checks(sketch)
    assert found.dangling_wire_ends == ["Wire5 end connector1 [breadboard]"]
    assert any("Wire1" in item or "LED1" in item for item in found.one_sided)
    text, _ = describe_file(path)
    assert "wire ends connected to nothing" in text and "one-sided connections" in text


def test_unconnected_pins_and_buses_from_definitions(tmp_path):
    bb = "breadboard"
    board_bb = [connector("connector0", bb, [connect("connector0", "301", "breadboardWire")])]
    fz = ('<?xml version="1.0" encoding="UTF-8"?>\n<module fritzingVersion="1.0.0">\n<instances>\n'
          + instance("MyBoardModuleID", "1", "U1", [view("breadboardView", bb, 0, 0, board_bb)]) + "\n"
          + instance("MyLEDModuleID", "2", "LED1", [view("breadboardView", bb, 0, 0, [
              connector("connector1", bb, [connect("connector1", "301", "breadboardWire")])])]) + "\n"
          + wire("301", "Wire1", "breadboardView", "breadboardWire", 64, [connect("connector0", "1", bb)],
                 [connect("connector1", "2", bb)])
          + "\n</instances>\n</module>\n")
    path = tmp_path / "board.fzz"
    write_fzz(path, fz, {"part.board.fzp": BOARD_FZP})
    sketch, _ = load_sketch(path)
    net = netlist(sketch)["breadboard"].nets
    # The GND bus joins connector1 to the wired connector0
    assert [labels(sketch, n) for n in net] == [{"U1.connector0 (GND)", "U1.connector1 (GND2)", "LED1.connector1 (anode)"}]
    found = checks(sketch)
    assert found.unconnected == {"U1": ["U1.connector2 (5V)"], "LED1": ["LED1.connector0 (cathode)"]}


def test_breadboard_strips_are_assumed_and_said_so(tmp_path):
    bb = "breadboard"
    fz = ('<?xml version="1.0" encoding="UTF-8"?>\n<module>\n<instances>\n'
          + instance("BreadboardModuleID", "9", "Breadboard1", [view("breadboardView", bb, 0, 0, [
              connector("pin3A", bb, [connect("connector0", "1", bb)]),
              connector("pin3C", bb, [connect("connector1", "2", bb)]),
              connector("pin3F", bb, [connect("connector0", "2", bb)])])]) + "\n"
          + instance("ResistorModuleID", "1", "R1", [view("breadboardView", bb, 0, 0, [
              connector("connector0", bb, [connect("pin3A", "9", bb)])]), view("schematicView", "schematic", 0, 0, [])])
          + "\n"
          + instance("LEDModuleID", "2", "LED1", [view("breadboardView", bb, 0, 0, [
              connector("connector1", bb, [connect("pin3C", "9", bb)]),
              connector("connector0", bb, [connect("pin3F", "9", bb)])]), view("schematicView", "schematic", 0, 0, [])])
          + "\n</instances>\n</module>\n")
    path = tmp_path / "strips.fz"
    path.write_text(fz, encoding="utf-8")
    sketch, _ = load_sketch(path)
    nets = netlist(sketch)
    # pin3A and pin3C share a strip (A-E); pin3F is on the other half
    assert [labels(sketch, n) for n in nets["breadboard"].nets] == [{"R1.connector0", "LED1.connector1"}]
    assert nets["breadboard"].assumed_strips == ["Breadboard1"]
    text, _ = describe_file(path)
    assert "ASSUMED from the pin names" in text and "Breadboards: Breadboard1" in text


def test_net_labels_join_schematic_nets(tmp_path):
    sch = "schematic"
    fz = ('<?xml version="1.0" encoding="UTF-8"?>\n<module>\n<instances>\n'
          + instance("ResistorModuleID", "1", "R1", [view("schematicView", sch, 0, 0, [
              connector("connector0", sch, [connect("connector0", "50", sch)])])]) + "\n"
          + instance("ResistorModuleID", "2", "R2", [view("schematicView", sch, 0, 0, [
              connector("connector0", sch, [connect("connector0", "51", sch)])])]) + "\n"
          + instance("NetLabelModuleID", "50", "VCC", [view("schematicView", sch, 0, 0, [
              connector("connector0", sch, [connect("connector0", "1", sch)])])], {"label": "VCC"}) + "\n"
          + instance("NetLabelModuleID", "51", "VCC", [view("schematicView", sch, 0, 0, [
              connector("connector0", sch, [connect("connector0", "2", sch)])])], {"label": "VCC"})
          + "\n</instances>\n</module>\n")
    path = tmp_path / "labels.fz"
    path.write_text(fz, encoding="utf-8")
    sketch, _ = load_sketch(path)
    assert [labels(sketch, n) for n in netlist(sketch)["schematic"].nets] == [{"R1.connector0", "R2.connector0"}]
    assert [r["refs"] for r in bom(sketch)] == [["R1", "R2"]]                       # labels are not BOM lines


def test_netlist_json_and_short_description(sketch_file):
    sketch, _ = load_sketch(sketch_file)
    data = netlist_dict(sketch)
    assert len(data["views"]["breadboard"]) == 2 and data["differences"]
    line = short_description(sketch_file)
    assert line.startswith("Fritzing sketch: 2 parts, 4 wires; nets breadboard 2, schematic 1, pcb 0")


# --------------------------------------------------------------------------- #
# Part files and the parts library
# --------------------------------------------------------------------------- #

def test_fzp_and_fzpz(tmp_path):
    fzp = tmp_path / "my_led.fzp"
    fzp.write_text(LED_FZP, encoding="utf-8")
    text, sketch = describe_file(fzp)
    assert sketch is None and "My Red LED [moduleId MyLEDModuleID]" in text and "connector1 (anode)" in text
    fzpz = tmp_path / "my_led.fzpz"
    with zipfile.ZipFile(fzpz, "w") as archive:
        archive.writestr("part.my_led.fzp", LED_FZP)
        archive.writestr("svg.breadboard.my_led.svg", "<svg/>")
    text, _ = describe_file(fzpz)
    assert "1 part definition(s), 1 SVG files" in text
    part = parse_fzp(LED_FZP.encode())
    assert part.connector("Anode").id == "connector1" and part.layer("pcb") == "copper0"


def make_library(root: Path) -> Path:
    (root / "core").mkdir(parents=True)
    (root / "core" / "my_led.fzp").write_text(LED_FZP, encoding="utf-8")
    (root / "core" / "resistor.fzp").write_text(LED_FZP.replace("MyLEDModuleID", "ResistorModuleID")
                                                .replace("My Red LED", "220Ω Resistor"), encoding="utf-8")
    return root


def test_parts_library_gives_core_definitions(tmp_path, sketch_file):
    library_dir = make_library(tmp_path / "fritzing-parts")
    assert parts_dirs(str(library_dir)) == [library_dir]
    assert parts_dirs("", auto_detect=False) == []
    library = load_library([library_dir])
    assert set(library.files) == {"MyLEDModuleID", "ResistorModuleID"}
    text, _ = describe_file(sketch_file, library)
    assert "Part definitions not in the file" not in text
    assert "1x 220Ω Resistor [ResistorModuleID] R1" in text


# --------------------------------------------------------------------------- #
# Hostile containers
# --------------------------------------------------------------------------- #

def test_zip_slip_refused(tmp_path):
    path = tmp_path / "evil.fzz"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("evil.fz", sample_fz())
        archive.writestr("../../outside.txt", "x")
    with pytest.raises(FritzingError, match="unsafe path"):
        load_sketch(path)


def test_zip_bomb_refused(tmp_path):
    path = tmp_path / "bomb.fzz"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("bomb.fz", sample_fz())
        archive.writestr("filler.bin", b"\0" * (80 * 1024 * 1024))
    with pytest.raises(FritzingError, match="too large|ratio"):
        load_sketch(path)


def test_hostile_xml_inside_a_fzz_refused(tmp_path):
    path = tmp_path / "xxe.fzz"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xxe.fz", '<?xml version="1.0"?><!DOCTYPE m [<!ENTITY e SYSTEM "file:///etc/passwd">]>'
                                   "<module><instances>&e;</instances></module>")
    with pytest.raises(FritzingError, match="DOCTYPE"):
        load_sketch(path)
    broken = tmp_path / "broken.fzz"
    broken.write_bytes(b"PK\x03\x04 not really a zip")
    with pytest.raises(FritzingError):
        load_sketch(broken)


def test_not_a_zip_member_listing_survives_bad_bundled_part(tmp_path):
    path = write_fzz(tmp_path / "badpart.fzz", sample_fz(), {"part.bad.fzp": "<module><unclosed></module>"})
    sketch, _ = load_sketch(path)
    assert any("bundled part part.bad.fzp not read" in p for p in sketch.problems)


# --------------------------------------------------------------------------- #
# Through the tools
# --------------------------------------------------------------------------- #

def make_context(services, conversation_id="fritzing"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def no_library(services):
    services.settings.fritzing.auto_detect_parts = False
    services.settings.fritzing.parts_dir = ""


def test_inspect_file_and_summarize_document_read_sketches(services, sketch_file):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    no_library(services)
    context = make_context(services)
    result = asyncio.run(InspectFileTool().run({"path": str(sketch_file)}, context))
    assert result.ok and "Netlist per view" in result.output and "NOT in schematic" in result.output
    assert [f.name for f in result.files] == ["blink_connections.png"]
    from PIL import Image
    with Image.open(result.files[0]) as image:
        assert image.size[0] == services.settings.fritzing.diagram_px
    assert "not Fritzing's" in result.output and "No Fritzing parts library found" in result.output
    summary = asyncio.run(SummarizeDocumentTool().run({"path": str(sketch_file)}, context))
    assert summary.ok and "Parts list (BOM" in summary.output


def test_inspect_file_refuses_hostile_sketch_clearly(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool

    path = tmp_path / "evil.fzz"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("../evil.fz", sample_fz())
    result = asyncio.run(InspectFileTool().run({"path": str(path)}, make_context(services)))
    assert not result.ok and "unsafe path" in result.output


def test_upload_description(services, sketch_file):
    from engine.api.routes.files.files import describe_fritzing_upload

    conversation = services.conversations.create_conversation(model="m")
    info = services.files.save_bytes(conversation["id"], "blink.fzz", sketch_file.read_bytes(), origin="upload")
    described = asyncio.run(describe_fritzing_upload(services, info))
    assert "Fritzing sketch: 2 parts" in (described.get("description") or "")
    services.settings.fritzing.describe_attachments = False
    other = services.files.save_bytes(conversation["id"], "again.fzz", sketch_file.read_bytes(), origin="upload")
    assert not asyncio.run(describe_fritzing_upload(services, other)).get("description")
    text = services.files.save_bytes(conversation["id"], "notes.txt", b"hello", origin="upload")
    services.settings.fritzing.describe_attachments = True
    assert not asyncio.run(describe_fritzing_upload(services, text)).get("description")

