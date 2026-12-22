"""
Where KiCad's own symbol libraries are found (engine/formats/cad/kicad_lib.kicad_symbol_dirs).

Live 2026-12-22, KiCad 10.0.9 flatpak: create_kicad_schematic refused "Device:R" ("KiCad's symbol libraries are not
on this computer"): the KiCad 9+ flatpak keeps them in a runtime of their own,
~/.local/share/flatpak/runtime/org.kicad.KiCad.Library.Symbols/<arch>/stable/active/files/symbols, not in the app.
"""

from __future__ import annotations

from engine.core.settings import CadSettings
from engine.formats.cad import kicad
from engine.formats.cad.kicad_lib import kicad_symbol_dirs, sources_from
from engine.formats.cad.kicad_write import create_schematic
from tests.support.samples.cad_samples import symbol_library

RUNTIME = ".local/share/flatpak/runtime/org.kicad.KiCad.Library.Symbols/{arch}/stable/active/files/symbols"


def _flatpak_symbols(home, arch="x86_64"):
    folder = home / RUNTIME.format(arch=arch)
    folder.mkdir(parents=True)
    (folder / "Device.kicad_sym").write_text(symbol_library(), encoding="utf-8")
    return folder


def test_the_flatpak_symbol_runtime_is_found(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in ("KICAD10_SYMBOL_DIR", "KICAD9_SYMBOL_DIR", "KICAD8_SYMBOL_DIR", "KICAD_SYMBOL_DIR"):
        monkeypatch.delenv(name, raising=False)
    folder = _flatpak_symbols(tmp_path, "aarch64")                       # any architecture folder
    assert folder in kicad_symbol_dirs()
    configured = tmp_path / "mine"
    configured.mkdir()
    assert kicad_symbol_dirs(str(configured))[0] == configured           # the setting first
    assert folder not in kicad_symbol_dirs(auto_detect=False)


def test_a_schematic_uses_the_flatpak_symbols(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    _flatpak_symbols(tmp_path)
    sources = sources_from(None, [], CadSettings(kicad_symbols_dir="", auto_detect_kicad=True))
    created = create_schematic({"components": [{"ref": "R1", "symbol": "Device:R", "value": "330"},
                                               {"ref": "D1", "symbol": "Device:LED"}],
                                "connections": [["R1.2", "D1.A"]], "nets": {"VCC": ["R1.1"], "GND": ["D1.K"]}},
                               sources, "blink")
    assert any("Device.kicad_sym" in source and "flatpak/runtime" in source for source in created.sources)
    path = tmp_path / "blink.kicad_sch"
    path.write_text(created.text, encoding="utf-8")
    nets = kicad.schematic_nets(kicad.read_schematic(kicad.load(path)))[0]
    assert {net.name: sorted(f"{p.ref}.{p.number}" for p in net.pins) for net in nets}["VCC"] == ["R1.1"]
