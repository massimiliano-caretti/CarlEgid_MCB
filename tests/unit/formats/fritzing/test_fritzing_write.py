"""
Writing Fritzing sketches (engine/formats/fritzing/writer/, edit_fritzing / create_fritzing): byte-preserving edits
(property, title, a breadboard wire, a schematic trace, a direct pcb connection, disconnect, remove_wire, note) with
the netlist changing accordingly and everything else unchanged; refusals (unknown parts / connectors / ops,
non-UTF-8); exports (BOM CSV, netlist JSON); new sketches only from verifiable parts (template, part files, a parts
library) with a clear refusal otherwise; the tools in the chat's outputs folder with the document policy; keyword-only
selection with byte-identical prompts for unrelated turns; a ChatRunner turn where a scripted model edits a sketch.
"""

from __future__ import annotations

import asyncio
import csv
import difflib
import io
import json
import zipfile
from pathlib import Path

import pytest

from engine.formats.fritzing import FritzingError
from engine.formats.fritzing.parts import load_library
from engine.formats.fritzing.sketch import checks, load_sketch, netlist
from engine.formats.fritzing.writer import bom_csv, create_sketch, edit_file, export, write_created
from tests.unit.formats.fritzing.test_fritzing_read import LED_FZP, make_context, make_library, no_library, sample_fz, write_fzz


@pytest.fixture()
def sketch_file(tmp_path) -> Path:
    return write_fzz(tmp_path / "blink.fzz", sample_fz())


def fz_bytes(path: Path) -> bytes:
    with zipfile.ZipFile(path) as archive:
        return archive.read(next(n for n in archive.namelist() if n.endswith(".fz")))


def net_labels(path: Path, view: str) -> list[set[str]]:
    sketch, _ = load_sketch(path)
    return [{sketch.connector_label(*e) for e in net} for net in netlist(sketch)[view].nets]


def only_insertions(before: bytes, after: bytes) -> bool:
    """Every line of `before` is still in `after`, in order: the edit only added lines."""
    matcher = difflib.SequenceMatcher(None, before.splitlines(), after.splitlines(), autojunk=False)
    return all(tag in ("equal", "insert") for tag, *_ in matcher.get_opcodes())


# --------------------------------------------------------------------------- #
# Edits
# --------------------------------------------------------------------------- #

def test_property_change_touches_only_that_value(sketch_file, tmp_path):
    target = tmp_path / "out.fzz"
    result = edit_file(sketch_file, [{"op": "set_property", "part": "R1", "name": "resistance", "value": "1kΩ"}], target)
    before, after = fz_bytes(sketch_file), fz_bytes(target)
    assert after == before.replace('value="220Ω"'.encode(), 'value="1kΩ"'.encode())
    assert result.log == ["R1: resistance '220Ω' -> '1kΩ'"] and result.diff == []
    sketch, _ = load_sketch(target)
    assert sketch.find("R1").properties["resistance"] == "1kΩ"
    # the other members are copied unchanged, in the same order
    with zipfile.ZipFile(sketch_file) as a, zipfile.ZipFile(target) as b:
        assert a.namelist() == b.namelist()
        assert all(a.read(n) == b.read(n) for n in a.namelist() if not n.endswith(".fz"))


def test_schematic_trace_closes_the_view_difference(sketch_file, tmp_path):
    target = tmp_path / "out.fzz"
    result = edit_file(sketch_file, [{"op": "connect", "from": "R1.connector0", "to": "LED1.cathode",
                                      "view": "schematic"}], target)
    assert result.log == ["schematic: new trace Wire5 R1.connector0 - LED1.connector0 (cathode)"]
    assert result.diff == ["schematic + net LED1.connector0 (cathode), R1.connector0"]
    assert {"R1.connector0", "LED1.connector0 (cathode)"} in net_labels(target, "schematic")
    assert only_insertions(fz_bytes(sketch_file), fz_bytes(target))
    sketch, _ = load_sketch(target)
    found = checks(sketch)
    assert not found.one_sided and not found.dangling_wire_ends
    trace = sketch.find("Wire5")
    assert trace.home_view == "schematic" and trace.geometry("schematic")["wireFlags"] == "128"
    from engine.formats.fritzing.sketch import view_differences
    assert not [d for d in view_differences(sketch, netlist(sketch)) if d["missing_in"] == "schematic"]


def test_breadboard_wire_and_direct_pcb_connection(sketch_file, tmp_path):
    target = tmp_path / "out.fzz"
    edit_file(sketch_file, [{"op": "connect", "from": "R1.connector0", "to": "LED1.anode"},
                            {"op": "connect", "from": "R1.connector1", "to": "LED1.connector1", "view": "pcb",
                             "direct": True}], target)
    breadboard = net_labels(target, "breadboard")
    assert {"R1.connector0", "R1.connector1", "LED1.connector0 (cathode)", "LED1.connector1 (anode)"} in breadboard
    assert net_labels(target, "pcb") == [{"R1.connector1", "LED1.connector1 (anode)"}]
    sketch, _ = load_sketch(target)
    assert not checks(sketch).one_sided
    assert only_insertions(fz_bytes(sketch_file), fz_bytes(target))


def test_already_connected_changes_nothing(sketch_file, tmp_path):
    target = tmp_path / "out.fzz"
    result = edit_file(sketch_file, [{"op": "connect", "from": "R1.connector1", "to": "LED1.anode"}], target)
    assert "already connected" in result.log[0] and fz_bytes(target) == fz_bytes(sketch_file)


def test_disconnect_removes_the_wire_and_its_connects(sketch_file, tmp_path):
    target = tmp_path / "out.fzz"
    result = edit_file(sketch_file, [{"op": "disconnect", "from": "R1.connector1", "to": "LED1.anode",
                                      "view": "breadboard"}], target)
    assert "wire Wire1 removed" in result.log[0]
    assert {"R1.connector1", "LED1.connector1 (anode)"} not in net_labels(target, "breadboard")
    data = fz_bytes(target)
    assert b'modelIndex="101"' not in data
    sketch, _ = load_sketch(target)
    assert not checks(sketch).one_sided and sketch.find("Wire1") is None


def test_disconnect_through_a_chain_points_to_remove_wire(sketch_file, tmp_path):
    with pytest.raises(FritzingError, match="remove_wire"):
        edit_file(sketch_file, [{"op": "disconnect", "from": "R1.connector0", "to": "LED1.cathode",
                                 "view": "breadboard"}], tmp_path / "out.fzz")
    assert not (tmp_path / "out.fzz").exists()
    result = edit_file(sketch_file, [{"op": "remove_wire", "wire": "Wire2"}], tmp_path / "out.fzz")
    assert {"R1.connector0", "LED1.connector0 (cathode)"} not in net_labels(tmp_path / "out.fzz", "breadboard")
    assert any("dangling wire ends: Wire3 end connector0" in w for w in result.warnings)


def test_title_and_note(sketch_file, tmp_path):
    target = tmp_path / "out.fzz"
    edit_file(sketch_file, [{"op": "set_title", "part": "R1", "title": "R_led"},
                            {"op": "add_note", "text": "Use a 5 V supply <here>"}], target)
    sketch, _ = load_sketch(target)
    assert sketch.find("R_led") is not None and sketch.find("R1") is None
    notes = [i.text for i in sketch.instances if i.kind == "note"]
    assert "Use a 5 V supply <here>" in notes


@pytest.mark.parametrize("operation, message", [
    ({"op": "explode"}, "unknown op"),
    ({"op": "set_property", "part": "R9", "name": "resistance", "value": "1"}, "no part titled"),
    ({"op": "connect", "from": "R1.connector7", "to": "LED1.anode"}, "cannot be verified"),
    ({"op": "connect", "from": "R1.connector0", "to": "LED1.gate"}, "has no connector 'gate'"),
    ({"op": "connect", "from": "R1.connector0", "to": "LED1.anode", "view": "pcbx"}, "unknown view"),
    ({"op": "remove_wire", "wire": "R1"}, "not a wire"),
])
def test_bad_operations_are_refused_and_nothing_is_written(sketch_file, tmp_path, operation, message):
    with pytest.raises(FritzingError, match=message):
        edit_file(sketch_file, [operation], tmp_path / "out.fzz")
    assert not (tmp_path / "out.fzz").exists()


def test_swapping_property_is_warned(sketch_file, tmp_path):
    result = edit_file(sketch_file, [{"op": "set_property", "part": "LED1", "name": "package", "value": "3 mm"}],
                       tmp_path / "out.fzz")
    assert "Inspector" in result.log[0]


def test_non_utf8_sketch_not_edited(tmp_path):
    path = tmp_path / "latin.fz"
    path.write_bytes(sample_fz().replace('encoding="UTF-8"', 'encoding="ISO-8859-1"').replace("Ω", "").encode("latin-1"))
    with pytest.raises(FritzingError, match="only UTF-8"):
        edit_file(path, [{"op": "set_title", "part": "R1", "title": "X"}], tmp_path / "out.fz")


def test_bare_fz_edit(tmp_path):
    path = tmp_path / "plain.fz"
    path.write_text(sample_fz(), encoding="utf-8")
    edit_file(path, [{"op": "set_property", "part": "R1", "name": "resistance", "value": "330Ω"}], tmp_path / "o.fz")
    assert "330Ω" in (tmp_path / "o.fz").read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# Exports
# --------------------------------------------------------------------------- #

def test_exports(sketch_file, tmp_path):
    sketch, _ = load_sketch(sketch_file)
    rows = list(csv.reader(io.StringIO(bom_csv(sketch))))
    assert rows[0][:4] == ["Count", "References", "Part", "Module ID"]
    assert rows[1][:4] == ["1", "LED1", "My Red LED", "MyLEDModuleID"] and "color=Red (633nm)" in rows[1][4]
    assert rows[2][:4] == ["1", "R1", "ResistorModuleID", "ResistorModuleID"] and rows[2][5] == "not in the file"
    files = export(sketch, ["bom_csv", "netlist_txt", "netlist_json"], tmp_path, "blink")
    assert [f.name for f in files] == ["blink_bom.csv", "blink_netlist.txt", "blink_netlist.json"]
    data = json.loads(files[2].read_text(encoding="utf-8"))
    assert len(data["views"]["breadboard"]) == 2
    assert "[differences between views]" in files[1].read_text(encoding="utf-8")
    with pytest.raises(FritzingError):
        export(sketch, ["gerber"], tmp_path, "blink")


# --------------------------------------------------------------------------- #
# Creation
# --------------------------------------------------------------------------- #

def test_unknown_parts_are_refused_never_invented(tmp_path):
    with pytest.raises(FritzingError) as error:
        create_sketch({"parts": [{"ref": "R1", "module": "ResistorModuleID"}]}, "new")
    assert "cannot be verified" in str(error.value) and "none is available now" in str(error.value)
    library = load_library([make_library(tmp_path / "parts")])
    with pytest.raises(FritzingError, match="did you mean ResistorModuleID"):
        create_sketch({"parts": [{"ref": "R1", "module": "ResistorModuleId"}]}, "new", library=library)


def test_create_from_the_parts_of_a_template(sketch_file, tmp_path):
    spec = {"title": "Two LEDs", "parts": [{"ref": "R1", "from": "R1", "properties": {"resistance": "330Ω"}},
                                           {"ref": "D1", "from": "LED1"}, {"ref": "D2", "from": "LED1"}],
            "connections": [["R1.connector1", "D1.anode"], ["D1.cathode", "D2.anode"], {"from": "D2.cathode",
                                                                                         "to": "R1.connector0"}],
            "notes": ["Generated test"]}
    created = create_sketch(spec, "two_leds", template=sketch_file)
    target = write_created(created, tmp_path / "two_leds.fzz")
    with zipfile.ZipFile(target) as archive:
        assert set(archive.namelist()) == {"two_leds.fz", "part.my_led.fzp", "svg.breadboard.my_led.svg"}
    sketch, _ = load_sketch(target)
    assert sketch.find("R1").properties["resistance"] == "330Ω"
    assert sketch.find("R1").path == ":/resources/parts/core/resistor.fzp" and sketch.find("D1").module == "MyLEDModuleID"
    nets = [{sketch.connector_label(*e) for e in n} for n in netlist(sketch)["breadboard"].nets]
    assert {"R1.connector1", "D1.connector1 (anode)"} in nets and {"D1.connector0 (cathode)", "D2.connector1 (anode)"} in nets
    assert netlist(sketch)["schematic"].nets == []           # ratsnest only: to route in Fritzing
    found = checks(sketch)
    assert not found.one_sided and not found.dangling_wire_ends and not found.missing_targets
    assert any(i.kind == "note" and i.text == "Generated test" for i in sketch.instances)
    assert sketch.version == "0.9.6b.2021"


def test_create_refuses_connectors_the_template_cannot_verify(sketch_file):
    with pytest.raises(FritzingError, match="not verifiable"):
        create_sketch({"parts": [{"ref": "R1", "from": "R1"}, {"ref": "R2", "from": "R1"}],
                       "connections": [["R1.connector5", "R2.connector0"]]}, "x", template=sketch_file)
    with pytest.raises(FritzingError, match="no such connector"):
        create_sketch({"parts": [{"ref": "D1", "from": "LED1"}, {"ref": "R2", "from": "R1"}],
                       "connections": [["D1.gate", "R2.connector0"]]}, "x", template=sketch_file)


def test_create_from_part_files_and_library(tmp_path):
    fzpz = tmp_path / "my_led.fzpz"
    with zipfile.ZipFile(fzpz, "w") as archive:
        archive.writestr("part.my_led.fzp", LED_FZP)
        archive.writestr("svg.breadboard.my_led.svg", "<svg/>")
    library = load_library([make_library(tmp_path / "parts")])
    created = create_sketch({"parts": [{"ref": "D1", "module": "MyLEDModuleID"}, {"ref": "R1", "module": "ResistorModuleID",
                                                                                 "properties": {"resistance": "1kΩ"}}],
                             "connections": [["D1.anode", "R1.anode"]]}, "lib", part_files=[fzpz], library=library)
    assert "part.my_led.fzp" in created.files and any("parts library" in line for line in created.log)
    target = write_created(created, tmp_path / "lib.fzz")
    sketch, _ = load_sketch(target, library)
    assert [{sketch.connector_label(*e) for e in n} for n in netlist(sketch)["breadboard"].nets] == \
        [{"D1.connector1 (anode)", "R1.connector1 (anode)"}]


# --------------------------------------------------------------------------- #
# The tools
# --------------------------------------------------------------------------- #

def test_edit_tool_writes_a_new_file_in_outputs(services, sketch_file):
    from engine.tools.formats.fritzing import EditFritzingTool

    no_library(services)
    context = make_context(services)
    original = sketch_file.read_bytes()
    arguments = {"path": str(sketch_file), "operations": [{"op": "set_property", "part": "R1", "name": "resistance",
                                                           "value": "1kΩ"}], "export": ["bom_csv"]}
    result = asyncio.run(EditFritzingTool().run(arguments, context))
    assert result.ok, result.output
    assert [f.name for f in result.files] == ["blink_edited.fzz", "blink_edited_bom.csv"]
    assert all(f.parent == context.workspace / "outputs" for f in result.files)
    assert sketch_file.read_bytes() == original
    assert "not opened in Fritzing" in result.output and "Netlist changes:" in result.output
    again = asyncio.run(EditFritzingTool().run(arguments, context))
    assert again.files[0].name == "blink_edited_2.fzz"
    failed = asyncio.run(EditFritzingTool().run({"path": str(sketch_file), "operations": [{"op": "nope"}]}, context))
    assert not failed.ok and "unknown op" in failed.output
    only_export = asyncio.run(EditFritzingTool().run({"path": str(sketch_file), "export": ["netlist_json"]}, context))
    assert only_export.ok and [f.name for f in only_export.files] == ["blink_netlist.json"]


def test_create_tool(services, sketch_file):
    from engine.tools.formats.fritzing import CreateFritzingTool

    no_library(services)
    context = make_context(services)
    refused = asyncio.run(CreateFritzingTool().run({"parts": [{"ref": "U1", "module": "ArduinoUnoModuleID"}]}, context))
    assert not refused.ok and "cannot be verified" in refused.output
    result = asyncio.run(CreateFritzingTool().run({"template": str(sketch_file), "filename": "copy",
                                                   "parts": [{"ref": "R1", "from": "R1"}, {"ref": "D1", "from": "LED1"}],
                                                   "connections": [["R1.connector1", "D1.anode"]]}, context))
    assert result.ok, result.output
    assert result.files[0].name == "copy.fzz" and "ratsnest" in result.output and "not opened in Fritzing" in result.output


def test_registered_with_the_document_policy(services):
    for name in ("edit_fritzing", "create_fritzing"):
        tool = services.tools.get(name)
        assert tool is not None and tool.group == "documents"
        assert services.permissions.policy_for(name) == services.permissions.policy_for("create_document") == "auto"


def test_settings_defaults(services):
    settings = services.settings.fritzing
    assert settings.describe_attachments is True and settings.diagram_px == 1000


# --------------------------------------------------------------------------- #
# Tool selection: keyword only, unrelated prompts byte-identical
# --------------------------------------------------------------------------- #

class SameVector:
    """Every text gets the same embedding: every tool scores 1.0, the strongest possible semantic pull."""

    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text, conversation_id=None, coding=False):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(registry, SameVector(), "embed-model")
    return asyncio.run(selector.select(text, computer_access=True, conversation_id=conversation_id, coding=coding))


FRITZING_TOOLS = {"edit_fritzing", "create_fritzing"}


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?",
                                  "summarize this pdf report", "add a circuit breaker to the HTTP client",
                                  "c'è stato un cortocircuito in cucina"])
@pytest.mark.parametrize("coding", [False, True])
def test_unrelated_turns_send_byte_identical_tools(text, coding):
    from engine.agents.tool_choice.tool_selector import CORE_TOOLS
    from engine.tools.framework.registry import ToolRegistry, default_tools

    assert not FRITZING_TOOLS & set(CORE_TOOLS)
    with_tools = selected(ToolRegistry(), text, "c1", coding)
    without = selected(ToolRegistry([t for t in default_tools() if t.name not in FRITZING_TOOLS]), text, "c1", coding)
    assert not FRITZING_TOOLS & {t.name for t in with_tools}
    assert json.dumps([t.schema() for t in with_tools]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["open my Fritzing sketch", "change R1 in blink.fzz", "disegna il circuito con un LED",
                                  "fammi lo schema elettrico", "wire it on the breadboard", "export the netlist",
                                  "un circuit avec une LED", "Schaltplan für eine LED", "un circuito con resistencia",
                                  "电路图", "import my part.fzpz"])
def test_fritzing_requests_get_the_tools(text):
    from engine.tools.framework.registry import ToolRegistry

    names = {t.name for t in selected(ToolRegistry(), text)}
    assert FRITZING_TOOLS | {"inspect_file"} <= names


# --------------------------------------------------------------------------- #
# Multi-turn through the ChatRunner
# --------------------------------------------------------------------------- #

def test_chat_turn_where_the_model_edits_a_sketch(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    no_library(services)
    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("inspect_file"), services.tools.get("edit_fritzing")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        folder = services.files.conversation_dir(conversation["id"])
        folder.mkdir(parents=True, exist_ok=True)
        sketch = write_fzz(folder / "blink.fzz", sample_fz())
        fake.scripts = [call("inspect_file", path=str(sketch)),
                        {"message": {"content": "R1 and LED1 are wired in breadboard; the schematic misses one net."},
                         "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                               language="en", message="What is in blink.fzz?")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        fake.scripts = [call("edit_fritzing", path=str(sketch), operations=[
                            {"op": "set_property", "part": "R1", "name": "resistance", "value": "1kΩ"},
                            {"op": "connect", "from": "R1.connector0", "to": "LED1.cathode", "view": "schematic"}]),
                        {"message": {"content": "Done: R1 is 1kΩ and the schematic now matches."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                                language="en",
                                                                message="Make R1 1kΩ and fix the schematic")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second

    conversation, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"]
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert "NOT in schematic" in tool_messages[0]["content"]
    assert "schematic + net LED1.connector0 (cathode), R1.connector0" in tool_messages[1]["content"]
    names = {a.get("name") for m in services.conversations.list_messages(conversation["id"])
             for a in (m.get("attachments") or [])}
    assert {"blink_connections.png", "blink_edited.fzz"} <= names
    # the second turn's request carries the first turn's tool result unchanged (earlier messages are never edited)
    assert any("NOT in schematic" in str(m.get("content")) for m in fake.calls[-2])


# --------------------------------------------------------------------------- #
# Splicing corner cases
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("source", [
    b"<a>\n    <b/>\n</a>",                 # end tag on its own line: the child lines up with its sibling
    b"<a/>",                              # empty element: opened and closed around the child
    b"<a><b/></a>",                       # everything on one line
    b"<a>\n</a>",
])
def test_append_child_keeps_the_document_well_formed(source):
    from engine.formats.fritzing.writer import Splicer, append_child
    from engine.formats.fritzing.xmlsafe import parse

    splicer = Splicer(source)
    append_child(splicer, parse(source), ["<c>", "    <d/>", "</c>"])
    result = splicer.apply()
    root = parse(result)
    assert root.children[-1].tag == "c" and root.children[-1].children[0].tag == "d"
    if source.startswith(b"<a>\n    <b/>"):
        assert result == b"<a>\n    <b/>\n    <c>\n        <d/>\n    </c>\n</a>"


def test_direct_connection_into_an_empty_view_element(tmp_path):
    original = ('<pcbView layer="copper0">\n                <geometry z="2.5" x="100" y="100"/>\n'
                '            </pcbView>')
    fz = sample_fz()
    assert original in fz
    path = tmp_path / "empty.fz"
    path.write_text(fz.replace(original, '<pcbView layer="copper0"/>'), encoding="utf-8")
    edit_file(path, [{"op": "connect", "from": "R1.connector0", "to": "LED1.connector0", "view": "pcb", "direct": True}],
              tmp_path / "out.fz")
    assert net_labels(tmp_path / "out.fz", "pcb") == [{"R1.connector0", "LED1.connector0"}]
    sketch, _ = load_sketch(tmp_path / "out.fz")
    assert not checks(sketch).one_sided
