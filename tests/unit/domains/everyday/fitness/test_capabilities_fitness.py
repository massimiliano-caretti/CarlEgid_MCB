"""
Fitness: running / endurance plans, race predictions, training readiness and the offline food table
(engine/domains/everyday/fitness/endurance.py, fitness_endurance, fitness_readiness, food_nutrition shared with Biology):

  - the plan rules computed independently: weekly rise <= 10 %, a cut-back week every fourth, the taper, a long run
    within its cap, the race in the last week; the NHS Couch to 5K weeks;
  - Riegel's formula against hand-computed values;
  - readiness: green with steady values, red for a HRV crash, amber for a raised resting HR / short sleep;
  - the tools return computed text and mark the chat as holding health data; the declaration is valid and lists them.
"""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from engine.domains.everyday.fitness import endurance
from tests.unit.domains.everyday.fitness.test_fitness_agent import _context, _run


def test_marathon_plan_rules():
    plan = endurance.running_plan("marathon", "intermediate", days=5, weeks=16, current_km=30)
    weeks = plan["plan"]
    assert len(weeks) == 16 and [w["phase"] for w in weeks[-3:]] == ["taper", "taper", "taper"]
    full = [w["km"] for w in weeks[:13] if w["phase"] != "cut-back"]
    assert all(b <= a * 1.1 + 0.05 for a, b in zip(full, full[1:]))           # at most +10 % a week
    assert [w["week"] for w in weeks if w["phase"] == "cut-back"] == [4, 8, 12]
    assert plan["peak_km"] == 65 and max(w["km"] for w in weeks[:13]) == 65
    for week in weeks[:-1]:
        long_run = next(s["km"] for s in week["sessions"] if s["session"] == "long run")
        assert long_run <= endurance.LONG_RUN_CAP_KM["marathon"] and long_run <= week["km"] * 0.3 + 0.05
        assert len(week["sessions"]) == 5 and week["easy_share"] >= 0.8
    race_week = weeks[-1]
    assert race_week["sessions"][0] == {"session": "race", "km": 42.2, "intensity": "race pace"}


def test_beginner_plan_lowers_an_unreachable_peak():
    plan = endurance.running_plan("5k", "beginner", days=3, current_km=10)
    assert plan["weeks"] == 8 and plan["peak_km"] == pytest.approx(10 * 1.1 ** 5, abs=0.1)
    assert "Peak lowered" in plan["notes"][0]
    assert not any("intervals" in s["session"] for w in plan["plan"] for s in w["sessions"])   # beginners: easy
    with pytest.raises(endurance.EnduranceError):
        endurance.running_plan("ultra", "beginner")
    with pytest.raises(endurance.EnduranceError):
        endurance.running_plan("10k", "beginner", days=7)


def test_couch_to_5k():
    plan = endurance.couch_to_5k()
    assert plan["weeks"] == 9 and all(len(w["sessions"]) == 3 for w in plan["plan"])
    assert plan["plan"][0]["sessions"][0]["running_min"] == 8                 # 8 x 1 min
    assert plan["plan"][-1]["sessions"][0]["running_min"] == 30
    assert "8 x (run 1 min, walk 1.5 min)" in endurance.plan_markdown(plan)
    assert endurance.running_plan("c25k")["goal"] == "couch_to_5k"


def test_riegel_predictions():
    result = endurance.race_predictions(10, "50:00")
    marathon = next(r for r in result["predictions"] if r["race"] == "marathon")
    expected = 3000 * (42.195 / 10) ** 1.06                                   # = 13,786 s
    h, m, s = (int(x) for x in marathon["time"].split(":"))
    assert abs(h * 3600 + m * 60 + s - expected) <= 1
    assert result["from"]["pace_per_km"] == "05:00"
    assert endurance.parse_duration("1:00:00") == 3600 and endurance.parse_duration(25) == 1500
    with pytest.raises(endurance.EnduranceError):
        endurance.parse_duration("abc")


def _rows(days=20, hrv=60.0, rhr=50.0, sleep=7.5, today=None):
    start = date(2026, 9, 1)
    rows = [{"date": str(start + timedelta(days=i)), "hrv_ms": hrv * (1 + 0.05 * math.sin(i)),
             "resting_hr": rhr + (i % 3) - 1, "sleep_h": sleep} for i in range(days)]
    if today:
        rows[-1].update(today)
    return rows


def test_readiness_traffic_light():
    green = endurance.readiness(_rows())
    assert green["status"] == "green" and green["details"]["hrv"]["baseline_ms"] == pytest.approx(60, rel=0.05)
    red = endurance.readiness(_rows(today={"hrv_ms": 35}))
    assert red["status"] == "red" and "HRV today is more than 1 SD below" in red["reasons"][0]
    amber = endurance.readiness(_rows(today={"resting_hr": 57, "sleep_h": 6.5}))
    assert amber["status"] == "amber" and len(amber["reasons"]) == 2
    spike = endurance.readiness(_rows(), acwr=1.7)
    assert spike["status"] == "red"
    with pytest.raises(endurance.EnduranceError, match="8 days"):
        endurance.readiness(_rows(days=5))


def test_readiness_from_csv(tmp_path):
    path = tmp_path / "daily.csv"
    rows = _rows(today={"hrv_ms": 35})
    path.write_text("Date;HRV;RHR;Sleep\n" + "".join(
        f"{r['date']};{str(round(r['hrv_ms'], 1)).replace('.', ',')};{r['resting_hr']};7,5\n" for r in rows))
    parsed = endurance.read_rows(path)
    assert parsed[0]["hrv_ms"] and endurance.readiness(parsed)["status"] == "red"


def test_tools(services, tmp_path):
    from engine.formats.health.privacy import health_data_marked
    from engine.domains.everyday.fitness.tools import FitnessEnduranceTool, FitnessReadinessTool

    context = _context(services, conversation_id="fit-chat")
    plan = _run(FitnessEnduranceTool(), {"action": "plan", "goal": "half_marathon", "level": "intermediate",
                                         "days": 4, "current_km": 30}, context)
    assert plan.ok and "Plan: half_marathon, intermediate, 4 days / week, 12 weeks" in plan.output
    assert "not medical advice" in plan.output
    predicted = _run(FitnessEnduranceTool(), {"action": "race_predict", "distance_km": 5, "time": "25:00"}, context)
    assert predicted.ok and '"time": "0:52:07"' in predicted.output
    bad = _run(FitnessEnduranceTool(), {"action": "plan", "goal": "ultra"}, context)
    assert not bad.ok and "fitness_endurance" in bad.output
    ready = _run(FitnessReadinessTool(), {"rows": _rows()}, context)
    assert ready.ok and '"status": "green"' in ready.output
    assert health_data_marked(context)


def test_declaration_lists_the_new_tools():
    from engine.domains.framework import registry

    agent = registry.get("fitness")
    assert registry.validate(agent) == []
    names = {getattr(f, "name", "") for f in agent.agent_tools}
    assert {"fitness_endurance", "fitness_readiness", "food_nutrition"} <= names
    assert {"fitness_endurance", "fitness_readiness"} <= set(agent.auto_tools)
