"""
bubblewrap refused by AppArmor's restriction on unprivileged user namespaces (Ubuntu 23.10+, an engine started
unconfined by the desktop autostart): the detection names the cause, `carlegid doctor` gives the one-time AppArmor
profile fix (and keeps podman as the alternative), and the engine start-up logs the reason once.
The sysctl reader and the probes are replaced: nothing on this computer is read or run.
"""

from __future__ import annotations

import io
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.sandbox.core import detection

PROJECT_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT_ROOT / "integrations" / "cli"))

from carlegid_cli import doctor as cli_doctor  # noqa: E402


def agent(**overrides):
    values = {"sandbox": "task", "sandbox_container": "auto", "sandbox_container_image": "docker.io/library/python:3.12-slim"}
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.fixture()
def machine(monkeypatch):
    """bwrap installed but refused; the sysctl value and the container runtime are set by each test."""
    state = {"sysctl": "1", "runtime": None}
    monkeypatch.setattr(detection, "_warned", set())
    monkeypatch.setattr(detection, "_probe_cache", {})
    monkeypatch.setattr(detection.sys, "platform", "linux")
    monkeypatch.setattr(detection, "bwrap_path", lambda: "/usr/bin/bwrap")
    monkeypatch.setattr(detection, "bwrap_works", lambda: False)
    monkeypatch.setattr(detection, "container_ready", lambda agent=None: False)
    monkeypatch.setattr(detection, "container_runtime", lambda: state["runtime"])
    from engine.sandbox.core import container
    monkeypatch.setattr(container, "image_present", lambda engine, image: False)   # whatever this computer holds
    monkeypatch.setattr(detection, "systemd_scope_works", lambda: True)
    monkeypatch.setattr(detection, "read_sysctl", lambda path: state["sysctl"] if path == detection.USERNS_SYSCTL else None)
    return state


def test_restriction_on_names_apparmor(machine):
    assert detection.apparmor_restricts_userns()
    assert detection.bwrap_failure() == "apparmor"
    status = detection.sandbox_status(agent())
    assert status["warning_code"] == "apparmor"
    assert "AppArmor" in status["warning"] and "apparmor_restrict_unprivileged_userns = 1" in status["warning"]
    assert status["install_hint"] == ""                      # bwrap is installed: nothing to install
    fix = status["fix_hint"]
    assert "abi <abi/4.0>," in fix and "include <tunables/global>" in fix
    assert "profile bwrap /usr/bin/bwrap flags=(unconfined) {" in fix
    assert "userns," in fix and "include if exists <local/bwrap>" in fix
    assert "sudo tee /etc/apparmor.d/bwrap" in fix and fix.rstrip().endswith("sudo apparmor_parser -r /etc/apparmor.d/bwrap")


@pytest.mark.parametrize("value", ["0", None])
def test_restriction_off_or_absent_keeps_the_generic_case(machine, value):
    machine["sysctl"] = value
    assert not detection.apparmor_restricts_userns()
    status = detection.sandbox_status(agent())
    assert status["warning_code"] == "namespaces"
    assert "fix_hint" not in status and "AppArmor" not in status["warning"]


def test_missing_bwrap_is_not_blamed_on_apparmor(machine, monkeypatch):
    monkeypatch.setattr(detection, "bwrap_path", lambda: None)
    assert detection.bwrap_failure() == "missing"
    assert detection.sandbox_status(agent())["warning_code"] == "missing"


def test_working_bwrap_has_no_failure(machine, monkeypatch):
    monkeypatch.setattr(detection, "bwrap_works", lambda: True)
    assert detection.bwrap_failure() == ""
    assert detection.log_degraded_isolation(agent()) == ""


def _doctor_row(state):
    from engine.maintenance import doctor
    return doctor.sandbox_check(SimpleNamespace(settings=SimpleNamespace(agent=agent())))


def test_doctor_gives_the_apparmor_fix_and_the_podman_alternative(machine):
    machine["runtime"] = "/usr/bin/podman"
    row = _doctor_row(machine)
    assert row["status"] == "warn"
    assert "AppArmor" in row["detail"] and "restart the engine" in row["detail"]
    assert "podman pull docker.io/library/python:3.12-slim" in row["detail"]
    assert row["detail_params"] == {"command": "podman pull docker.io/library/python:3.12-slim"}
    assert "profile bwrap /usr/bin/bwrap flags=(unconfined)" in row["hint"]
    assert "apparmor_parser -r /etc/apparmor.d/bwrap" in row["hint"]


def test_doctor_without_podman_still_names_the_alternative(machine):
    row = _doctor_row(machine)
    assert "install podman" in row["detail"] and "apparmor_parser" in row["hint"]


def test_doctor_generic_namespaces_case_unchanged(machine):
    machine["sysctl"] = "0"
    machine["runtime"] = "/usr/bin/podman"
    row = _doctor_row(machine)
    assert row["detail"].startswith("bubblewrap cannot create namespaces on this system")
    assert row["hint"] == "podman pull docker.io/library/python:3.12-slim"


def test_cli_prints_the_multi_line_fix_under_its_arrow(machine):
    row = _doctor_row(machine)
    out = io.StringIO()
    cli_doctor.print_report({"checks": [row]}, out, color=False)
    lines = out.getvalue().splitlines()
    arrow = next(index for index, line in enumerate(lines) if "→" in line)
    assert "sudo tee /etc/apparmor.d/bwrap" in lines[arrow]
    assert all(line.startswith("        ") for line in lines[arrow + 1:arrow + 9])


def test_start_up_logs_the_reason_once(machine, caplog):
    caplog.set_level(logging.WARNING, logger=detection.logger.name)
    assert detection.log_degraded_isolation(agent()) == "apparmor"
    assert detection.log_degraded_isolation(agent()) == "apparmor"
    warnings = [record.getMessage() for record in caplog.records if "AppArmor" in record.getMessage()]
    assert len(warnings) == 1
    assert "apparmor_parser -r /etc/apparmor.d/bwrap" in warnings[0] and "restart the engine" in warnings[0]
    assert "podman" in warnings[0]
    # the first sandboxed run uses the same key: it does not repeat the warning
    assert "bwrap-broken" in detection._warned


def test_start_up_silent_when_the_sandbox_is_off(machine, caplog):
    caplog.set_level(logging.WARNING, logger=detection.logger.name)
    assert detection.log_degraded_isolation(agent(sandbox="off")) == ""
    assert not caplog.records
