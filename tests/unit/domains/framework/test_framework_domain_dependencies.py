"""
Dependency checker of the domain agents (engine/domains/framework/dependencies.py), with the sample agent:

  - the "not installed: ask the user" message with the exact command of each OS (Linux / Windows / macOS), the URL
    when there is no command, the licence, and never an offer to install it itself;
  - probes of every kind (engine module, agent-env module, program, R package, path) and the per-OS tools;
  - require() for an agent's tool; the report block of the agent's prompt;
  - checking never runs an installer (nothing but the probes is executed).
"""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from tests.support.samples.domain_agent_sample import AGENT


@pytest.fixture(autouse=True)
def fresh_cache():
    from engine.domains.framework import dependencies
    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


def dep(key):
    return next(d for d in AGENT.dependencies if d.key == key)


def test_missing_message_per_os():
    from engine.domains.framework.dependencies import missing_message

    expected = {"linux": "On Linux: `sudo apt install skyrender`",
                "windows": "On Windows: `winget install SkyRender.SkyRender`",
                "macos": "On macOS: `brew install skyrender`"}
    for os_name, command in expected.items():
        text = missing_message(dep("skyrender"), os_name)
        assert text.startswith("SkyRender is not installed: ask the user to install it (renders sky maps).")
        assert command in text and "licence GPL-3.0" in text and "(https://example.org/skyrender)" in text
        assert "Do not install it yourself" in text
    assert "Download: https://example.org/atlas" in missing_message(dep("skyatlas"), "macos")


def test_current_os(monkeypatch):
    from engine.domains.framework import dependencies

    for platform, expected in (("linux", "linux"), ("win32", "windows"), ("darwin", "macos")):
        monkeypatch.setattr(dependencies.sys, "platform", platform)
        assert dependencies.current_os() == expected


def test_check_every_kind_and_os_specific_tools(monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.framework.spec import PYTHON, R_PACKAGE, Dependency

    statuses = {s.dependency.key: s for s in dependencies.check(AGENT.dependencies, os_name="linux")}
    assert set(statuses) == {"skyengine", "skyrender", "skyatlas"}               # SkyWin is Windows-only
    assert statuses["skyengine"].installed and not statuses["skyrender"].installed
    assert not statuses["skyatlas"].installed
    assert "skywin" in {s.dependency.key for s in dependencies.check(AGENT.dependencies, os_name="windows")}

    probed = []

    def probe_modules(python, names):
        probed.append((python, tuple(names)))
        return frozenset({"numpy"})

    monkeypatch.setattr("engine.domains.framework.playbooks.probe_modules", probe_modules)
    monkeypatch.setattr(dependencies, "_program", lambda target: "")            # no Rscript here
    deps = [Dependency("np", "NumPy", PYTHON, "numpy", "arrays", "BSD-3-Clause", {"any": "pip install numpy"}),
            Dependency("sp", "SciPy", PYTHON, "scipy", "science", "BSD-3-Clause", {"any": "pip install scipy"}),
            Dependency("fm", "FactoMineR", R_PACKAGE, "FactoMineR", "MCA", "GPL-2.0",
                       {"any": "Rscript -e 'install.packages(\"FactoMineR\")'"})]
    settings = SimpleNamespace(agent=SimpleNamespace(python_executable="/agent/python"))
    result = {s.dependency.key: s.installed for s in dependencies.check(deps, settings)}
    assert result == {"np": True, "sp": False, "fm": False}
    assert probed == [("/agent/python", ("numpy", "scipy"))]                     # one probe for all the modules
    dependencies.check(deps, settings)
    assert len(probed) == 1                                                      # cached


def test_require_and_report_text():
    from engine.domains.framework.dependencies import check, report_text, require

    assert require(AGENT, ["skyengine"]) == ""
    text = require(AGENT, ["skyengine", "skyrender"])
    assert text.startswith("SkyRender is not installed: ask the user")
    with pytest.raises(KeyError):
        require(AGENT, ["nope"])
    report = report_text(check(AGENT.dependencies, os_name="linux"), "linux")
    assert report.startswith("## Tools on this computer (Linux)")
    assert "Sky engine" not in report and "never install anything yourself" in report   # only the missing ones
    assert "1 of 3 optional tools installed" in report                  # SkyWin is for Windows only
    assert "- SkyRender (renders sky maps): `" in report and "- Sky atlas data (" in report
    assert "Do not install it yourself" not in report            # said once in the header, not on every line
    assert report_text([]) == ""
    everything = [status for status in check(AGENT.dependencies, os_name="linux") if status.installed]
    assert report_text(everything, "linux").endswith("Every optional tool of your field is installed.")


def test_checking_never_runs_an_installer(monkeypatch):
    from engine.domains.framework import dependencies

    def forbidden(*args, **kwargs):
        raise AssertionError(f"nothing may be executed: {args}")

    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    statuses = dependencies.check(AGENT.dependencies)                            # engine / program / path probes only
    assert [s.dependency.key for s in statuses if s.installed] == ["skyengine"]
