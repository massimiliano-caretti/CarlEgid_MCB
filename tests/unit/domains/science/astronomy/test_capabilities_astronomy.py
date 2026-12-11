"""
Astronomy: comets, asteroids and meteor showers (engine/sandbox/helpers/pylib/carlegid_astro_small.py, the
astro_small_body tool, astro_compute small_body / meteor_showers):

  - the two-body propagation checked independently: Mars from its J2000 Keplerian elements (Standish) against
    astropy's own ephemeris; parabolic (Barker) and hyperbolic positions against closed-form values;
  - the MPC one-line formats (MPCORB.DAT, CometEls.txt) and packed epochs; the JPL Small-Body Database answer;
  - meteor shower peaks of 2026 from the solar longitude (Perseids 12-13 August, Geminids 14 December);
  - the tool: elements fetched only after the declaration (public source, no dialog), nothing fetched when the user
    gives the elements; the comet / asteroid triggers offer the agent, the near misses do not.
"""

from __future__ import annotations

import asyncio
import json
import math
import sys
from pathlib import Path

import pytest

from tests.unit.domains.science.astronomy.test_astronomy_agent import _only_modules, context_for, statuses

ROOT = Path(__file__).resolve().parents[5]
PYLIB = ROOT / "engine" / "sandbox" / "helpers" / "pylib"
pytest.importorskip("astropy")
if str(PYLIB) not in sys.path:
    sys.path.insert(0, str(PYLIB))

import carlegid_astro as ga  # noqa: E402
import carlegid_astro_small as gs  # noqa: E402

ga.setup()
BOLOGNA = ga.Place(44.49, 11.34, 54, "Europe/Rome", "Bologna")


def _columns(width: int, fields: dict[int, str]) -> str:
    """A fixed-column line: {start column (1-based): text}."""
    line = [" "] * width
    for start, text in fields.items():
        line[start - 1:start - 1 + len(text)] = list(text)
    return "".join(line)


def test_mars_from_keplerian_elements_matches_astropy():
    from astropy.coordinates import GCRS, SkyCoord, get_body
    import astropy.units as u

    # Standish, "Keplerian Elements for Approximate Positions of the Major Planets", J2000 values for Mars
    a, e, i, mean_longitude, varpi, node = 1.52371034, 0.09339410, 1.84969142, -4.55343205, -23.94362959, 49.55953891
    elements = {"name": "Mars", "kind": "asteroid", "a": a, "e": e, "i": i, "node": node, "peri": varpi - node,
                "m": (mean_longitude - varpi) % 360, "epoch": 2451545.0}
    row = gs.position(elements, "2000-01-01T12:00:00Z")
    t = ga.parse_time("2000-01-01T12:00:00Z")
    mars = get_body("mars", t)
    ours = SkyCoord(row["ra_deg"] * u.deg, row["dec_deg"] * u.deg, frame=GCRS(obstime=t))
    assert ours.separation(mars).arcsec < 60                     # aberration (~20") + the mean elements
    assert row["earth_distance_au"] == pytest.approx(float(mars.distance.to_value(u.au)), abs=1e-3)


def test_parabolic_and_hyperbolic_orbits():
    q = 0.5
    # parabola: true anomaly 90° <=> tan(ν/2) = 1 <=> W = s³ + 3s = 4 <=> t - tp = 4 √(2 q³) / (3 k); r = 2q
    dt_days = 4 * math.sqrt(2 * q ** 3) / (3 * gs.GAUSS_K)
    x, y, r = gs.orbital_plane(gs.normalise({"e": 1.0, "q": q, "i": 0, "node": 0, "peri": 0, "tp": 2460000.0}),
                               2460000.0 + dt_days)
    assert r == pytest.approx(2 * q, rel=1e-9) and x == pytest.approx(0, abs=1e-9) and y == pytest.approx(2 * q)
    # hyperbola e = 2, q = 1 -> |a| = 1; H = 1: M = e sinh H - H, r = |a| (e cosh H - 1)
    m = 2 * math.sinh(1) - 1
    _, _, r = gs.orbital_plane(gs.normalise({"e": 2.0, "q": 1.0, "i": 0, "node": 0, "peri": 0, "tp": 0.0}),
                               m / gs.GAUSS_K)
    assert r == pytest.approx(2 * math.cosh(1) - 1, rel=1e-9)
    # ellipse at perihelion: r = q
    _, _, r = gs.orbital_plane(gs.normalise({"e": 0.5, "q": 1.2, "i": 5, "node": 10, "peri": 20, "tp": 100.0}), 100.0)
    assert r == pytest.approx(1.2, rel=1e-12)


def test_mpc_lines_and_packed_epochs():
    assert gs.unpack_epoch("K24AH") == pytest.approx(ga.julian_day_number(2024, 10, 17))
    with pytest.raises(ga.AstroError):
        gs.unpack_epoch("X99ZZ")
    asteroid = _columns(194, {1: "00001", 9: " 3.33", 15: " 0.15", 21: "K2555", 27: "188.70269", 38: " 73.27343",
                              49: " 80.25221", 60: " 10.58780", 71: "0.0794013", 81: " 0.21424651",
                              93: "  2.7660512", 167: "(1) Ceres"})
    parsed = gs.parse_mpc_line(asteroid)
    assert parsed["kind"] == "asteroid" and parsed["name"] == "(1) Ceres" and parsed["a"] == 2.7660512
    assert parsed["H"] == 3.33 and parsed["epoch"] == pytest.approx(ga.julian_day_number(2025, 5, 5))
    comet = _columns(160, {1: "0001P", 15: "2061", 20: "07", 23: "28.7450", 31: " 0.583276", 42: "0.967984",
                           52: "112.4325", 62: " 59.8547", 72: "162.1990", 82: "20240101", 92: " 4.0", 97: " 6.0",
                           103: "1P/Halley"})
    parsed = gs.parse_mpc_line(comet)
    assert parsed["kind"] == "comet" and parsed["name"] == "1P/Halley" and parsed["q"] == 0.583276
    assert parsed["tp"] == pytest.approx(ga.julian_day_number(2061, 7, 28.745)) and parsed["K1"] == 15.0
    with pytest.raises(ga.AstroError, match="MPCORB"):
        gs.parse_mpc_line("not an element line")
    with pytest.raises(ga.AstroError, match="q"):
        gs.normalise({"e": 0.1, "i": 1, "node": 1, "peri": 1, "tp": 1})


def test_small_body_ephemeris_and_limits():
    elements = {"name": "test", "e": 0.2, "a": 2.5, "i": 10, "node": 80, "peri": 70, "m": 0, "epoch": 2460600.5,
                "H": 5.0, "G": 0.15}
    result = gs.small_body(elements, {"start": "2026-10-01", "days": 3, "step_hours": 24}, BOLOGNA)
    assert len(result["rows"]) == 4 and result["orbit"]["period_years"] == pytest.approx(2.5 ** 1.5, rel=1e-3)
    row = result["rows"][0]
    assert {"ra", "dec", "magnitude", "altitude", "azimuth", "elongation_deg", "constellation"} <= row.keys()
    with pytest.raises(ga.AstroError, match="at most"):
        gs.small_body(elements, {"start": "2026-01-01", "days": 500, "step_hours": 1})


def test_meteor_shower_peaks_2026():
    result = gs.meteor_showers(2026, BOLOGNA)
    peaks = {row["code"]: row["peak"]["utc"][:10] for row in result["showers"]}
    assert peaks["PER"] in ("2026-08-12", "2026-08-13") and peaks["GEM"] in ("2026-12-13", "2026-12-14")
    assert peaks["QUA"].startswith("2026-01-0")
    perseids = next(r for r in result["showers"] if r["code"] == "PER")
    assert perseids["moon_illuminated_percent"] < 5             # new moon of 12 August 2026 (the solar eclipse)
    assert perseids["radiant_best_dark"]["altitude_deg"] > 40 and perseids["expected_rate_per_hour"] > 50
    only = gs.meteor_showers(2026, None, "leonids")
    assert [r["code"] for r in only["showers"]] == ["LEO"] and "radiant_best_dark" not in only["showers"][0]


SBDB_ANSWER = {
    "object": {"fullname": "4 Vesta (A807 FA)", "kind": "an", "des": "4"},
    "orbit": {"epoch": "2461000.5", "orbit_id": "JPL 36",
              "elements": [{"name": "e", "value": "0.0894"}, {"name": "a", "value": "2.3615"},
                           {"name": "q", "value": "2.1504"}, {"name": "i", "value": "7.144"},
                           {"name": "om", "value": "103.70"}, {"name": "w", "value": "151.53"},
                           {"name": "ma", "value": "26.8"}, {"name": "tp", "value": "2460900.1"}]},
    "phys_par": [{"name": "H", "value": "3.25"}, {"name": "G", "value": "0.32"}]}


def test_sbdb_answer_parsed():
    from engine.domains.science.astronomy import AstronomyError, parse_sbdb

    elements = parse_sbdb(SBDB_ANSWER)
    assert elements["name"] == "4 Vesta (A807 FA)" and elements["kind"] == "asteroid" and elements["q"] == 2.1504
    assert elements["tp"] == 2460900.1 and elements["H"] == 3.25 and "JPL 36" in elements["source"]
    with pytest.raises(AstronomyError, match="several objects"):
        parse_sbdb({"list": [{"name": "Halley"}, {"name": "Halley-Bopp"}]})
    with pytest.raises(AstronomyError, match="not found"):
        parse_sbdb({"message": "specified object was not found"})


def test_small_body_tool_declares_before_fetching(services, monkeypatch):
    import engine.domains.science.astronomy as astronomy
    from engine.domains.science.astronomy import tools as astronomy_tools
    from engine.domains.science.astronomy.tools import AstroSmallBodyTool

    _only_modules(monkeypatch, {"numpy", "astropy"})
    events, order, captured = [], [], {}

    async def fetch(url):
        order.append((url, list(statuses(events))))
        return json.dumps(SBDB_ANSWER)

    async def fake_compute(context, operation, args, arguments, needs_place=False, timeout_s=None):
        from engine.tools.framework.base import ToolResult
        captured.update(operation=operation, args=args)
        return ToolResult("position computed")

    monkeypatch.setattr(astronomy, "fetch_text", fetch)
    monkeypatch.setattr(astronomy_tools, "compute", fake_compute)
    result = asyncio.run(AstroSmallBodyTool().run({"object": "Vesta", "days": 5}, context_for(services, events=events)))
    assert result.ok and result.output.startswith("Orbital elements: JPL Small-Body Database, solution JPL 36")
    assert order[0][0] == "https://ssd-api.jpl.nasa.gov/sbdb.api?sstr=Vesta&phys-par=1"
    assert any("Small-Body" in text for text in order[0][1])           # declared BEFORE the contact
    assert not [e for e in events if e.type == "permission_request"]
    assert captured["operation"] == "small_body" and captured["args"]["elements"]["q"] == 2.1504
    assert captured["args"]["days"] == 5 and "source" not in captured["args"]["elements"]

    order.clear()
    given = asyncio.run(AstroSmallBodyTool().run({"mpc_line": "x" * 120}, context_for(services)))
    assert given.ok and order == [] and captured["args"]["mpc_line"] == "x" * 120
    nothing = asyncio.run(AstroSmallBodyTool().run({}, context_for(services)))
    assert not nothing.ok and order == []


def test_declaration_has_the_new_tool_and_service():
    from engine.domains.framework import registry

    agent = registry.get("astronomy")
    assert registry.validate(agent) == []
    assert "jpl_sbdb" in {s.key for s in agent.online} and "astro_small_body" in agent.auto_tools
    assert any(getattr(f, "name", "") == "astro_small_body" for f in agent.agent_tools)


@pytest.mark.parametrize("text,offered", [
    ("dove si trova la cometa stasera?", True), ("quando ci sono le stelle cadenti di agosto?", True),
    ("how bright is the comet Tsuchinshan-ATLAS now?", True), ("the Perseids peak this week", True),
    ("metti la stella cometa sul presepe", False), ("log the runs to Comet ML", False),
    ("Asteroids game for Atari", False)])
def test_offering(text, offered):
    from tests.unit.domains.science.astronomy.test_astronomy_agent import _decide

    assert (_decide(text) == "trigger") is offered, text
