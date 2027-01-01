"""
L5.3c: the kicad-cli paths of elx_pcb (engine/domains/engineering/electronics/tools/pcb.py) with a fake sandbox that
writes what kicad-cli would (ERC / DRC reports, Gerber + drill folders, the fab zip, pos / step / render files) and
the failure messages when it writes nothing; the enclosure without a board and the wrong-file refusals. Also the
datasheet reader (engine/domains/engineering/electronics/datasheet.py): PDF text via a fake pypdf reader, sections,
absolute-maximum limits parsed into SI numbers and the circuit check against them.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.domains.engineering.electronics import ElectronicsError, datasheet
from tests.unit.domains.engineering.electronics.test_electronics_agent import _context, _fake_programs, _run


def _kicad_writes(monkeypatch, write: bool = True, code: int = 0):
    """A fake kicad-cli: writes the file / folder named after -o, returns `code`; records each command."""
    from engine.domains.engineering.electronics import tools as electronics_tools

    _fake_programs(monkeypatch)
    commands = []

    async def fake(context, command, readable, writable, timeout_s, label, network=False, require_isolation=""):
        commands.append(command)
        out = command[command.index("-o") + 1]
        if write:
            if out.endswith("/"):
                kind = command[3]
                Path(out, f"board-{kind}.gbr" if kind == "gerbers" else "board.drl").write_text(kind)
            elif out.endswith(".json"):
                Path(out).write_text(json.dumps({
                    "source": "board.kicad_pcb", "kicad_version": "9.0",
                    "violations": [{"severity": "warning", "type": "silk_overlap", "description": "silk",
                                    "items": [{"description": "R1"}]},
                                   {"severity": "error", "type": "clearance", "description": "too close"}],
                    "unconnected_items": [{}]}))
            else:
                Path(out).write_bytes(b"data")
        return SimpleNamespace(code=code, output="kicad says no" if code else "")

    monkeypatch.setattr(electronics_tools.common, "_sandboxed", fake)
    return commands


def _board(tmp_path) -> Path:
    board = tmp_path / "board.kicad_pcb"
    board.write_text("(kicad_pcb)")
    return board


# --------------------------------------------------------------------------- #
# kicad-cli actions
# --------------------------------------------------------------------------- #

def test_drc_report_is_summarised(services, tmp_path, monkeypatch):
    from engine.domains.engineering.electronics.tools import ElecPcbTool

    commands = _kicad_writes(monkeypatch)
    context, _ = _context(services)
    result = _run(ElecPcbTool(), {"action": "drc", "path": str(_board(tmp_path))}, context)
    data = json.loads(result.output)
    assert result.ok and data["violations"] == 2 and data["by_severity"] == {"warning": 1, "error": 1}
    assert data["first"][0]["type"] == "clearance" and data["unconnected_items"] == 1 and not data["clean"]
    assert commands[0][1:3] == ["pcb", "drc"] and result.files[0].suffix == ".json"


def test_erc_without_a_report_fails_with_the_output(services, tmp_path, monkeypatch):
    from engine.domains.engineering.electronics.tools import ElecPcbTool

    _kicad_writes(monkeypatch, write=False, code=1)
    context, _ = _context(services)
    sch = tmp_path / "blink.kicad_sch"
    sch.write_text("(kicad_sch)")
    result = _run(ElecPcbTool(), {"action": "erc", "path": str(sch)}, context)
    assert not result.ok and "kicad-cli erc failed: kicad says no" in result.output


def test_package_zips_gerbers_and_drill(services, tmp_path, monkeypatch):
    from engine.domains.engineering.electronics.tools import ElecPcbTool

    commands = _kicad_writes(monkeypatch)
    context, _ = _context(services)
    board = _board(tmp_path)
    result = _run(ElecPcbTool(), {"action": "package", "path": str(board)}, context)
    data = json.loads(result.output)
    assert result.ok and data["files"] == ["board-gerbers.gbr", "board.drl"] and data["zip"].endswith(".zip")
    with zipfile.ZipFile(data["zip"]) as archive:
        assert sorted(archive.namelist()) == ["board-gerbers.gbr", "board.drl"]
    assert [c[3] for c in commands] == ["gerbers", "drill"] and board.read_text() == "(kicad_pcb)"
    gerbers = json.loads(_run(ElecPcbTool(), {"action": "gerbers", "path": str(board)}, context).output)
    assert "zip" not in gerbers and gerbers["files"] == ["board-gerbers.gbr"]


def test_gerbers_failure_stops(services, tmp_path, monkeypatch):
    from engine.domains.engineering.electronics.tools import ElecPcbTool

    _kicad_writes(monkeypatch, code=2)
    context, _ = _context(services)
    result = _run(ElecPcbTool(), {"action": "package", "path": str(_board(tmp_path))}, context)
    assert not result.ok and "kicad-cli gerbers failed" in result.output


@pytest.mark.parametrize("action,suffix", [("pos", ".csv"), ("step", ".step"), ("render", ".png")])
def test_single_file_exports(services, tmp_path, monkeypatch, action, suffix):
    from engine.domains.engineering.electronics.tools import ElecPcbTool

    _kicad_writes(monkeypatch)
    context, _ = _context(services)
    result = _run(ElecPcbTool(), {"action": action, "path": str(_board(tmp_path))}, context)
    assert result.ok and json.loads(result.output)["written"].endswith(suffix) and result.files[0].suffix == suffix


def test_render_failure_names_kicad_9(services, tmp_path, monkeypatch):
    from engine.domains.engineering.electronics.tools import ElecPcbTool

    _kicad_writes(monkeypatch, write=False, code=1)
    context, _ = _context(services)
    result = _run(ElecPcbTool(), {"action": "render", "path": str(_board(tmp_path))}, context)
    assert not result.ok and "KiCad 9 or later" in result.output
    step = _run(ElecPcbTool(), {"action": "step", "path": str(_board(tmp_path))}, context)
    assert not step.ok and "KiCad 9" not in step.output


def test_unknown_action_and_missing_cli(services, tmp_path, monkeypatch):
    from engine.domains.engineering.electronics import tools as electronics_tools
    from engine.domains.engineering.electronics.tools import ElecPcbTool

    _kicad_writes(monkeypatch)
    context, _ = _context(services)
    tool = ElecPcbTool()
    unknown = asyncio_run(tool.run_async({"action": "teleport", "path": str(_board(tmp_path))}, context))
    assert isinstance(unknown, ElectronicsError) and "unknown action" in str(unknown)
    monkeypatch.setattr(electronics_tools.common, "_program", lambda context, key, configured="": ("", "no kicad"))
    missing = asyncio_run(tool.run_async({"action": "drc", "path": str(_board(tmp_path))}, context))
    assert isinstance(missing, ElectronicsError) and "no kicad" in str(missing)


def asyncio_run(coroutine):
    """The raised error of a coroutine (or its result)."""
    import asyncio

    try:
        return asyncio.run(coroutine)
    except ElectronicsError as exc:
        return exc


# --------------------------------------------------------------------------- #
# Python actions without kicad-cli
# --------------------------------------------------------------------------- #

def test_enclosure_without_a_board(services):
    from engine.domains.engineering.electronics.tools import ElecPcbTool

    context, _ = _context(services)
    result = _run(ElecPcbTool(), {"action": "enclosure", "width_mm": 60, "depth_mm": 40}, context)
    data = json.loads(result.output)
    assert result.ok and data["height_source"] == "default 15 mm" and result.files[0].name.startswith("board_enclosure")
    # the outer box is the board plus clearance and two walls on each side: wider than 60 x 40
    assert data["outer_mm"][0] > 60 and data["outer_mm"][1] > 40


def test_fab_check_needs_a_board_and_a_pcb_file(services, tmp_path):
    from engine.domains.engineering.electronics.tools import ElecPcbTool
    from tests.support.samples import cad_samples

    context, _ = _context(services)
    no_path = _run(ElecPcbTool(), {"action": "fab_check"}, context)
    assert not no_path.ok and "the .kicad_pcb" in no_path.output
    schematic = cad_samples.write(tmp_path / "blink.kicad_sch", cad_samples.blink_schematic())
    wrong = _run(ElecPcbTool(), {"action": "fab_check", "path": str(schematic)}, context)
    assert not wrong.ok and "a KiCad board (.kicad_pcb) is needed" in wrong.output
    board = cad_samples.write(tmp_path / "board.kicad_pcb", cad_samples.board())
    estimated = json.loads(_run(ElecPcbTool(), {"action": "enclosure", "path": str(board)}, context).output)
    assert estimated["height_source"].startswith("estimated from the footprints")


# --------------------------------------------------------------------------- #
# Datasheets
# --------------------------------------------------------------------------- #

PAGE_1 = """ATmega328P datasheet
Contents
Absolute Maximum Ratings ........ 12
Pin Configurations
Pin 1: PC6 RESET
Pin 2: PD0 RXD
"""
PAGE_2 = """1 Absolute Maximum Ratings
Operating Temperature -55 to +125 °C
Voltage on any Pin except RESET -0.5 V to VCC + 0.5 V
Maximum Operating Voltage 6.0 V
Supply voltage VCC 6.0 V
DC Current per I/O Pin 40.0 mA
Total current 200.0 mA
Power dissipation 1,5 W
Junction temperature 150 °C
A line with nothing measurable
2 Electrical Characteristics
VIL input low voltage 0.3 V
VIH input high voltage 0.6 V
"""


class FakeReader:
    pages_text = [PAGE_1, PAGE_2]

    def __init__(self, path, strict=False):
        if "broken" in path:
            from pypdf.errors import PdfReadError
            raise PdfReadError("EOF marker not found")
        self.pages = [SimpleNamespace(extract_text=lambda t=t: t) for t in self.pages_text]


@pytest.fixture
def fake_pypdf(monkeypatch):
    import pypdf

    monkeypatch.setattr(pypdf, "PdfReader", FakeReader)
    return FakeReader


def test_pdf_pages_errors(fake_pypdf, tmp_path, monkeypatch):
    with pytest.raises(ElectronicsError, match="cannot be read"):
        datasheet.pdf_pages(tmp_path / "broken.pdf")
    monkeypatch.setattr(FakeReader, "pages_text", ["", "   "])
    with pytest.raises(ElectronicsError, match="no text"):
        datasheet.pdf_pages(tmp_path / "scan.pdf")


def test_read_finds_sections_after_the_contents(fake_pypdf, tmp_path):
    result = datasheet.read(tmp_path / "atmega.pdf")
    found = result["sections"]
    assert result["pages"] == 2 and result["file"] == "atmega.pdf"
    # the "...... 12" table-of-contents line is skipped: the real section is on page 2
    assert found["absolute_maximum"]["page"] == 2
    assert found["absolute_maximum"]["lines"][-1] == "A line with nothing measurable"    # stops at section 2
    assert found["pins"]["page"] == 1 and found["electrical"]["page"] == 2
    by_kind = {item["kind"]: item for item in result["limits"]}
    assert by_kind["pin_voltage"]["above_supply"] == 0.5
    assert by_kind["supply_voltage"]["max"] == 6.0
    assert by_kind["pin_current"]["max"] == pytest.approx(0.040)          # 40 mA -> A
    assert by_kind["total_current"]["max"] == pytest.approx(0.200)
    assert by_kind["power"]["max"] == 1.5                                 # decimal comma read
    assert by_kind["junction_temperature"]["max"] == 150
    assert by_kind["operating_temperature"]["max"] == 125


def test_read_without_absolute_maximum(fake_pypdf, tmp_path, monkeypatch):
    monkeypatch.setattr(FakeReader, "pages_text", ["Pinout\nPin 1 VCC\nPin 2 GND\n"])
    result = datasheet.read(tmp_path / "x.pdf")
    assert "limits" not in result and "Absolute Maximum" in result["note"]


def test_check_against_the_limits():
    found = datasheet.limits(PAGE_2.splitlines()[1:])
    problems = {p["kind"]: p for p in datasheet.check(found, {
        "supply_voltage": 5.0, "pin_voltage": 5.6, "pin_current": 0.038, "power": 0.5, "frequency": 16e6})}
    # pin limit VCC + 0.5 = 5.5 V: 5.6 V exceeds; 38 mA is within 10 % of 40 mA; 0.5 W of 1.5 W is fine
    assert problems["pin_voltage"]["absolute_max"] == 5.5 and problems["pin_voltage"]["status"].startswith("EXCEEDS")
    assert "no margin" in problems["pin_current"]["status"] and problems["power"]["status"] == "ok"
    assert problems["supply_voltage"]["status"] == "ok"
    assert problems["frequency"]["status"] == "no limit found in the datasheet text"
    relative_only = datasheet.check(found, {"pin_voltage": 3.3})
    assert "give supply_voltage" in relative_only[0]["status"]


def test_sections_stop_at_max_lines():
    page = "Absolute Maximum Ratings\n" + "\n".join(f"Supply voltage {n} V" for n in range(60))
    found = datasheet.sections([page], max_lines=5)
    assert len(found["absolute_maximum"]["lines"]) == 5
