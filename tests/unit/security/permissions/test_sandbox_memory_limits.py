"""The sandbox's memory limit (split from test_sandbox_and_impact.py, which may only shrink): by default the rlimit
one, never the kernel OOM killer (its GNOME "memory almost full" pop-up on every run, 2026-11-06); the real cgroup kill
is opt-in with CARLEGID_REAL_OOM_TEST=1, and the systemd-scope argv is checked without running it."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time

import pytest

from engine.sandbox import core as sb
from tests.unit.security.permissions.test_sandbox_and_impact import PYTHON, fake_home, limited_plan  # noqa: F401


@pytest.mark.skipif(os.name != "posix", reason="POSIX limits")
def test_memory_and_cpu_limits_kill_with_a_clear_reason(tmp_path, fake_home, monkeypatch):
    # The cgroup (systemd scope) limit ends the hog through the kernel OOM killer, and GNOME then shows the owner an
    # "Application terminated: memory almost full" pop-up on every run (2026-11-06: 17 in two days, all this test).
    # By default the memory limit is the rlimit one (the allocation fails, MemoryError: no OOM kill, no pop-up);
    # CARLEGID_REAL_OOM_TEST=1 runs the real cgroup kill (the systemd-scope argv is covered without it as well).
    if os.environ.get("CARLEGID_REAL_OOM_TEST") != "1":
        monkeypatch.setitem(sb._probe_cache, "systemd", False)
    hog = "x = bytearray(600 * 1024 * 1024)\nx[::4096] = b'1' * len(x[::4096])\nprint('survived')"
    plan = limited_plan(sb.ResourceLimits(cpu_s=30, memory_mb=96, open_files=256, processes=0), tmp_path)
    result = asyncio.run(sb.run_sandboxed(plan, [PYTHON, "-c", hog], tmp_path, 60, workspace=tmp_path, label="memory hog"))
    assert "survived" not in result.output
    assert result.exit_reason in (sb.EXIT_OOM, sb.EXIT_MEMORY), (result.code, result.output[-500:], plan.mechanisms)
    assert "memory" in sb.exit_text(result.exit_reason, plan) and "96 MB" in result.note()

    spin = "while True:\n    pass"
    plan = limited_plan(sb.ResourceLimits(cpu_s=1, memory_mb=0, open_files=0, processes=0), tmp_path)
    started = time.monotonic()
    result = asyncio.run(sb.run_sandboxed(plan, [PYTHON, "-c", spin], tmp_path, 60, workspace=tmp_path, label="spin"))
    assert result.exit_reason == sb.EXIT_CPU and time.monotonic() - started < 30, (result.code, result.output)
    assert "CPU time limit" in result.note()
    # Every run is logged with profile, network, limits and exit reason
    entries = [json.loads(line) for line in (tmp_path / "logs" / sb.RUN_LOG_NAME).read_text().splitlines()]
    assert [e["exit_reason"] for e in entries[-2:]] == [entries[-2]["exit_reason"], sb.EXIT_CPU]
    assert entries[-1]["network"] == "off" and entries[-1]["limits"]["cpu_s"] == 1


def test_systemd_scope_argv_caps_memory_without_swap(monkeypatch):
    """The cgroup limit's command, checked without running it (the real kill is opt-in: CARLEGID_REAL_OOM_TEST=1)."""
    monkeypatch.setitem(sb._probe_cache, "systemd", True)
    wrapper, mechanisms = sb.limits_prefix(sb.ResourceLimits(cpu_s=0, memory_mb=96, open_files=0, processes=8), "unit-x")
    if not sys.platform.startswith("linux"):
        pytest.skip("cgroup limits are Linux only")
    assert wrapper[:4] == ["systemd-run", "--user", "--scope", "--quiet"] and "--unit=unit-x" in wrapper
    assert "MemoryMax=96M" in wrapper and "MemorySwapMax=0" in wrapper and "TasksMax=8" in wrapper
    assert "systemd-scope" in mechanisms and wrapper[-1] == "--"
