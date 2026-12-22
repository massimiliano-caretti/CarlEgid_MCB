"""
Slicer programs (engine/formats/mesh3d/programs.py): the kind of a configured or found slicer (CuraEngine also under its
Debian name cura-engine and as the cura-slicer snap's launcher, never taken for PrusaSlicer), the program inside a
snap that the sandbox can run, CuraEngine's definition / extruder search path and library folders, the model centred
on the bed, and the {setting} placeholders CuraEngine leaves in the start / end G-code. All on fake files: the real
snap is exercised by tests/integration/test_realfile_slicer.py.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from engine.formats.mesh3d import programs


def _program(folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o755)
    return path


def _fake_snap(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    """/snap/bin/cura-slicer.cura-engine -> .../usr/bin/snap, and the snap cura-slicer with revision 192."""
    snap_command = _program(tmp_path / "usr" / "bin", "snap")
    snap_bin = tmp_path / "snap" / "bin"
    snap_bin.mkdir(parents=True)
    launcher = snap_bin / "cura-slicer.cura-engine"
    launcher.symlink_to(snap_command)
    revision = tmp_path / "snap" / "cura-slicer" / "192"
    inner = _program(revision / "usr" / "bin", "CuraEngine")
    (revision / "meta").mkdir()
    (revision / "meta" / "snap.yaml").write_text(
        "name: cura-slicer\napps:\n  cura:\n    command: usr/bin/cura\n  cura-engine:\n    command: usr/bin/CuraEngine\n"
        "    command-chain:\n    - snap/command-chain/snapcraft-runner\n")
    (revision / "usr" / "lib" / "x86_64-linux-gnu").mkdir(parents=True)
    resources = revision / "usr" / "share" / "cura" / "resources"
    (resources / "definitions").mkdir(parents=True)
    (resources / "extruders").mkdir()
    (tmp_path / "snap" / "cura-slicer" / "current").symlink_to(revision)
    monkeypatch.setattr(programs, "SNAP_BIN", snap_bin)
    monkeypatch.setattr(programs, "SNAP_ROOT", tmp_path / "snap")
    monkeypatch.setattr(programs, "CURA_RESOURCE_DIRS", ())
    return launcher, inner


@pytest.mark.parametrize("name, kind", [
    ("cura-slicer.cura-engine", "cura"), ("cura-engine", "cura"), ("CuraEngine", "cura"), ("CuraEngine.exe", "cura"),
    ("prusa-slicer", "prusa"), ("PrusaSlicer-2.8.1.AppImage", "prusa"), ("orca-slicer", "orca"), ("slic3r", "slic3r"),
    ("my-slicer", "prusa"),
])
def test_kind_from_the_program_name(name, kind):
    assert programs.slicer_kind(name) == kind


def test_configured_snap_launcher_is_cura_and_runs_the_program_inside(tmp_path, monkeypatch):
    launcher, inner = _fake_snap(tmp_path, monkeypatch)
    # before: 'curaengine' is not in 'cura-slicer.cura-engine', so the kind fell back to PrusaSlicer's command line
    assert programs.find_slicer(str(launcher)) == ("cura", str(inner.resolve()))
    command = programs.slicer_command("cura", str(inner), Path("a.stl"), Path("a.gcode"), str(launcher))
    assert command[:2] == [str(inner), "slice"] and "--export-gcode" not in command


def test_found_on_the_path_and_in_snap_bin(tmp_path, monkeypatch):
    launcher, inner = _fake_snap(tmp_path, monkeypatch)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    # the test suite turns the automatic detection off: /snap/bin is then searched only through the PATH
    assert programs.find_slicer() is None
    monkeypatch.setenv("PATH", str(launcher.parent))
    assert programs.find_slicer() == ("cura", str(inner.resolve()))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setenv("CARLEGID_PROGRAM_AUTODETECT", "1")
    monkeypatch.setattr(programs, "which", lambda name: None)
    assert programs.find_slicer() == ("cura", str(inner.resolve()))
    debian = _program(tmp_path / "debian", "cura-engine")
    monkeypatch.setattr(programs, "which", lambda name: str(debian) if name == "cura-engine" else None)
    assert programs.find_slicer() == ("cura", str(debian))


def test_a_program_that_is_not_a_snap_launcher_is_kept(tmp_path, monkeypatch):
    _fake_snap(tmp_path, monkeypatch)
    plain = _program(tmp_path / "opt", "CuraEngine")
    assert programs.find_slicer(str(plain)) == ("cura", str(plain))
    # a launcher whose snap.yaml is broken or names no such app: the launcher as it is
    broken = programs.SNAP_BIN / "cura-slicer.cura-engine-old"
    broken.symlink_to(tmp_path / "usr" / "bin" / "snap")
    assert programs.find_slicer(str(broken)) == ("cura", str(broken))
    (programs.SNAP_ROOT / "cura-slicer" / "192" / "meta" / "snap.yaml").write_text("apps: [unclosed\n")
    launcher = programs.SNAP_BIN / "cura-slicer.cura-engine"
    assert programs.find_slicer(str(launcher)) == ("cura", str(launcher))


def test_environment_of_the_snap_program(tmp_path, monkeypatch):
    _launcher, inner = _fake_snap(tmp_path, monkeypatch)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/home/u/lib:")
    monkeypatch.setenv("CURA_ENGINE_SEARCH_PATH", f"/home/u/printers{os.pathsep}")
    printers = tmp_path / "printers"
    (printers / "definitions").mkdir(parents=True)
    (printers / "extruders").mkdir()
    definition = printers / "definitions" / "my_printer.def.json"
    definition.write_text("{}")
    env, folders = programs.slicer_environment("cura", str(inner.resolve()), str(definition))
    revision = (tmp_path / "snap" / "cura-slicer" / "192").resolve()
    libraries = [revision / "usr" / "lib" / "x86_64-linux-gnu", revision / "usr" / "lib"]
    # only the snap's libraries: never the host's value with its empty (working folder) entry
    assert env["LD_LIBRARY_PATH"] == os.pathsep.join(map(str, libraries))
    resources = revision / "usr" / "share" / "cura" / "resources"
    search = [printers.resolve() / "definitions", printers.resolve() / "extruders", resources / "definitions",
              resources / "extruders"]
    # the definition's folder, its sibling extruders folder (the 2.85 mm fallback otherwise), the snap's resources,
    # then the user's own search path
    assert env["CURA_ENGINE_SEARCH_PATH"] == os.pathsep.join([*map(str, search), "/home/u/printers"])
    assert folders == [*libraries, *search]


def test_no_environment_for_other_programs(tmp_path, monkeypatch):
    monkeypatch.setattr(programs, "CURA_RESOURCE_DIRS", ())
    prusa = _program(tmp_path / "bin", "prusa-slicer")
    assert programs.slicer_environment("prusa", str(prusa)) == ({}, [])
    apt = _program(tmp_path / "usr" / "bin", "CuraEngine")
    resources = tmp_path / "usr" / "share" / "cura" / "resources"
    (resources / "definitions").mkdir(parents=True)
    env, folders = programs.slicer_environment("cura", str(apt))
    assert "LD_LIBRARY_PATH" not in env and folders == [(resources / "definitions").resolve()]


def test_cura_centres_the_model_and_overrides_go_before_it(tmp_path):
    definition = tmp_path / "printer.def.json"
    definition.write_text("{}")
    command = programs.slicer_command("cura", "/usr/bin/CuraEngine", Path("m.stl"), Path("m.gcode"), str(definition))
    assert command == ["/usr/bin/CuraEngine", "slice", "-j", str(definition), "-s", "center_object=true", "-l", "m.stl",
                       "-o", "m.gcode"]


def test_placeholders_left_in_the_gcode(tmp_path):
    gcode = tmp_path / "part.gcode"
    gcode.write_text(";Generated with Cura_SteamEngine master\n;LAYER:0\nG1 X10 Y10 E1 ; {not_a_command}\n"
                     "M104 S{material_print_temperature, 0}\nG1 X0 Y{machine_depth} ;Present print\n"
                     "G1 X0 Y{machine_depth}\nM117 {a b}\n")
    assert programs.unresolved_placeholders(gcode) == ["{material_print_temperature, 0}", "{machine_depth}"]
    warning = programs.placeholder_warning(gcode)
    assert "Check before printing" in warning and "{machine_depth}" in warning
    clean = tmp_path / "clean.gcode"
    clean.write_text("M104 S215\nG1 X1 E1\n")
    assert programs.placeholder_warning(clean) == "" and programs.unresolved_placeholders(tmp_path / "none") == []


CURA_HEAD = (";FLAVOR:Marlin\r\n;TIME:6666\r\n;Filament used: 0m\r\n;Layer height: 0.1\r\n;MINX:2.14748e+06\r\n"
             ";MINY:2.14748e+06\r\n;MINZ:2.14748e+06\r\n;MAXX:-2.14748e+06\r\n;MAXY:-2.14748e+06\r\n"
             ";MAXZ:-2.14748e+06\r\n\r\n;Generated with Cura_SteamEngine master\r\nM140 S60\r\n")


def test_cura_header_placeholders_are_removed_only_for_cura(tmp_path):
    body = "".join(f"G1 X{i} Y{i} E{i}.5\r\n" for i in range(5000)) + "G1 X0 Y{machine_depth} ;Present print\r\n"
    gcode = tmp_path / "part.gcode"
    gcode.write_bytes((CURA_HEAD + body).encode())
    gcode.chmod(0o644)
    prusa = tmp_path / "prusa.gcode"
    prusa.write_bytes((CURA_HEAD + body).encode())
    assert "{machine_depth}" in programs.finish_gcode("prusa", prusa)
    assert prusa.read_bytes() == (CURA_HEAD + body).encode()           # another slicer's file is never rewritten
    assert "{machine_depth}" in programs.finish_gcode("cura", gcode)
    kept = gcode.read_bytes().decode()
    assert kept == (";FLAVOR:Marlin\r\n;Layer height: 0.1\r\n\r\n;Generated with Cura_SteamEngine master\r\n"
                    "M140 S60\r\n" + body)                             # line endings and every move kept
    assert gcode.stat().st_mode & 0o777 == 0o644
    assert programs.drop_cura_header_placeholders(gcode) == 0 and gcode.read_bytes().decode() == kept
    assert sorted(p.name for p in tmp_path.iterdir()) == ["part.gcode", "prusa.gcode"]    # no temporary file left
    # a real estimate further down is not a placeholder, and a ;TIME:6666 after the header is left alone
    other = tmp_path / "other.gcode"
    other.write_text(";TIME:6667\n" + "G1 X1\n" * 50 + ";TIME:6666\n")
    assert programs.drop_cura_header_placeholders(other) == 0
    assert programs.drop_cura_header_placeholders(tmp_path / "missing.gcode") == 0


def test_a_definition_saved_in_home_never_binds_home(tmp_path, monkeypatch):
    """The search path is also bound read-only in the task sandbox, which hides HOME: never HOME or a folder above it."""
    monkeypatch.setattr(programs, "CURA_RESOURCE_DIRS", ())
    home = tmp_path / "home" / "u"
    (home / "printers").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    program = _program(tmp_path / "opt" / "bin", "CuraEngine")
    for definition in (home / "my.def.json", tmp_path / "home" / "other.def.json", Path("/") / "my.def.json"):
        assert programs.cura_search_path(str(program), str(definition)) == []
    inside = home / "printers" / "my.def.json"
    assert programs.cura_search_path(str(program), str(inside)) == [(home / "printers").resolve()]


# --------------------------------------------------------------------------- #
# OrcaSlicer without a machine profile (live 2026-12-22, OrcaSlicer 2.5.4: its own defaults refuse to slice)
# --------------------------------------------------------------------------- #

def test_orca_without_a_machine_profile_loads_the_defaults_fix(tmp_path):
    import json

    out = tmp_path / "out"
    out.mkdir()
    command = programs.slicer_command("orca", "/opt/orca", tmp_path / "m.stl", out / "m.gcode", "")
    defaults = out / programs.ORCA_DEFAULTS_NAME
    assert command == ["/opt/orca", "--slice", "0", "--outputdir", str(out), "--load-settings", str(defaults),
                       str(tmp_path / "m.stl")]
    data = json.loads(defaults.read_text(encoding="utf-8"))
    assert data["type"] == "machine" and data["layer_change_gcode"] == "G92 E0"
    # a filament profile alone: the machine defaults still need the fix, the filament is loaded as such
    filament = tmp_path / "pla.json"
    filament.write_text(json.dumps({"type": "filament", "name": "PLA"}), encoding="utf-8")
    command = programs.slicer_command("orca", "/opt/orca", tmp_path / "m.stl", out / "m.gcode", str(filament))
    assert command[command.index("--load-settings") + 1] == str(defaults)
    assert command[command.index("--load-filaments") + 1] == str(filament)
    # the user's machine / process profile is used as it is
    machine = tmp_path / "printer.json"
    machine.write_text(json.dumps({"type": "machine", "name": "My printer"}), encoding="utf-8")
    command = programs.slicer_command("orca", "/opt/orca", tmp_path / "m.stl", out / "m.gcode", str(machine))
    assert command.count("--load-settings") == 1 and command[command.index("--load-settings") + 1] == str(machine)
