"""
Flatpak and AppImage programs in the bubblewrap task sandbox (engine/sandbox/core/packaged.py), without the programs:
fake launchers and a fake AppImage header.

Live 2026-12-22: kicad-cli (a `flatpak run` wrapper) failed in every elx_pcb run ("bwrap: Failed to make / slave"),
the OrcaSlicer AppImage in every slicing run ("Cannot mount AppImage", no FUSE in the sandbox).
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from engine.sandbox.core import packaged
from engine.sandbox.core.plan import SandboxPlan


def _executable(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(0o755)
    return path


@pytest.fixture()
def flatpak(tmp_path):
    return _executable(tmp_path / "bin" / "flatpak", b"#!/bin/sh\nexit 0\n")


def _launcher(tmp_path: Path, flatpak: Path, line: str | None = None) -> Path:
    line = line or f'exec {flatpak} run --command=kicad-cli --filesystem=host org.kicad.KiCad "$@"'
    return _executable(tmp_path / "bin" / "kicad-cli", f"#!/bin/sh\n# a wrapper\n{line}\n".encode())


def _plan(prefix=None, mechanisms=("bubblewrap",), network=False, **options) -> SandboxPlan:
    return SandboxPlan("task", "script", network, False, True, None, list(mechanisms),
                       list(prefix if prefix is not None else ["bwrap", "--ro-bind", "/", "/"]), **options)


def test_launcher_scripts_and_flatpak_run_are_recognised(tmp_path, flatpak):
    launcher = _launcher(tmp_path, flatpak)
    assert packaged.flatpak_launch([str(launcher), "sch", "erc", "a b.kicad_sch"]) == (
        str(flatpak), ["--command=kicad-cli", "--filesystem=host"], "org.kicad.KiCad", ["sch", "erc", "a b.kicad_sch"])
    assert packaged.flatpak_launch([str(flatpak), "run", "--branch=stable", "org.x.App", "-v"]) == (
        str(flatpak), ["--branch=stable"], "org.x.App", ["-v"])
    # anything else is left alone: a plain script, two app ids, a big file, flatpak without run, a missing program
    plain = _executable(tmp_path / "bin" / "tool", b"#!/bin/sh\nexec python3 -m tool \"$@\"\n")
    twice = _launcher(tmp_path, flatpak, f'exec {flatpak} run org.a.App org.b.App "$@"')
    big = _executable(tmp_path / "bin" / "big", b"#!/bin/sh\n" + b"#" * packaged.MAX_LAUNCHER_BYTES)
    for command in ([str(plain)], [str(twice)], [str(big)], [str(flatpak), "info", "org.x.App"],
                    [str(tmp_path / "missing")], []):
        assert packaged.flatpak_launch(command) is None


def test_flatpak_permissions_are_read_from_the_context_group():
    text = ("[Context]\nshared=network;ipc;\nsockets=x11;\nfilesystems=home;/media:ro;!~/secret;xdg-documents:create;\n"
            "[Session Bus Policy]\nfilesystems=ignored;\n")
    assert packaged.parse_filesystems(text) == ["home", "/media", "xdg-documents"]
    assert packaged.parse_filesystems("") == []


def test_flatpak_argv_gives_only_the_plan_paths(tmp_path, flatpak, monkeypatch):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".local" / "share").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    work, source, colon = home / "chat", tmp_path / "in", tmp_path / "a:b"
    for folder in (work, source, colon):
        folder.mkdir(parents=True)
    launch = (str(flatpak), ["--command=kicad-cli", "--filesystem=host", "--socket=x11", "--user"], "org.kicad.KiCad",
              ["sch", "erc"])
    argv = packaged.flatpak_argv(launch, [source, home / ".ssh", home, home / ".local", colon, work],
                                 [work], False, ["home", "/media", "host"])
    assert argv[:2] == [str(flatpak), "run"] and argv[-3:] == ["org.kicad.KiCad", "sch", "erc"]
    assert "--command=kicad-cli" in argv and "--user" in argv
    assert "--filesystem=host" not in argv and "--socket=x11" not in argv          # the launcher's own grants dropped
    assert {"--nofilesystem=host", "--nofilesystem=home", "--nofilesystem=/media", "--unshare=network",
            "--nosocket=x11", "--nosocket=session-bus"} <= set(argv)
    given = [item for item in argv if item.startswith("--filesystem=")]
    assert given == [f"--filesystem={source.resolve()}:ro", f"--filesystem={work.resolve()}"]
    online = packaged.flatpak_argv(launch, [], [], True, [])
    assert "--unshare=network" not in online


def test_adapt_runs_a_flatpak_outside_bubblewrap_with_the_limits(tmp_path, flatpak, monkeypatch):
    from engine.sandbox.core import limits as limits_module

    monkeypatch.setattr(packaged, "app_filesystems", lambda *args: ["home"])
    monkeypatch.setattr(limits_module, "limits_prefix", lambda limits, unit=None: (["prlimit", "--nofile=64", "--"], []))
    launcher = _launcher(tmp_path, flatpak)
    work = tmp_path / "work"
    work.mkdir()
    plan = _plan(["prlimit", "--nofile=64", "--", "bwrap", "--ro-bind", "/", "/"], readable=[], writable=[])
    argv, env = packaged.adapt(plan, [str(launcher), "version"], work, work)
    assert argv[:5] == ["prlimit", "--nofile=64", "--", str(flatpak), "run"] and "bwrap" not in argv
    assert argv[-2:] == ["org.kicad.KiCad", "version"] and f"--filesystem={work.resolve()}" in argv and env == {}
    # a limited network is offline in Flatpak's sandbox; a plan with network keeps it
    limited = _plan(["prlimit", "--nofile=64", "--", "bwrap"], network=True, limited_hosts=("pypi.org",))
    assert "--unshare=network" in packaged.adapt(limited, [str(launcher)], work, work)[0]
    online = _plan(["prlimit", "--nofile=64", "--", "bwrap"], network=True)
    assert "--unshare=network" not in packaged.adapt(online, [str(launcher)], work, work)[0]


def test_adapt_unpacks_an_appimage_in_the_run_tmp(tmp_path):
    image = _executable(tmp_path / "Slicer.AppImage", b"\x7fELF\x02\x01\x01\x00AI\x02" + b"\0" * 64)
    link = tmp_path / "bin" / "slicer"
    link.parent.mkdir()
    os.symlink(image, link)
    plan = _plan()
    argv, env = packaged.adapt(plan, [str(link), "--info", "a.stl"], tmp_path, tmp_path)
    assert argv == ["bwrap", "--ro-bind", "/", "/", str(link), "--info", "a.stl"]
    assert env == {"APPIMAGE_EXTRACT_AND_RUN": "1", "NO_CLEANUP": "1"}
    plain_elf = _executable(tmp_path / "prog", b"\x7fELF\x02\x01\x01\x00\x00\x00\x00" + b"\0" * 64)
    assert packaged.adapt(plan, [str(plain_elf)], tmp_path, tmp_path) is None


def test_adapt_leaves_other_plans_alone(tmp_path, flatpak):
    launcher = _launcher(tmp_path, flatpak)
    for plan in (_plan(mechanisms=()),                                     # no bubblewrap: works as it is
                 _plan(["podman", "run"], mechanisms=("container:podman",), container_engine="podman")):
        assert packaged.adapt(plan, [str(launcher)], tmp_path, tmp_path) is None


def test_run_sandboxed_uses_the_adapted_command(tmp_path, monkeypatch):
    from engine.sandbox.core import process
    from engine.sandbox.core.runner import run_sandboxed

    seen = {}

    async def run_process(command, cwd, timeout_s, shell=False, extra_env=None, base_env=None, **kwargs):
        seen.update(command=command, env=extra_env)
        return 0, "ok"

    monkeypatch.setattr(process, "run_process", run_process)
    image = _executable(tmp_path / "Tool.AppImage", b"\x7fELF\x02\x01\x01\x00AI\x02" + b"\0" * 64)
    run = asyncio.run(run_sandboxed(_plan(), [str(image), "-v"], tmp_path, 10, extra_env={"A": "1"}))
    assert run.code == 0 and seen["command"][-2:] == [str(image), "-v"]
    assert seen["env"] == {"A": "1", "APPIMAGE_EXTRACT_AND_RUN": "1", "NO_CLEANUP": "1"}


def test_only_the_reviewed_apps_from_a_trusted_launcher_leave_bubblewrap(tmp_path, flatpak, monkeypatch):
    """Another app id, a launcher the run could have written, and options that mount other folders stay refused."""
    from engine.sandbox.core import limits as limits_module

    monkeypatch.setattr(packaged, "app_filesystems", lambda *args: [])
    monkeypatch.setattr(limits_module, "limits_prefix", lambda limits, unit=None: (["prlimit", "--nofile=64", "--"], []))
    work = tmp_path / "work"
    work.mkdir()
    plan = _plan(["prlimit", "--nofile=64", "--", "bwrap", "--ro-bind", "/", "/"], readable=[], writable=[])
    other = _launcher(tmp_path, flatpak, f'exec {flatpak} run org.mozilla.firefox "$@"')
    assert packaged.adapt(plan, [str(other)], work, work) is None                       # not a reviewed app
    assert packaged.adapt(plan, [str(flatpak), "run", "org.mozilla.firefox"], work, work) is None
    written = _executable(work / "kicad-cli", f'#!/bin/sh\nexec {flatpak} run org.kicad.KiCad "$@"\n'.encode())
    assert packaged.adapt(plan, [str(written)], work, work) is None                     # in the run's own folder
    argv, _ = packaged.adapt(plan, [str(flatpak), "run", "--app-path=/etc", "--usr-path=/", "--env=A=1",
                                    "--command=kicad-cli", "org.kicad.KiCad", "version"], work, work)
    assert "--command=kicad-cli" in argv
    assert not [item for item in argv if item.startswith(("--app-path", "--usr-path", "--env"))]
