"""
scripts/dev/start_load.py (I217 M2 g): the summary of fabricated runs (medians of the timings, the exact counts as
the set of their values), and one real start in a child process (slow): it loads the engine and no domain agent.py.
"""

from __future__ import annotations

from pathlib import Path

from scripts.dev import start_load


def _run(seconds, engine, rss, turns_s=None):
    loaded = {"engine": engine, "domains": 10, "tools_mods": 3, "agent_py": 0, "rss_mb": rss}
    row = {"start_s": seconds, "start": loaded}
    if turns_s is not None:
        row.update(turns_s=turns_s, after={**loaded, "engine": engine + 5}, answers=["One.", "Two."], tools=9)
    return row


def test_the_summary_takes_medians_and_keeps_every_count():
    report = start_load.summary({"start": [_run(2.0, 100, 150.0), _run(3.0, 100, 151.0), _run(9.0, 101, 149.0)],
                                 "turns": [_run(2.5, 100, 150.0, 1.0), _run(2.0, 100, 152.0, 2.0)]})
    assert report["start_s"] == 3.0 and report["start_rss_mb"] == 150.0
    assert report["start_engine"] == [100, 101] and report["start_agent_py"] == [0]
    assert report["turns_only_s"] == 1.5 and report["turns_total_s"] == 3.75 and report["turns_engine"] == [105]
    assert report["answers"] == ["One.", "Two."] and report["tools"] == 9 and report["runs"] == 3


def test_one_real_start_loads_no_agent_py(tmp_path: Path):
    modules = tmp_path / "domains.txt"
    row = start_load.run_child(tmp_path / "g", "start", str(modules))
    assert row["mode"] == "start" and row["start_s"] > 0
    assert row["start"]["engine"] > 500 and row["start"]["agent_py"] == 0
    names = modules.read_text(encoding="utf-8").splitlines()
    assert names and all(name.startswith("engine.domains.") for name in names)
    assert not [name for name in names if name.endswith(".agent")]
