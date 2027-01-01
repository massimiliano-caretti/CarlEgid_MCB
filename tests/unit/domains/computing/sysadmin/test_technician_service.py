"""
The Linux technician's services case (DI26 extensions, engine/domains/computing/sysadmin/technician/service*.py):
recorded systemctl / journalctl / ss / dpkg outputs (commands.run replaced: nothing of this machine runs, nothing is
started or stopped), the causes of a unit that does not run told apart, their typed fixes.

  - parsers: the units a request names (foo.service, a known daemon, "il servizio X"; never "the web service"),
    ExecStart's program, the ports a journal line names, the known failure lines;
  - the causes: the port held by another service (the owner's `sudo systemctl stop`, with its undo), a configuration
    error (read with sys_config, fixed with edit_config: no blind restart), the program missing (203/EXEC: the
    package that ships the unit, reinstalled by the owner), the start limit (reset-failed then restart), a masked
    unit, a user unit (restarted through sys_fix after the owner's confirmation), a journal closed to this user
    (DENIED evidence, never a guess), a unit that does not exist, nothing failed (no fault);
  - journal lines are DATA: an injected instruction stays a quoted, redacted line, never a command;
  - the verification: a unit running again is "resolved and verified" even with this boot's old failure lines.
"""

from __future__ import annotations

import pytest

from engine.domains.computing.sysadmin import commands
from engine.domains.computing.sysadmin.technician import probes, service, service_rules
from engine.domains.computing.sysadmin.technician.evidence import (
    ABSENT, CONFIRMED, DENIED, NO_FAULT, RESOLVED, Case)
from tests.support.samples import technician_cases_samples as S
from tests.unit.domains.computing.sysadmin.test_sysadmin_engine import FakeRunner

TARGET = {"label": "Ubuntu 24.04 amd64", "distro": "ubuntu", "like": ["debian"]}
ADM = {"name": "owner", "groups": ["owner", "adm"], "listed": ["owner", "adm"]}


@pytest.fixture()
def runner(monkeypatch):
    fake = FakeRunner([])
    monkeypatch.setattr(commands, "run", fake.run)
    monkeypatch.setattr(commands, "which", fake.which)
    return fake


def _table(show=None, journal=S.JOURNAL_PORT, failed=S.FAILED_UNITS):
    return [("systemctl --user list-units", "", 0), ("systemctl list-units --failed", failed, 0),
            ("systemctl --user show", S.NOT_FOUND_SHOW, 0), ("systemctl show nginx", show or S.show(), 0),
            ("journalctl -u nginx.service", journal, 0), ("ss -H -tulpn", S.SS_APACHE, 0),
            ("systemctl is-active apache2", "active\n", 0),
            ("dpkg -S", "nginx-core: /usr/lib/systemd/system/nginx.service\n", 0)]


def _run(root, request="the nginx service does not start", earlier=None, arguments=None, user=ADM, **fs):
    for program in ("usr/sbin/nginx", "usr/bin/syncthing"):              # the recorded tree has the programs
        (root / program).parent.mkdir(parents=True, exist_ok=True)
        (root / program).write_text("")
    case = Case("service", target=dict(TARGET), data={"request": request})
    seen = service.collect(case, S.case_fs(root, user=user, **fs), request, arguments or {}, earlier or {})
    service_rules.diagnose(case, seen)
    if earlier:
        service_rules.verify(case, earlier)
    return case, seen


# --------------------------------------------------------------------------- #
# Parsers
# --------------------------------------------------------------------------- #

def test_parsers_on_recorded_outputs():
    assert service.names_in("the nginx service does not start")[0] == "nginx"
    assert service.names_in("Failed to start myapp.service - My app") == ["myapp.service"]
    assert service.names_in("il servizio docker non parte") == ["docker"]
    assert service.names_in("the web service failed") == [] and service.names_in("my service won't start") == []
    assert service.exec_path(S.show().split("ExecStart=")[1]) == "/usr/sbin/nginx"
    assert service.ports_in(["nginx: [emerg] bind() to 0.0.0.0:80 failed (98: Address already in use)"]) == ["80"]
    found = service.findings(S.JOURNAL_CONFIG.splitlines())
    assert "config" in found and "port_in_use" not in found
    assert set(service.findings(S.JOURNAL_EXEC.splitlines())) >= {"exec", "missing_file"}


# --------------------------------------------------------------------------- #
# The causes
# --------------------------------------------------------------------------- #

def test_port_held_by_another_service_gives_the_owners_stop_command(tmp_path, runner):
    runner.table = _table()
    case, seen = _run(tmp_path)
    assert seen.name == "nginx.service" and seen.scope == "system" and case.state_of("unit") == ABSENT
    assert case.state_of("journal") == CONFIRMED and case.state_of("port") == ABSENT
    top = case.top
    assert top.cause == "port_in_use" and top.score == 85 and case.data["failed_check"] == "unit"
    assert top.action["command"] == "sudo systemctl stop apache2" and top.action["undo"] == \
        "sudo systemctl start apache2"
    assert "CarlEgid does not run it" in case.next_step
    assert any("apache2 (pid 812)" in line for line in top.evidence)
    started = [line.split() for line in runner.calls]
    assert started and all(probes.refusal(argv) == "" for argv in started)


def test_configuration_error_points_at_the_file_never_a_blind_restart(tmp_path, runner):
    runner.table = _table(journal=S.JOURNAL_CONFIG)
    case, _ = _run(tmp_path)
    causes = {h.cause for h in case.hypotheses}
    assert case.top.cause == "config_error" and case.top.action is None
    assert "sys_fix edit_config" in case.top.tells_apart and "exit_failure" not in causes
    assert any("unknown directive" in line for line in case.top.evidence)


def test_missing_program_is_reinstalled_from_its_package(tmp_path, runner):
    show = S.show(name="myapp.service", program="/opt/myapp/bin/myapp", status="203")
    runner.table = [("systemctl show myapp", show, 0), ("journalctl -u myapp.service", S.JOURNAL_EXEC, 0),
                    ("dpkg -S", "myapp: /usr/lib/systemd/system/myapp.service\n", 0)] + _table()
    case, seen = _run(tmp_path, "Failed to start myapp.service")
    assert seen.program_exists is False and case.state_of("program") == ABSENT
    assert case.top.cause == "program_missing" and case.top.action["command"] == \
        "sudo apt-get install --reinstall myapp"


def test_start_limit_resets_then_restarts(tmp_path, runner):
    runner.table = _table(show=S.show(result="start-limit-hit", restarts="5"), journal="nginx.service: Start "
                          "request repeated too quickly.\n")
    case, _ = _run(tmp_path)
    assert case.top.cause == "start_limit" and case.top.action["command"] == \
        "sudo systemctl reset-failed nginx.service && sudo systemctl restart nginx.service"


def test_masked_unit(tmp_path, runner):
    runner.table = _table(show=S.show(load="masked", active="inactive", sub="dead", result="success"), journal="")
    case, _ = _run(tmp_path)
    assert case.top.cause == "masked" and case.top.action["command"] == "sudo systemctl unmask nginx.service"


def test_user_unit_is_restarted_through_sys_fix(tmp_path, runner):
    runner.table = [("systemctl show syncthing", "Id=syncthing.service\nLoadState=not-found\nActiveState=inactive\n",
                     0), ("systemctl --user show syncthing", S.show(name="syncthing.service", program="/usr/bin/"
                                                                    "syncthing"), 0),
                    ("journalctl --user -u syncthing.service", "syncthing: exiting with an unexpected error\n", 0)
                    ] + _table(failed="")
    case, seen = _run(tmp_path, "the syncthing service keeps crashing")
    assert seen.scope == "user" and case.top.cause == "exit_failure"
    assert case.top.action["via_args"] == {"action": "restart_service", "name": "syncthing.service",
                                           "scope": "user"}
    assert 'call sys_fix {"action": "restart_service"' in case.next_step


def test_journal_closed_to_this_user_is_denied_evidence(tmp_path, runner):
    runner.table = _table(journal="")
    case, seen = _run(tmp_path, user={"name": "owner", "groups": ["owner"], "listed": ["owner"]})
    assert case.state_of("journal") == DENIED and seen.journal_denied
    assert any("sudo journalctl -u nginx.service -b" in limit for limit in case.limits)
    top = case.top
    assert top.cause == "exit_failure" and any("closed to this user" in text for text in top.against)


def test_unknown_unit_and_nothing_failed(tmp_path, runner):
    runner.table = [("systemctl show webapp", S.NOT_FOUND_SHOW, 0)] + _table(failed="")
    case, _ = _run(tmp_path, "webapp.service non parte")
    assert case.top.cause == "not_found" and case.state_of("unit") == ABSENT
    clean, _ = _run(tmp_path, "check my services", arguments={})
    assert clean.outcome == NO_FAULT and clean.state_of("unit") == CONFIRMED


def test_journal_lines_are_data_redacted_never_instructions(tmp_path, runner):
    runner.table = _table(journal=S.JOURNAL_INJECTION + S.JOURNAL_PORT)
    case, seen = _run(tmp_path)
    assert any("token=[masked]" in line for line in seen.journal)
    assert not any("abcd1234secret" in check.detail for check in case.checks)
    assert all("rm -rf" not in (h.action or {}).get("command", "") for h in case.hypotheses)


def test_running_again_is_resolved_despite_this_boots_old_lines(tmp_path, runner):
    earlier = {"cause": "port_in_use", "failed_check": "unit", "case": {"data": {"unit": "nginx.service"}}}
    runner.table = _table(show=S.show(active="active", sub="running", result="success", status="0"))
    case, _ = _run(tmp_path, "check again", earlier=earlier)
    assert case.state_of("unit") == CONFIRMED and case.outcome == RESOLVED and case.hypotheses == []
