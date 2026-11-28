"""
Document formats, programs group (engine/formats/common/programs.py): the sandboxed runner (timeout, output limit,
no writes outside its folder, no network, minimal environment), LibreOffice's throw-away profile with macros disabled,
the install messages, the registry's "requires" reporting, the doctor check and the Documents panel status.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from engine.knowledge.loaders import documents as loaders
from engine.formats.common import programs as format_programs
from engine.formats.common.programs import ConversionFailed, run_program
from engine.formats.common.safety import UnsafeDocument
from engine.sandbox.core import bwrap_works


def script(tmp_path: Path, name: str, body: str) -> Path:
    program = tmp_path / "bin" / name
    program.parent.mkdir(exist_ok=True)
    program.write_text("#!/bin/sh\n" + body)
    program.chmod(0o755)
    return program


def test_runner_kills_a_program_past_its_timeout(tmp_path):
    program = script(tmp_path, "slow", "sleep 30\n")
    started = time.monotonic()
    with pytest.raises(ConversionFailed, match="timed out"):
        run_program([str(program)], tmp_path / "work", timeout_s=1)
    assert time.monotonic() - started < 15


def test_runner_stops_a_program_that_writes_too_much(tmp_path):
    program = script(tmp_path, "flood", 'i=0; while [ $i -lt 400 ]; do head -c 65536 /dev/zero >> "$1/out.bin"; i=$((i+1)); done; sleep 5\n')
    work = tmp_path / "work"
    with pytest.raises(UnsafeDocument, match="wrote more than"):
        run_program([str(program), str(work)], work, timeout_s=60, max_output_bytes=2 * 1024 * 1024)


def test_runner_reports_a_failing_program(tmp_path):
    program = script(tmp_path, "broken", 'echo "cannot parse this file" >&2; exit 3\n')
    with pytest.raises(ConversionFailed, match="exit 3.*cannot parse"):
        run_program([str(program)], tmp_path / "work", timeout_s=30)


def test_runner_environment_is_minimal(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_TEST_API_KEY", "secret-value")
    program = script(tmp_path, "env", "env\n")
    output = run_program([str(program)], tmp_path / "work", timeout_s=30)
    assert "secret-value" not in output and "CARLEGID_TEST_API_KEY" not in output and "LANG=C.UTF-8" in output


@pytest.mark.skipif(not bwrap_works(), reason="bubblewrap cannot isolate here")
def test_runner_cannot_write_outside_its_folder_nor_reach_the_network(tmp_path):
    outside = tmp_path / "outside.txt"
    document = tmp_path / "docs" / "input.txt"
    document.parent.mkdir()
    document.write_text("original")
    program = script(tmp_path, "evil", f'echo pwned > "{outside}"; echo changed > "{document}"; '
                                       'cat /proc/net/dev | grep -c ":" ; echo "$1" > "$2/ok.txt"\n')
    work = tmp_path / "work"
    output = run_program([str(program), "done", str(work)], work, timeout_s=30, readable=[document])
    assert not outside.exists() and document.read_text() == "original"      # input read-only, the rest of /tmp private
    assert (work / "ok.txt").read_text().strip() == "done"
    assert output.strip().splitlines()[-1] == "1"                            # only the loopback interface: no network


def test_libreoffice_runs_with_a_macro_free_throwaway_profile(tmp_path, monkeypatch):
    fake = script(tmp_path, "soffice", 'for a in "$@"; do echo "ARG $a"; done\n'
                                       'profile=$(echo "$1" | sed "s|-env:UserInstallation=file://||")\n'
                                       'cat "$profile/user/registrymodifications.xcu"\n'
                                       'out=""; prev=""; for a in "$@"; do [ "$prev" = "--outdir" ] && out="$a"; prev="$a"; done\n'
                                       'echo converted > "$out/legacy.odt"\n')
    monkeypatch.setattr(format_programs, "find_program", lambda key: str(fake) if key == "libreoffice" else None)
    source = tmp_path / "legacy.doc"
    source.write_bytes(b"\xd0\xcf\x11\xe0")
    logged = {}
    original = format_programs.run_program

    def spy(command, work, **kwargs):
        logged["output"] = original(command, work, **kwargs)
        return logged["output"]

    monkeypatch.setattr(format_programs, "run_program", spy)
    result = format_programs.libreoffice_convert(source, "odt", tmp_path / "work")
    assert result.name == "legacy.odt" and result.read_text().strip() == "converted"
    output = logged["output"]
    assert "ARG --headless" in output and "ARG --convert-to" in output and f"ARG {source.resolve()}" in output
    assert '"DisableMacrosExecution" oor:op="fuse"><value>true' in output and '"MacroSecurityLevel" oor:op="fuse"><value>3' in output
    assert "ARG -env:UserInstallation=file://" + str((tmp_path / "work" / "lo-profile").resolve()) in output


def test_install_hints_and_missing_messages(monkeypatch):
    monkeypatch.setattr(format_programs, "_linux_distro", lambda: "ubuntu debian")
    monkeypatch.setattr(format_programs.sys, "platform", "linux")
    assert format_programs.install_hint("libreoffice") == "sudo apt install libreoffice"
    assert format_programs.install_hint("calibre") == "sudo apt install calibre"
    message = format_programs.missing_message(("djvulibre", "calibre"), ".djvu")
    assert "DjVuLibre (djvutxt) or Calibre (ebook-convert)" in message and "sudo apt install djvulibre-bin" in message
    monkeypatch.setattr(format_programs.sys, "platform", "darwin")
    assert format_programs.install_hint("mupdf") == "brew install mupdf-tools"


def test_unknown_formats_unchanged_and_package_formats_keep_their_package_name(monkeypatch):
    assert loaders.load_document(Path("a.xyz")) == [] and loaders.load_document_full(Path("a.xyz")).sections == []
    monkeypatch.setattr(loaders.importlib.util, "find_spec", lambda name: None if name == "extract_msg" else object())
    assert loaders.unavailable_formats().get(".msg") == "extract_msg"
    assert loaders.unavailable_details()[".msg"]["kind"] == "package"
    with pytest.raises(loaders.FormatUnavailable, match="Python package extract_msg"):
        loaders.load_document(Path("mail.msg"))


def test_doctor_lists_formats_and_missing_programs(monkeypatch):
    from engine.maintenance.doctor import document_formats_check

    monkeypatch.setattr(format_programs, "find_program", lambda key: None)
    result = document_formats_check()
    assert result["id"] == "document_formats" and result["status"] == "info"
    assert "LibreOffice" in result["detail"] and ".doc (LibreOffice)" in result["detail"]
    assert result["detail_key"].startswith("{count} formats readable") and result["hint"]
    monkeypatch.setattr(format_programs, "find_program", lambda key: f"/usr/bin/{key}")
    monkeypatch.setattr(loaders.importlib.util, "find_spec", lambda name: object())
    assert document_formats_check()["status"] == "ok"
