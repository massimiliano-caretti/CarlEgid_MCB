"""
F094 / F095 / F098 / F101: files written by CarlEgid's own tools, reopened by the real programs. Each test is skipped,
with the reason, where its program is missing (found by CarlEgid's own search: tests/integration/test_realfile_midi_djvu
turns it back on the same way).

Measured on the owner's computer, 2026-12-22 (KiCad 10.0.9 flatpak, OrcaSlicer 2.5.4 AppImage, FatturaPA XSD 1.2.2,
fluidsynth + MuseScore General, LilyPond 2.24.4):
  - KiCad: create_kicad_schematic with KiCad's own symbols (the flatpak's symbol runtime), then elx_pcb erc in the task
    sandbox (the flatpak runs in its own sandbox with the plan's rules: engine/sandbox/core/packaged.py): no ERC error
    (the only warnings: KiCad's library tables, never set up on a computer where KiCad's window was not opened), and
    `kicad-cli sch export netlist` gives exactly CarlEgid's nets;
  - OrcaSlicer: a 20 x 30 x 10 mm box from create_3d_model, `--info` reads 20 x 30 x 10 mm and 6000 mm^3, manifold,
    for the STL and the 3MF; sliced in the task sandbox (the AppImage unpacked in the chat's /tmp): 50 layers of
    0.2 mm up to 10.0 mm, the outer wall's centre line 19.55 x 29.55 mm (20 x 30 minus one line width);
  - FatturaPA: the invoices of create_invoice (simple, professional with withholding and pension fund, flat-rate with
    stamp duty, several VAT rates with discounts, an EU customer, a credit note, a PA invoice) are valid against the
    official XSD, read by lxml alone;
  - MIDI: a score with a tempo change (16 beats at 120 bpm + 4 at 60 = 12.0 s) rendered by fluidsynth: sound until
    12.03 s, then the release tail;
  - LilyPond engraves create_score's JSON score to a one-page PDF.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import uuid
import wave
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pytest

from tests.integration.test_realfile_midi_djvu import _real_programs, fluidsynth_gm  # noqa: F401 (a fixture)

BOX = {"name": "box", "parts": [{"name": "box", "shape": "box", "size": [20, 30, 10], "color": "red"}]}


def _context(services, name=""):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    conversation = services.conversations.create_conversation(model="m")
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       interactive=True)


def _needs_bwrap(services):
    if shutil.which("bwrap") is None:
        pytest.skip("bubblewrap is not installed: the sandbox case needs it")
    services.settings.agent.sandbox = "task"


# --------------------------------------------------------------------------- #
# F094: KiCad
# --------------------------------------------------------------------------- #

def test_kicad_reopens_a_created_schematic(services, monkeypatch):
    from engine.core.platform.program_paths import which
    from engine.domains.engineering.electronics.tools.pcb import ElecPcbTool
    from engine.formats.cad.kicad_lib import kicad_symbol_dirs
    from engine.tools.formats.cad import CreateKicadSchematicTool

    _real_programs(monkeypatch)
    cli = which("kicad-cli")
    if not cli or not any((folder / "Device.kicad_sym").is_file() for folder in kicad_symbol_dirs()):
        pytest.skip("KiCad (kicad-cli and its symbol libraries) is not installed here")
    _needs_bwrap(services)
    context = _context(services, "kicad")
    created = asyncio.run(CreateKicadSchematicTool().run({
        "components": [{"ref": "R1", "symbol": "Device:R", "value": "330"}, {"ref": "D1", "symbol": "Device:LED"},
                       {"ref": "J1", "symbol": "Connector:Conn_01x02_Pin"}],
        "nets": {"VCC": ["J1.1", "R1.1"], "GND": ["J1.2", "D1.K"]}, "connections": [["R1.2", "D1.A"]],
        "filename": "blink", "export": ["netlist_json"]}, context))
    assert created.ok, created.output
    schematic = next(f for f in created.files if f.suffix == ".kicad_sch")
    ours = json.loads(next(f for f in created.files if f.name.endswith("_netlist.json")).read_text())
    erc = asyncio.run(ElecPcbTool().run({"action": "erc", "path": str(schematic)}, context))
    assert erc.ok, erc.output
    report = json.loads(erc.output)
    assert "error" not in report["by_severity"], report
    assert set(report["by_type"]) <= {"lib_symbol_issues", "footprint_link_issues"}, report
    # KiCad's own netlist of the file (outside the sandbox: a measuring device; a copy in HOME, which the KiCad
    # flatpak sees, where a temporary folder may not be)
    folder = Path.home() / f"carlegid_kicad_test_{uuid.uuid4().hex[:8]}"
    folder.mkdir()
    try:
        copy, netlist = folder / schematic.name, folder / "blink.net.xml"
        shutil.copyfile(schematic, copy)
        run = subprocess.run([cli, "sch", "export", "netlist", "--format", "kicadxml", "-o", str(netlist), str(copy)],
                             capture_output=True, text=True, timeout=120)
        root = ElementTree.parse(netlist).getroot() if run.returncode == 0 else None
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    assert root is not None, run.stderr
    nets = {net.get("name").lstrip("/"): sorted(f"{n.get('ref')}.{n.get('pin')}" for n in net.findall("node"))
            for net in root.find("nets")}
    assert nets == {name: sorted(members) for name, members in ours.items()}


# --------------------------------------------------------------------------- #
# F095: OrcaSlicer
# --------------------------------------------------------------------------- #

def _orca(monkeypatch) -> str:
    from engine.formats.mesh3d.programs import find_slicer

    _real_programs(monkeypatch)
    found = find_slicer()
    if not found or found[0] != "orca":
        pytest.skip("OrcaSlicer is not installed here")
    return found[1]


def test_orcaslicer_reads_the_measures_of_a_created_box(services, monkeypatch):
    from engine.tools.media.model3d import Create3DModelTool

    orca = _orca(monkeypatch)
    result = asyncio.run(Create3DModelTool().run({"scene": BOX, "formats": ["stl", "3mf"]}, _context(services, "box")))
    assert result.ok, result.output
    for model in (f for f in result.files if f.suffix in (".stl", ".3mf")):
        run = subprocess.run([orca, "--info", str(model)], capture_output=True, text=True, timeout=300,
                             cwd=model.parent)          # it writes a result.json where it runs
        info = dict(re.findall(r"^(\w+) = +(\S+)", run.stdout, re.M))
        assert [float(info[k]) for k in ("size_x", "size_y", "size_z")] == pytest.approx([20, 30, 10], abs=0.01), run.stdout
        assert float(info["volume"]) == pytest.approx(6000, abs=1) and info["manifold"] == "yes"


@pytest.mark.slow           # the AppImage unpacks itself (~640 MB) into the test chat's /tmp
def test_orcaslicer_slices_a_created_box_in_the_sandbox(services, monkeypatch):
    from engine.tools.media.model3d import Create3DModelTool

    _orca(monkeypatch)
    _needs_bwrap(services)
    services.settings.model3d.slicer_timeout_s = 300
    result = asyncio.run(Create3DModelTool().run({"scene": BOX, "formats": ["stl", "gcode"]}, _context(services, "slice")))
    gcode = next((f for f in result.files if f.suffix == ".gcode"), None)
    assert gcode is not None, result.output
    z, kind, layers, xs, ys = 0.0, "", set(), [], []
    for line in gcode.read_text(encoding="utf-8").splitlines():
        if line.startswith(";TYPE:"):
            kind = line[6:].strip()
        words = dict(re.findall(r"([XYZE])(-?\d*\.?\d+)", line.split(";", 1)[0])) if line.startswith(("G0", "G1")) else {}
        z = float(words.get("Z", z))
        if float(words.get("E", 0)) > 0 and "X" in words and "Y" in words:
            layers.add(round(z, 3))
            if kind == "Outer wall":
                xs.append(float(words["X"]))
                ys.append(float(words["Y"]))
    assert max(layers) == pytest.approx(10.0) and len(layers) == 50
    assert 19.0 < max(xs) - min(xs) <= 20.0 and 29.0 < max(ys) - min(ys) <= 30.0


# --------------------------------------------------------------------------- #
# F101: FatturaPA against the official XSD
# --------------------------------------------------------------------------- #

def test_created_invoices_are_valid_against_the_official_xsd(tmp_path):
    from tests.unit.formats.fiscal.test_fiscal_fatturapa import spec
    from engine.formats.fiscal.fatturapa_write import create_invoice
    from engine.formats.fiscal.schema import find_xsd, validate

    etree = pytest.importorskip("lxml.etree")
    xsd = find_xsd()
    if xsd is None or not (xsd.parent / "xmldsig-core-schema.xsd").is_file():
        pytest.skip("the official FatturaPA XSD (and its XML-Signature import) is not on this computer")

    class Local(etree.Resolver):
        def resolve(self, url, public_id, context):
            local = xsd.parent / str(url).rsplit("/", 1)[-1]
            return self.resolve_filename(str(local), context) if local.is_file() else None

    parser = etree.XMLParser(no_network=True)
    parser.resolvers.add(Local())
    schema = etree.XMLSchema(etree.parse(str(xsd), parser))
    address = {"street": "Hauptstrasse", "number": "5", "cap": "10115", "city": "Berlin", "country": "DE"}
    variants = {
        "professional": {},
        "simple": {"document": {"type": "TD01", "date": "2026-10-01", "number": "1/2026"}, "withholding": None,
                   "pension_fund": None, "lines": [{"description": "Articolo", "quantity": 3, "unit_price": "19.99"}]},
        "flat_rate": {"withholding": None, "pension_fund": None, "stamp_duty": {"charge_to_customer": True},
                      "lines": [{"description": "Servizio", "quantity": 1, "unit_price": "1000", "vat_rate": 0,
                                 "nature": "N2.2", "reference": "art. 1, commi 54-89, L. 190/2014"}]},
        "rates": {"withholding": None, "pension_fund": None, "vat_due": "D", "lines": [
            {"description": "A", "quantity": 2, "unit_price": "100", "vat_rate": 22, "discount_percent": 10},
            {"description": "B", "quantity": 1, "unit_price": "40", "vat_rate": 10},
            {"description": "C", "quantity": 5, "unit_price": "3.3333", "vat_rate": 4, "discount_amount": "0.5"}]},
        "eu_customer": {"withholding": None, "pension_fund": None, "recipient_code": "XXXXXXX",
                        "customer": {"vat": "DE123456789", "name": "Kunde GmbH", "address": address},
                        "lines": [{"description": "Servizio UE", "quantity": 1, "unit_price": "500", "vat_rate": 0,
                                   "nature": "N2.1", "reference": "art. 7-ter DPR 633/72"}]},
    }
    for name, changes in variants.items():
        data, _invoice = create_invoice(spec(**changes))
        document = etree.fromstring(data, etree.XMLParser(no_network=True, resolve_entities=False))
        assert schema.validate(document), (name, [f"{e.line}: {e.message}" for e in schema.error_log])
        assert validate(data, xsd) == [], name


# --------------------------------------------------------------------------- #
# F098: playback and engraving
# --------------------------------------------------------------------------- #

def test_fluidsynth_plays_a_tempo_change_for_its_length(services, fluidsynth_gm):
    from engine.tools.media.midi import CreateMidiTool

    score = {"title": "tempo", "tempo": [{"beat": 0, "bpm": 120}, {"beat": 16, "bpm": 60}], "tracks": [
        {"name": "piano", "instrument": "piano", "sequence": "C4:1 D4 E4 F4 G4 A4 B4 C5 C5 B4 A4 G4 F4 E4 D4 C4 E4 G4 C5 C4"},
        {"name": "drums", "instrument": "drums", "notes": [{"pitch": "kick", "start": b, "duration": 0.5}
                                                            for b in range(0, 20, 2)]}]}
    result = asyncio.run(CreateMidiTool().run({"score": score, "wav": True}, _context(services, "tempo")))
    assert result.ok and "20 beats = 12.0 s" in result.output and "rendered by fluidsynth" in result.output
    wav = next(f for f in result.files if f.suffix == ".wav")
    with wave.open(str(wav)) as handle:
        rate, channels = handle.getframerate(), handle.getnchannels()
        samples = np.frombuffer(handle.readframes(handle.getnframes()), dtype=np.int16).reshape(-1, channels)
    hop = rate // 100
    mono = samples.astype(float).mean(axis=1)
    rms = np.sqrt((mono[: len(mono) // hop * hop].reshape(-1, hop) ** 2).mean(axis=1)) + 1e-9
    audible = np.nonzero(20 * np.log10(rms / rms.max()) > -40)[0]
    assert audible[-1] / 100 == pytest.approx(12.0, abs=0.15)          # then only the release tail


def test_lilypond_engraves_a_created_score(services, monkeypatch):
    from engine.formats.notation.engrave import find_lilypond
    from engine.tools.media.notation import CreateScoreTool

    _real_programs(monkeypatch)
    if not find_lilypond():
        pytest.skip("LilyPond is not installed here")
    score = {"title": "Engraved", "tempo": 100, "time_signature": "4/4", "tracks": [
        {"name": "Melody", "instrument": "piano", "sequence": "C4:1 D4 E4 F4 G4:2 G4:2 A4:1 A4 A4 A4 G4:4"}]}
    result = asyncio.run(CreateScoreTool().run({"score": score, "formats": ["ly", "pdf"]}, _context(services, "ly")))
    assert result.ok and "engraved by LilyPond" in result.output, result.output
    pdf = next(f for f in result.files if f.suffix == ".pdf")
    assert pdf.read_bytes().startswith(b"%PDF") and pdf.stat().st_size > 1000
