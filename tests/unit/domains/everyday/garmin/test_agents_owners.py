"""
One owner per concept across the domain agents: one engine function, one agent offered by trigger (the routing corpus,
tests/unit/domains/framework/test_domain_routing_corpus.py SHARED), and the other agent's playbook / boundary naming the owner.

  - fitness / garmin: the maximum heart rate estimate (Tanaka), the zones and the load model (ACWR and the
    fitness-fatigue balance) are the Fitness agent's functions; Garmin feeds them the user's data; running race plans
    are Fitness' (fitness_endurance), Garmin's plan is for structured watch workouts;
  - biology / bioinformatics: growth curves only in engine/domains/science/biology/growth.py (bio_lab refuses them and names
    Biology); ddCt stays bioinformatics' bio_lab;
  - astronomy / physics / geography / naval: tides only through astro_tides, Kepler's laws only in physics
    (kepler_orbit with a planet), the Sun out of geography's tools;
  - biology / cooking: the food-composition table through cooking's food_nutrition;
  - electrical / electronics: cable voltage drops no longer pull the electronics calculator into the main loop.
"""

from __future__ import annotations

import asyncio
import math
import re
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

UTC = timezone.utc


def _agent(name):
    from engine.domains.framework import registry
    return registry.get(name)


def _tool_names(name):
    agent = _agent(name)
    return {factory().name for factory in agent.agent_tools} | set(agent.tools)


# --------------------------------------------------------------------------- #
# Fitness / Garmin
# --------------------------------------------------------------------------- #

@pytest.fixture()
def store(tmp_path):
    from engine.domains.everyday.garmin.store import GarminStore
    return GarminStore(tmp_path / "garmin.sqlite3", UTC)


def test_garmin_estimates_max_hr_with_the_fitness_formula(store):
    from engine.domains.everyday.fitness import body
    from engine.domains.everyday.garmin import analysis

    store.put_meta("profile", {"age": 40})
    limits = analysis.heart_limits(store, date(2026, 10, 10))
    assert limits["max_hr"] == pytest.approx(body.max_heart_rate(40)) == pytest.approx(180.0)    # 208 - 0.7 x 40
    assert "Tanaka" in limits["max_source"] and "ESTIMATE" in limits["max_source"]


def test_garmin_zones_are_the_fitness_zones():
    from engine.domains.everyday.fitness import body
    from engine.domains.everyday.garmin import analysis

    assert analysis.ZONE_BOUNDS == (0.5, 0.6, 0.7, 0.8, 0.9, 1.0)
    garmin = analysis.zones({"max_hr": 190.0})
    fitness = body.heart_rate_zones(max_hr=190.0)["zones"]
    assert [(z, round(lo), round(hi)) for z, lo, hi in garmin] == \
        [(z["zone"], z["bpm_low"], z["bpm_high"]) for z in fitness]


def test_garmin_training_status_uses_the_shared_load_model(store):
    from engine.domains.everyday.fitness import load
    from engine.domains.everyday.garmin import analysis
    from engine.domains.everyday.garmin.store import to_ts

    limits = {"max_hr": 190.0, "rest_hr": 50.0, "gender": "male"}
    today = date(2026, 10, 10)
    for days_ago, seconds in ((1, 1800), (5, 2400), (12, 3600), (30, 1200)):
        start = to_ts(datetime.combine(today - timedelta(days=days_ago), datetime.min.time(), UTC) + timedelta(hours=7))
        store.put_activity({"id": f"act:{start}", "start": start, "sport": "running", "duration_s": seconds,
                            "hr_seconds": {"150": seconds}})
    status = analysis.load_status(store, today, limits)
    daily = analysis.daily_training(store, today - timedelta(days=84), today, limits)
    by_day = {date.fromisoformat(day): value[0] for day, value in daily.items()}
    expected = load.balance(by_day, today)
    assert status["acute"] == pytest.approx(expected["acute"]) and status["chronic"] == pytest.approx(expected["chronic"])
    assert status["balance"] == pytest.approx(expected["chronic"] - expected["acute"])
    assert status["acwr"] == load.acwr(by_day, today)["rolling_acwr"]
    week = sum(v for d, v in by_day.items() if d > today - timedelta(days=7))
    month = sum(v for d, v in by_day.items() if d > today - timedelta(days=28))
    assert status["acwr"] == pytest.approx(round(week / (month / 4), 2))     # the 7:28 ratio, as before


def test_fitness_fatigue_balance_by_hand():
    from engine.domains.everyday.fitness import load

    start = date(2026, 1, 1)
    result = load.balance({start: 100.0, start + timedelta(days=1): 0.0})
    ka, kc = 2 / 8, 2 / 43
    acute = ka * 100 * (1 - ka)
    chronic = kc * 100 * (1 - kc)
    assert result["acute"] == pytest.approx(acute) and result["chronic"] == pytest.approx(chronic)
    assert result["balance"] == pytest.approx(chronic - acute)


def test_fitness_and_garmin_playbooks_name_the_owner():
    from engine.domains.framework.registry import playbook_text

    garmin = " ".join(playbook_text(_agent("garmin")).split())
    assert "belong to the Fitness agent" in garmin and "Fitness agent (fitness_endurance)" in garmin
    assert "Garmin agent computes the user's" in " ".join(playbook_text(_agent("fitness")).split())
    assert "garmin" in _agent("fitness").boundary and "fitness" in _agent("garmin").boundary


# --------------------------------------------------------------------------- #
# Biology / Bioinformatics / Chemistry / Cooking
# --------------------------------------------------------------------------- #

def test_growth_curves_have_one_implementation():
    from engine.domains.science.bioinformatics import bench
    from engine.domains.science.biology import growth

    assert not hasattr(bench, "growth_curve")
    times = [0, 1, 2, 3, 4, 5, 6, 7, 8]
    values = [0.05 * math.exp(0.7 * max(0, t - 2)) if t < 7 else 0.05 * math.exp(3.5) for t in times]
    text = growth.growth_curve(times, values).text()
    mu = float(re.search(r"mu_max = ([\d.]+)", text).group(1))
    lag = float(re.search(r"lag time \(tangent method\) = ([\d.]+)", text).group(1))
    assert mu == pytest.approx(0.7, abs=1e-3) and lag == pytest.approx(2.0, abs=1e-3)


def test_bio_lab_refuses_growth_curves_and_names_biology():
    from engine.domains.science.bioinformatics.tools import BioLabTool

    tool = BioLabTool()
    assert "growth_curve" not in tool.OPERATIONS and "growth_curve" not in tool.description
    assert "ddct" in tool.OPERATIONS                                        # qPCR ddCt stays here
    result = asyncio.run(tool.run({"operation": "growth_curve", "args": {}}, SimpleNamespace()))
    assert not result.ok and "Biology agent" in result.output


def test_bio_playbooks_name_the_owners():
    from engine.domains.framework.registry import playbook_text

    biology, bioinformatics = playbook_text(_agent("biology")), playbook_text(_agent("bioinformatics"))
    assert "hand the ddCt to the Bioinformatics agent" in biology and "qPCR ddCt from the RDML" not in biology
    assert "You own growth curves" in biology and "speciation diagrams" in biology
    assert "you own qPCR ddCt" in bioinformatics and "Growth curves and enzyme kinetics belong to the" in bioinformatics


def test_biology_reads_the_cooking_food_table():
    tools = _tool_names("biology")
    assert "food_nutrition" in tools
    assert "food_nutrition" in _agent("biology").auto_tools


def test_mmcif_files_also_offer_bioinformatics():
    from engine.domains.framework.on_demand import Candidate, file_match

    agent = _agent("bioinformatics")
    candidate = Candidate(agent.name, agent.description, "domain", agent.triggers, agent.files, agent.examples)
    assert file_match(candidate, ["1abc.cif"]) and file_match(candidate, ["7xyz.mmcif"])
    assert file_match(candidate, ["af-p12345-f1-model_v4.cif"])
    assert not file_match(candidate, ["aspirin.cif"])                     # a small molecule: chemistry's alone
    assert "bioinformatics" in _agent("chemistry").boundary


# --------------------------------------------------------------------------- #
# Astronomy / Physics / Geography / Naval
# --------------------------------------------------------------------------- #

def test_astro_compute_has_no_tides_nor_kepler():
    from engine.domains.science.astronomy.tools import AstroComputeTool

    tool = AstroComputeTool()
    assert "tides" not in tool.OPERATIONS and "kepler" not in tool.OPERATIONS
    assert "astro_tides" in tool.description and "kepler" not in tool.description
    assert "astro_tides" in _tool_names("astronomy")


def test_physics_kepler_with_a_planet():
    from engine.domains.science.physics import theory

    jupiter = theory.kepler_orbit(planet="Giove")
    assert jupiter["period_days"] / 365.25 == pytest.approx(11.86, abs=0.01)
    earth = theory.kepler_orbit(planet="earth")
    assert earth["period_days"] == pytest.approx(365.256, abs=0.01)
    assert earth["mean_orbital_speed_m_s"] / 1000 == pytest.approx(29.78, abs=0.02)
    with pytest.raises(theory.PhysicsError):
        theory.kepler_orbit(planet="pluto")


def test_the_sun_and_tides_belong_to_astronomy():
    from engine.domains.framework.registry import playbook_text

    assert "astro_compute" not in _tool_names("geography")
    assert "belong to the Astronomy agent" in playbook_text(_agent("geography"))
    assert "You own tides" in playbook_text(_agent("astronomy"))
    assert "tide predictions to astronomy" in _agent("naval").boundary
    assert "kepler_orbit with a planet" in playbook_text(_agent("physics"))
    assert "geologic eras to geography" in _agent("history").boundary


# --------------------------------------------------------------------------- #
# Electrical / Electronics
# --------------------------------------------------------------------------- #

def test_cable_voltage_drops_do_not_pull_the_electronics_calculator():
    electronics = re.compile(_agent("electronics").main_keywords)
    assert not electronics.search("calcola la caduta di tensione su un cavo da 2.5 mm2")
    assert not electronics.search("sezione del cavo per un forno da 3 kw")
    assert electronics.search("calcola la resistenza per il led") and electronics.search("filtro rc")
