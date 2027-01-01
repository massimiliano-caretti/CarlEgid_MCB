"""
astro_satellite_passes with a TLE FILE (agent review I181): the existing tle argument may name a .tle / .3le / .txt
file, with no schema change. The file is a path the permission rules see (target_paths), the satellite asked is
picked among the sets (NORAD number, name, known alias), nothing is fetched, and errors are named.
"""

from __future__ import annotations

import asyncio

import pytest

from tests.unit.domains.science.astronomy.test_astronomy_agent import _only_modules, context_for
from tests.unit.sandbox.helpers.pylib.test_astronomy_engine import ISS_TLE

HUBBLE = """HST
1 20580U 90037B   19343.51547546  .00000646  00000-0  23097-4 0  9994
2 20580  28.4697 131.4583 0002755 304.8536 161.3640 15.09324185421347"""


@pytest.fixture
def group_file(tmp_path):
    path = tmp_path / "stations.tle"
    path.write_text(HUBBLE + "\n" + ISS_TLE + "\n", encoding="utf-8")
    return path


def _run(services, monkeypatch, arguments):
    import engine.domains.science.astronomy as astronomy
    from engine.domains.science.astronomy import tools as astronomy_tools
    from engine.domains.science.astronomy.tools import AstroSatellitePassesTool

    _only_modules(monkeypatch, {"numpy", "astropy", "sgp4"})
    captured, fetched = {}, []

    async def fetch(url):
        fetched.append(url)
        return ISS_TLE

    async def fake_compute(context, operation, args, arguments, needs_place=False, timeout_s=None):
        from engine.tools.framework.base import ToolResult
        captured.update(operation=operation, args=args)
        return ToolResult("passes computed")

    monkeypatch.setattr(astronomy, "fetch_text", fetch)
    monkeypatch.setattr(astronomy_tools, "compute", fake_compute)
    result = asyncio.run(AstroSatellitePassesTool().run({"latitude": 44, "longitude": 10, **arguments},
                                                        context_for(services)))
    return result, captured, fetched


def test_the_satellite_asked_is_read_from_the_file(services, monkeypatch, group_file):
    result, captured, fetched = _run(services, monkeypatch, {"tle": str(group_file), "satellite": 25544})
    assert result.ok and fetched == []
    assert captured["args"]["tle"].strip() == ISS_TLE
    assert result.output.startswith("Orbital elements: the file stations.tle (ISS (ZARYA); 2 sets in the file)")
    by_alias = _run(services, monkeypatch, {"tle": str(group_file), "satellite": "ISS"})[1]
    assert by_alias["args"]["tle"].strip() == ISS_TLE
    first = _run(services, monkeypatch, {"tle": str(group_file)})[1]
    assert first["args"]["tle"].strip() == HUBBLE                     # no satellite named: the first set


def test_file_errors_and_the_permission_view(services, monkeypatch, group_file, tmp_path):
    from engine.domains.science.astronomy.tools import AstroSatellitePassesTool

    missing, _, fetched = _run(services, monkeypatch, {"tle": str(group_file), "satellite": "tiangong"})
    assert not missing.ok and "no element set of 'tiangong' among its 2 sets" in missing.output and fetched == []
    absent = _run(services, monkeypatch, {"tle": str(tmp_path / "none.tle")})[0]
    assert not absent.ok and "TLE file not found" in absent.output
    tool = AstroSatellitePassesTool()
    context = context_for(services)
    assert tool.target_paths({"tle": str(group_file)}, context) == [group_file]
    assert tool.target_paths({"tle": ISS_TLE}, context) == [] and tool.target_paths({}, context) == []
    pasted = _run(services, monkeypatch, {"tle": ISS_TLE})
    assert pasted[0].output.startswith("Orbital elements: the elements given")
