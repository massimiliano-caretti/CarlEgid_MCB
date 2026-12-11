"""
The live checks of the CPU lane's trials (scripts/trials/standins.py, plan_cpu_extra.py): run by a trial against a real
local service (a Podman stand-in on 127.0.0.1:8790-8796) or a real loopback server, never by the plain suite. The
trial passes where the service listens in CARLEGID_TRIAL_STANDIN (JSON); without it every test here is skipped.

The suite's network guard stays on: only the stand-in's own loopback port is allowed (allow_port), so a check that
reached anything else would still fail.
"""

from __future__ import annotations

import json
import os

import pytest

from tests.support import network_guard

ENV_VAR = "CARLEGID_TRIAL_STANDIN"


@pytest.fixture()
def standin() -> dict:
    """The stand-in's details from the trial ({"port": ..., ...}); skipped when no trial runs this module."""
    raw = os.environ.get(ENV_VAR, "")
    if not raw:
        pytest.skip(f"a live check of scripts/trials: run by its trial ({ENV_VAR} not set)")
    found = json.loads(raw)
    for port in [found.get("port"), *(found.get("ports") or [])]:
        if port:
            network_guard.allow_port(int(port))
    return found
