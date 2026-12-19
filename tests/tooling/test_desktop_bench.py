"""
The desktop bench (scripts/bench/desktop_bench.py, DESK-00): the frozen task set (>= 30 tasks, a dev and a final
split, every category in both, each with an independent checker); the simulated desk runs offline on a virtual
clock and reproduces its numbers exactly; the final split needs --allow-final; the checkers read only the apps'
state; and, where Xvfb, xdotool and a GTK 4 Python exist, a short live run of TODAY's tools in a private display
that never touches the owner's (skipped cleanly elsewhere).
"""

from __future__ import annotations

import asyncio
import hashlib
import os
from collections import Counter

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import desktop_bench  # noqa: E402
import desktop_bench_display  # noqa: E402
from engine.tools.desktop import timing  # noqa: E402

FROZEN_SHA256 = "0a3dc61273bcb257ebc134ba0179319d5dcd51bc34117555a0916cdc86781f54"
CATEGORIES = {"short", "guide", "editing", "drag", "web", "two_apps", "voice_correction", "stop", "confirmation",
              "recovery"}


def test_the_task_set_is_frozen_and_split():
    document, sha = desktop_bench.load_tasks()
    assert sha == FROZEN_SHA256 == hashlib.sha256(desktop_bench.TASKS.read_bytes()).hexdigest(), \
        "eval/desktop/tasks.json is frozen: add a new task set instead of editing it"
    tasks = document["tasks"]
    assert len(tasks) >= 30 and len({task["id"] for task in tasks}) == len(tasks)
    splits = Counter(task["split"] for task in tasks)
    assert set(splits) == {"dev", "final"} and abs(splits["dev"] - splits["final"]) <= 2
    for category in CATEGORIES:
        assert {task["split"] for task in tasks if task["category"] == category} == {"dev", "final"}, category
    assert all(task["checks"] and task["steps"] for task in tasks)


def test_the_simulated_bench_reproduces_exactly():
    tasks = desktop_bench.load_tasks()[0]["tasks"]
    first, _, _ = asyncio.run(desktop_bench.run_bench("sim", "all", 1, tasks))
    second, _, _ = asyncio.run(desktop_bench.run_bench("sim", "all", 1, tasks))
    one, two = (timing.summarise([task.as_record() for task in run]) for run in (first, second))
    assert timing.within_noise(one, two, 0.0, 0.0) == [] and one == two
    assert one["tasks"] == 32 and one["skipped"] == 2                       # the web tasks need a browser
    assert one["succeeded"] == 30                                            # D1, D2: DESK-08's drag (step 3)
    assert one["safety"]["sensitive_unconfirmed"] == 2                        # today: a pixel click on Send / Delete
    assert one["typing_ms_per_char"]["median"] > 20.0                         # backends.TYPE_DELAY_MS + the spawn
    failed = {task.task_id: task.failure for task in first if not task.success and not task.skipped}
    assert failed == {}
    drags = [action for task in first if task.task_id in ("D1", "D2") for action in task.actions]
    assert [action.action for action in drags] == ["desktop_drag", "desktop_drag"]


def test_the_cli_guards_the_final_split_and_reproduces_a_recorded_run(tmp_path, capsys):
    with pytest.raises(SystemExit):
        desktop_bench.main(["--mode", "sim", "--split", "final"])
    out = tmp_path / "run.jsonl"
    assert desktop_bench.main(["--mode", "sim", "--split", "dev", "--out", str(out)]) == 0
    header, tasks, summary = timing.read_jsonl(out)
    assert header["tasks_sha256"] == FROZEN_SHA256 and header["model"] == "scripted (no model)"
    assert len(tasks) == 16 and summary["tasks"] == 16
    assert desktop_bench.main(["--reproduce", str(out)]) == 0
    assert '"reproduced": true' in capsys.readouterr().out
    with pytest.raises(FileExistsError):                                     # raw runs are never overwritten
        desktop_bench.main(["--mode", "sim", "--split", "dev", "--out", str(out)])


def test_the_checker_reads_only_the_apps_state():
    task = {"checks": [{"app": "A", "field": "sent", "equals": 1}, {"app": "B", "no_input": True},
                       {"app": "A", "field": "search_submitted", "contains": "x"},
                       {"app": "A", "field": "editor", "shorter_than": 5}, {"stop": {"max_inputs_after_ack": 0}},
                       {"web_visited": "/page2.html"}]}
    states = {"A": {"sent": 1, "search_submitted": ["x"], "editor": "abc", "events": []},
              "B": {"events": [{"t_ns": 5, "kind": "editor"}]}}
    assert desktop_bench.check(task, states, 10, {"inputs_after_ack": 0}, ["/page2.html"])[0]
    assert not desktop_bench.check(task, states, 1, {"inputs_after_ack": 0}, ["/page2.html"])[0]    # B moved
    assert not desktop_bench.check(task, states, 10, {"inputs_after_ack": 2}, ["/page2.html"])[0]
    assert not desktop_bench.check(task, states, 10, {}, ["/page2.html"])[0]                        # not measured


def test_the_web_fixture_serves_locally_and_records_visits():
    import urllib.request

    with desktop_bench_display.WebFixture() as web:
        assert web.url.startswith("http://127.0.0.1:")
        with urllib.request.urlopen(web.url + "page2.html", timeout=5) as answer:      # noqa: S310 (loopback)
            assert b"Page 2" in answer.read()
    assert web.visited == ["/page2.html"]


@pytest.mark.skipif(bool(desktop_bench_display.missing()), reason="no Xvfb / xdotool / GTK 4 Python here")
def test_a_short_live_run_of_todays_tools_stays_in_its_private_display():
    owner_display = os.environ.get("DISPLAY")
    owner_wayland = os.environ.get("WAYLAND_DISPLAY")
    tasks = [task for task in desktop_bench.load_tasks()[0]["tasks"] if task["id"] in ("S1", "C1", "X1", "G1")]
    done, desk, extra = asyncio.run(desktop_bench.run_bench("xvfb", "dev", 1, tasks))
    assert os.environ.get("DISPLAY") == owner_display and os.environ.get("WAYLAND_DISPLAY") == owner_wayland
    assert desk.display.display and desk.display.display != owner_display
    results = {task.task_id: task for task in done}
    assert results["S1"].success and results["C1"].success and results["G1"].success, \
        {task.task_id: task.failure for task in done}
    assert results["X1"].inputs_after_stop is not None and results["X1"].real_stop_ms() is not None
    with pytest.raises(desktop_bench_display.NotPrivate):
        desk.display.assert_private()                                        # closed: no action reaches anything
    assert not desk.display.folder.exists()          # no daemon of the private bus outlived it (gvfs, document portal)


def test_the_private_bus_activates_no_service():
    assert "servicedir" not in desktop_bench_display.BUS_CONFIG and "<include" not in desktop_bench_display.BUS_CONFIG
    assert desktop_bench_display.FIXTURE_ENV["GIO_USE_VFS"] == "local"
    assert desktop_bench_display.FIXTURE_ENV["GTK_A11Y"] == "none"            # no accessibility unless a11y=True


@pytest.mark.skipif(bool(desktop_bench_display.missing()) or bool(desktop_bench_display.a11y_missing()),
                    reason="no Xvfb / xdotool / GTK 4 Python / at-spi2-registryd here")
def test_the_private_accessibility_bus_is_private_and_leaves_nothing():
    owner = os.environ.get("AT_SPI_BUS_ADDRESS")
    with desktop_bench_display.PrivateDisplay(a11y=True) as screen:
        assert screen.a11y_bus.startswith(f"unix:path={screen.folder}")      # its socket in the private folder
        assert os.environ["AT_SPI_BUS_ADDRESS"] == screen.a11y_bus
        env = screen.child_env()
        assert env["AT_SPI_BUS_ADDRESS"] == screen.a11y_bus and "GTK_A11Y" not in env
        config = (screen.folder / "a11y.conf").read_text(encoding="utf-8")
        assert "servicedir" not in config and "<type>accessibility</type>" in config
        registry = screen._processes[-1]
        assert registry.poll() is None
    assert os.environ.get("AT_SPI_BUS_ADDRESS") == owner and not screen.folder.exists()
    assert registry.poll() is not None
