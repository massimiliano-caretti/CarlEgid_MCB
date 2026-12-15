"""
The Julia and R kernels of a CodiCEBook (engine/tools/code/notebook_languages.py), with fake installations in a
temporary folder: the launch command comes from the settings (juliaup's launcher resolved to its default channel's
binary, never a user's kernelspec), the versions are read from the installation, every missing piece is named with
what to install, nothing is started; the helper turns the spec into its own KernelSpec with "{private}" resolved; the
sandbox plan binds the language's folders read-only and nothing more writable; the host hands the spec to the helper.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools.code import notebook_kernel as nk
from engine.tools.code import notebook_languages as languages


def _julia(tmp_path: Path, version: str = "1.12.6") -> SimpleNamespace:
    """A juliaup layout (launcher, juliaup.json, one channel), a Julia project holding IJulia and a depot."""
    depot = tmp_path / "depot"
    install = depot / "juliaup" / f"julia-{version}+0.x64.linux.gnu"
    (install / "bin").mkdir(parents=True)
    (install / "bin" / "julia").write_text("#!/bin/sh\n")
    (install / "include" / "julia").mkdir(parents=True)
    (install / "include" / "julia" / "julia_version.h").write_text(f'#define JULIA_VERSION_STRING "{version}"\n')
    (depot / "juliaup" / "juliaup.json").write_text(json.dumps({
        "Default": "release",
        "InstalledVersions": {f"{version}+0.x64.linux.gnu": {"BinaryPath": f"./julia-{version}+0.x64.linux.gnu/bin/julia"}},
        "InstalledChannels": {"release": {"Version": f"{version}+0.x64.linux.gnu"}}}))
    launcher = tmp_path / "juliaup" / "bin" / "julialauncher"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("#!/bin/sh\n")
    (launcher.parent / "julia").symlink_to(launcher)
    project = tmp_path / "julia-kernel"
    project.mkdir()
    (project / "Project.toml").write_text('[deps]\nIJulia = "7073ff75-c697-5162-941a-fcdaad2a7d2a"\n')
    (project / "Manifest.toml").write_text('[[deps.Base64]]\nuuid = "x"\n\n[[deps.IJulia]]\nversion = "1.34.5"\n\n'
                                           '[[deps.ZMQ]]\nversion = "1.4.1"\n')
    (depot / "packages" / "IJulia" / "AbC12").mkdir(parents=True)
    return SimpleNamespace(notebook_julia=str(launcher.parent / "julia"), notebook_julia_project=str(project),
                           depot=depot, project=project, binary=install / "bin" / "julia")


def _r(tmp_path: Path) -> SimpleNamespace:
    """An R start script naming its R_HOME, its base library, and a library holding IRkernel."""
    home = tmp_path / "lib" / "R"
    (home / "library" / "base").mkdir(parents=True)
    (home / "library" / "base" / "DESCRIPTION").write_text("Package: base\nVersion: 4.5.2\n")
    binary = tmp_path / "bin" / "R"
    binary.parent.mkdir(parents=True)
    binary.write_text(f"#!/bin/bash\nR_HOME_DIR={home}\nexec ${{R_HOME_DIR}}/bin/exec/R\n")
    library = tmp_path / "r-library"
    for name, version in (("IRkernel", "1.3.2"), ("pbdZMQ", "0.3-14")):
        (library / name).mkdir(parents=True)
        (library / name / "DESCRIPTION").write_text(f"Package: {name}\nVersion: {version}\n")
    return SimpleNamespace(notebook_r=str(binary), notebook_r_library=str(library), library=library, home=home)


def test_julia_is_started_from_the_settings_through_the_real_binary(tmp_path, monkeypatch):
    fake = _julia(tmp_path)
    monkeypatch.setenv("JULIAUP_DEPOT_PATH", str(fake.depot))
    monkeypatch.setenv("JULIA_DEPOT_PATH", str(fake.depot))
    kernel = languages.kernel_for("julia", fake)
    assert kernel.argv[0] == str(fake.binary.resolve())                  # the launcher is never run itself
    assert f"--project={fake.project}" in kernel.argv and kernel.argv[-1] == "{connection_file}"
    assert "--startup-file=no" in kernel.argv and languages.JULIA_START in kernel.argv
    assert kernel.version == "1.12.6" and kernel.package == "IJulia 1.34.5" and kernel.name == "julia-1.12"
    assert kernel.packages == {"IJulia": "1.34.5", "ZMQ": "1.4.1"}       # the standard libraries carry no version
    assert kernel.env["JULIA_DEPOT_PATH"].split(":")[:2] == ["{private}/julia-depot", str(fake.depot)]
    assert kernel.env["JULIA_PKG_OFFLINE"] == "true"
    assert fake.project in kernel.readable and fake.depot in kernel.readable
    spec = kernel.spec()
    assert spec["interrupt_mode"] == "signal" and spec["language"] == "julia" and spec["argv"] == list(kernel.argv)
    assert json.loads(json.dumps(spec)) == spec


def test_r_is_started_from_the_settings_with_its_own_library(tmp_path):
    fake = _r(tmp_path)
    kernel = languages.kernel_for("r", fake)
    assert kernel.argv[0] == fake.notebook_r and languages.R_START in kernel.argv
    assert kernel.argv[-2:] == ("--args", "{connection_file}") and "--no-init-file" in kernel.argv
    assert kernel.version == "4.5.2" and kernel.package == "IRkernel 1.3.2" and kernel.name == "ir"
    assert kernel.env == {"R_LIBS_USER": str(fake.library), "R_LIBS": str(fake.library)}
    assert kernel.packages == {"IRkernel": "1.3.2", "pbdZMQ": "0.3-14"} and fake.library in kernel.readable


def test_every_missing_piece_is_named_with_what_to_install(tmp_path, monkeypatch):
    fake = _julia(tmp_path)
    monkeypatch.setenv("JULIAUP_DEPOT_PATH", str(fake.depot))
    monkeypatch.setenv("JULIA_DEPOT_PATH", str(fake.depot))
    cases = [
        (SimpleNamespace(notebook_julia=str(tmp_path / "none" / "julia")), "julia", "Julia is not installed at"),
        (SimpleNamespace(notebook_julia=fake.notebook_julia, notebook_julia_project=str(tmp_path / "empty")), "julia",
         "IJulia is not installed in"),
        (SimpleNamespace(notebook_r=str(tmp_path / "none" / "R")), "r", "R is not installed at"),
        (SimpleNamespace(notebook_r=_r(tmp_path).notebook_r, notebook_r_library=str(tmp_path / "nolib")), "r",
         "IRkernel is not installed in"),
    ]
    for interface, language, said in cases:
        with pytest.raises(languages.KernelMissing) as missing:
            languages.kernel_for(language, interface)
        assert missing.value.message.startswith(said)
        assert "Settings: interface.notebook_" in missing.value.message
    # IJulia declared but its package not in the depot: instantiate, said so
    monkeypatch.setenv("JULIA_DEPOT_PATH", str(tmp_path / "other-depot"))
    with pytest.raises(languages.KernelMissing) as missing:
        languages.kernel_for("julia", fake)
    assert "Pkg.instantiate()" in missing.value.message
    with pytest.raises(languages.KernelMissing):
        languages.kernel_for("octave", fake)
    found = languages.available(SimpleNamespace(notebook_julia=str(tmp_path / "x"), notebook_r=str(tmp_path / "y")))
    assert set(found) == {"julia", "r"} and all(found.values())


def test_the_helper_builds_its_own_kernelspec_and_resolves_private(tmp_path):
    pytest.importorskip("jupyter_client")
    from engine.sandbox.helpers import notebook_kernel as helper
    name, extra, spec = helper.start_options(None, str(tmp_path), {})
    assert name == "python3" and spec is None and "--HistoryManager.enabled=False" in extra
    env = {"KEEP": "1"}
    wanted = {"name": "julia-1.12", "language": "julia", "display_name": "Julia", "argv": ["/opt/julia", "{connection_file}"],
              "env": {"JULIA_DEPOT_PATH": "{private}/julia-depot:/home/x/.julia:"}, "interrupt_mode": "signal"}
    name, extra, spec = helper.start_options(wanted, str(tmp_path), env)
    assert name == "julia-1.12" and extra == [] and spec.argv == ["/opt/julia", "{connection_file}"]
    assert spec.interrupt_mode == "signal" and spec.language == "julia" and spec.env == {}
    assert env == {"KEEP": "1", "JULIA_DEPOT_PATH": f"{tmp_path}/julia-depot:/home/x/.julia:"}


def test_the_sandbox_plan_binds_the_language_folders_read_only(isolated_settings, tmp_path):
    from engine.tools.code.notebook_sandbox import sandbox_plan
    isolated_settings.agent.sandbox = "task"
    services = SimpleNamespace(settings=isolated_settings)
    folder = tmp_path / "codicebook" / "nb"
    folder.mkdir(parents=True)
    fake = _r(tmp_path)
    kernel = languages.kernel_for("r", fake)
    limits = nk.KernelLimits(memory_mb=1024)
    plan = sandbox_plan(services, folder, limits, None, "", None, kernel)
    plain = sandbox_plan(services, folder, limits, None, "", None, None)
    assert str(fake.library.resolve()) in plan.readable and str(fake.library.resolve()) not in plain.readable
    assert plan.writable == plain.writable and plan.network is False


class _Process:
    def __init__(self, argv):
        self.argv, self.pid, self.returncode = argv, 4242, None
        ready = json.dumps({"ev": "ready", "session": "s1", "language": "julia", "language_version": "1.12.6",
                            "kernel_name": "julia-1.12", "kernel_package": "IJulia 1.34.5"})
        self.stdout = asyncio.StreamReader()
        self.stdout.feed_data((nk.MARKER + ready + "\n").encode())
        self.stderr = asyncio.StreamReader()
        self.stdin = SimpleNamespace(write=lambda data: None, drain=self._drain)

    async def _drain(self):
        return None

    async def wait(self):
        self.returncode = 0
        return 0


def test_the_host_hands_the_spec_to_the_same_helper(tmp_path, monkeypatch):
    started = []

    async def start(*argv, **options):
        started.append(argv)
        return _Process(argv)

    monkeypatch.setattr(nk.spawn, "start", start)
    plan = SimpleNamespace(refusal="", prefix=["bwrap", "--"], environment=lambda: {}, describe=lambda: {},
                           container_engine="")
    spec = {"name": "julia-1.12", "language": "julia", "argv": ["julia", "{connection_file}"], "env": {},
            "package": "IJulia 1.34.5"}

    async def scenario():
        host = nk.KernelHost()
        kernel = await host.open("k1", owner=None, title="J", python=Path(sys.executable), folder=tmp_path / "k1",
                                 limits=nk.KernelLimits(), plan_factory=lambda: plan, spec=spec)
        described = kernel.describe()
        for task in kernel._tasks:
            task.cancel()
        return described

    described = asyncio.run(scenario())
    argv = started[0]
    assert argv[:2] == ("bwrap", "--") and argv[3] == str(nk.HELPER) and json.loads(argv[-1]) == spec
    assert described["name"] == "julia-1.12" and described["kernel_package"] == "IJulia 1.34.5"
    assert described["language"] == "julia" and described["language_version"] == "1.12.6"
