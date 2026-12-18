"""
Settings of the evaluation lab (LAB-1, engine/agents/lab/, docs/LAB.md): the `lab:` section, the unattended idle
runs. Nothing here reaches an ordinary turn.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class LabSettings:
    # idle_runs: the conquered cases run unattended while the computer is idle (scripts/eval/lab_idle.py). OFF by
    # default and kept off until the owner confirms it: while false nothing starts, ever
    idle_runs: bool = False
    # idle_window: the night window ("HH:MM-HH:MM", past midnight allowed) an idle run may start in
    idle_window: str = "01:00-06:00"
    # idle_max_minutes: the most minutes of idle runs in one night (stopped at once past it)
    idle_max_minutes: float = 60
    # idle_max_load_per_cpu: the machine counts as idle below this load average per CPU
    idle_max_load_per_cpu: float = 0.5
