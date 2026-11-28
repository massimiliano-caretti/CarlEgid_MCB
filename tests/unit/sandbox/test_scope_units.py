"""Transient systemd scopes of the sandbox: unique names, stopped after each run (engine/sandbox/core/limits.py, exits.py)."""

import os

from engine.sandbox import core as sb


def test_scope_unit_names_are_unique_and_released():
    """Time-derived scope names repeated within minutes ("Unit ... already exists"); a run's scope is stopped after it."""
    names = {sb.new_unit_name() for _ in range(2000)}
    assert len(names) == 2000 and all(name.startswith(f"carlegid-{os.getpid()}-") for name in names)
    limits = sb.ResourceLimits(cpu_s=10, memory_mb=512, open_files=64, processes=64, file_size_mb=10)
    if sb.systemd_scope_works():
        import subprocess
        unit = sb.new_unit_name()
        wrapper, _ = sb.limits_prefix(limits, unit)
        for _ in range(2):                                       # the same plan twice, like two LaTeX passes
            assert subprocess.run([*wrapper, "true"], capture_output=True).returncode == 0
            from engine.sandbox.core.exits import release_unit
            release_unit(unit)
        shown = subprocess.run(["systemctl", "--user", "show", f"{unit}.scope", "-p", "LoadState", "--value"],
                               capture_output=True, text=True).stdout.strip()
        assert shown in ("not-found", "")
