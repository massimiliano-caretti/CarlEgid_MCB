"""
The evaluation lab's routes (LAB-1, engine/api/routes/system/eval_lab.py), owner only (the route inventory checks the
403): the overview (the metric, the cases, the offers, the last gate, the idle runs' switch OFF), the gate run in a
child process, an offer pinned or dismissed by the user's click.
"""

from __future__ import annotations

import asyncio
import sys

import pytest
from fastapi import HTTPException

from engine.agents.lab.lab_files import LabFiles
from engine.agents.replay.records import ReplayFiles, append_line
from engine.api.routes.system import eval_lab as routes
from engine.security.auth.access_policy import Access

OWNER = Access(user=None, local=True)


def test_the_overview_shows_the_metric_the_cases_and_the_switch_off(services):
    files = ReplayFiles(services.settings.paths.data_dir, None)
    append_line(files.cases_file, {"format": 1, "id": "c1", "user_id": None, "title": "Draw a goldfish",
                                   "source": {"request": "Draw a goldfish", "model": "m9"}, "baseline": {}})
    append_line(files.results_file, {"suite_run": "s1", "case_id": "c1", "seconds": 1800, "passed": True,
                                     "verified": True, "started_at": "2026-12-18T01:00:00"})
    LabFiles(services.settings.paths.data_dir, None).add_gate({"id": "g1", "ok": True, "per_case": [], "lost": []})
    view = routes.overview(services, OWNER)
    assert view["metric"]["headline"]["verified_per_hour"] == 2.0 and view["metric"]["headline"]["model"] == "m9"
    kinds = {row["id"]: row["kind"] for row in view["ledger"]}
    assert kinds["c1"] == "replay" and "text-answer" in kinds and kinds["text-answer"] == "scripted"
    assert view["gate"]["id"] == "g1" and view["gate_running"] is False and view["offers"] == []
    assert view["idle"]["enabled"] is False and view["problems"] == []


def test_the_gate_runs_as_a_child_process_and_one_at_a_time(services, tmp_path, monkeypatch):
    fake = tmp_path / "fake_gate.py"
    fake.write_text('import json, sys\nprint("working")\nprint(json.dumps({"id": "g9", "ok": False, "lost": [{"case_id": "x"}],'
                    ' "needs_live_run": [], "deterministic": {}, "argv": sys.argv[1:]}))\n', encoding="utf-8")
    monkeypatch.setattr(routes, "GATE_SCRIPT", fake)
    report = asyncio.run(routes.run_gate(OWNER, services))
    assert report["id"] == "g9" and not report["ok"]
    assert report["argv"][:3] == ["--json", "--save", "--data-dir"]
    routes._gate_running.add("guest")
    try:
        with pytest.raises(HTTPException) as busy:
            asyncio.run(routes.run_gate(OWNER, services))
        assert busy.value.status_code == 409
    finally:
        routes._gate_running.discard("guest")
    fake.write_text("import sys\nsys.exit(2)\n", encoding="utf-8")
    with pytest.raises(HTTPException) as failed:
        asyncio.run(routes.run_gate(OWNER, services))
    assert failed.value.status_code == 500 and sys.executable


def test_an_unknown_offer_is_404_and_a_dismissed_one_is_recorded(services):
    with pytest.raises(HTTPException) as missing:
        asyncio.run(routes.pin_offer("nope", routes.PinOfferBody(), OWNER, services))
    assert missing.value.status_code == 404
    with pytest.raises(HTTPException):
        asyncio.run(routes.dismiss_offer("nope", OWNER, services))
    ReplayFiles(services.settings.paths.data_dir, None).write_run({"id": "rp1", "user_id": None, "status": "done"})
    assert asyncio.run(routes.dismiss_offer("rp1", OWNER, services)) == {"dismissed": True}
    assert LabFiles(services.settings.paths.data_dir, None).dismissed() == ["rp1"]
