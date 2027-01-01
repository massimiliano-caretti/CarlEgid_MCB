"""
The services case, part 2: the rules. From the observations (service.py) to the likely causes of a unit that does
not run, each with its evidence (the unit's state, its exit status, its journal lines as DATA), the check that tells
it apart and, when there is one, the typed fix.

  not_found          no unit of that name (system or user): the units with a similar name are the owner's check
  masked             the unit is masked: it can never start (sys_fix unmask_service)
  unit_file_error    systemd refused the unit file (bad-setting / error): read it (sys_config), edit_config
  needs_reload       the unit file changed on disk and systemd has not re-read it (sys_fix daemon_reload)
  program_missing    the program ExecStart names is not there (203/EXEC): the package that ships it, reinstalled
  port_in_use        the journal says the address is in use, and who listens on that port
  config_error       the journal names a configuration error: the file, read with sys_config, fixed with edit_config
  permission         the journal says permission denied (a file or a port below 1024 for a user service)
  bad_user           the User= of the unit does not exist (217/USER)
  dependency         a unit it needs failed first: that unit is the one to look at
  start_limit        it failed too often in a row and systemd stopped trying (sys_fix reset_service)
  oom                the kernel killed it for memory
  crashed            it ended on a signal or dumped core
  exit_failure       it exited with an error and nothing more specific is known: a restart, then its journal

Restart, reset-failed, unmask and daemon-reload run through sys_fix after the owner's confirmation; for a system unit
they need administrator rights, which come only from the system's own dialog (else the owner's command). Stopping a
system service that holds a port and reinstalling a package stay the owner's commands.
"""

from __future__ import annotations

from engine.domains.computing.sysadmin.technician import actions, common
from engine.domains.computing.sysadmin.technician.evidence import ABSENT, CONFIRMED, DENIED, Case, Hypothesis
from engine.domains.computing.sysadmin.technician.service import Observations

FAILED_CHECK = {cause: "unit" for cause in ("masked", "unit_file_error", "needs_reload", "program_missing",
                                            "port_in_use", "config_error", "permission", "bad_user", "dependency",
                                            "start_limit", "oom", "crashed", "exit_failure", "not_found")}
NO_FAULT = "the service runs (or no service failed): if an app still fails, name it and what it says"
UNDECIDED = ("the service does not run but its state and journal name no specific cause: the last journal lines "
             "are above; ask for the check again after a restart")


def diagnose(case: Case, seen: Observations) -> None:
    # a unit that runs now: its journal's failures of this boot are history (only a pending reload still matters)
    rules = (_needs_reload,) if seen.found and seen.running else RULES
    case.hypotheses = [item for item in (rule(case, seen) for rule in rules) if item is not None]
    common.finish(case, FAILED_CHECK, NO_FAULT, UNDECIDED)
    if case.top is None and case.state_of("unit") == ABSENT:
        from engine.domains.computing.sysadmin.technician.evidence import DIAGNOSED

        case.outcome, case.next_step = DIAGNOSED, UNDECIDED


def verify(case: Case, earlier: dict) -> None:
    common.verify(case, earlier)


def _lines(seen: Observations, kind: str, count: int = 2) -> list[str]:
    return [f"journal: {line}" for line in seen.findings.get(kind, [])[:count]]


def _label(seen: Observations) -> str:
    return f"{seen.name} [{seen.scope}]"


def _restart(seen: Observations) -> dict | None:
    try:
        return actions.build("restart_service", name=seen.name, scope=seen.scope or "system").to_dict()
    except actions.ActionError:
        return None


# --------------------------------------------------------------------------- #
# The rules (each returns a Hypothesis or None)
# --------------------------------------------------------------------------- #

def _not_found(case: Case, seen: Observations) -> Hypothesis | None:
    if seen.show or not seen.named:
        return None
    return Hypothesis("not_found", f"there is no service called {seen.name} on this computer", 70,
                      [f"systemctl show {seen.name}: not found (system and user)"]
                      + ([f"failed units: {', '.join(u for u, _ in seen.failed[:5])}"] if seen.failed else []),
                      tells_apart="sys_services with the exact name (its similar names); the package that provides "
                      "it may not be installed (sys_packages)")


def _masked(case: Case, seen: Observations) -> Hypothesis | None:
    if not seen.show or "masked" not in (seen.show.get("LoadState", ""), seen.show.get("UnitFileState", "")):
        return None
    return Hypothesis("masked", f"{_label(seen)} is masked: it can never start", 85,
                      [f"LoadState {seen.show.get('LoadState')}, UnitFileState {seen.show.get('UnitFileState')}"],
                      tells_apart="someone masked it on purpose: ask the owner before unmasking",
                      action=actions.build("unmask_service", name=seen.name, scope=seen.scope).to_dict())


def _unit_file_error(case: Case, seen: Observations) -> Hypothesis | None:
    if seen.show.get("LoadState") not in ("bad-setting", "error"):
        return None
    return Hypothesis("unit_file_error", f"systemd refused {_label(seen)}'s unit file", 85,
                      [f"LoadState {seen.show.get('LoadState')}: {seen.show.get('LoadError', '')[:200]}",
                       f"unit file: {seen.show.get('FragmentPath') or '?'}"],
                      tells_apart=f"read it with sys_config {seen.show.get('FragmentPath') or ''}; the exact fix goes "
                      "through sys_fix edit_config (a diff the owner confirms, a backup kept), then daemon-reload")


def _needs_reload(case: Case, seen: Observations) -> Hypothesis | None:
    if seen.show.get("NeedDaemonReload") != "yes":
        return None
    return Hypothesis("needs_reload", f"{_label(seen)}'s unit file changed and systemd has not re-read it", 60,
                      ["NeedDaemonReload=yes"], tells_apart="after daemon-reload the warning is gone",
                      action=actions.build("daemon_reload", scope=seen.scope or "system",
                                           name=seen.name).to_dict())


def _program_missing(case: Case, seen: Observations) -> Hypothesis | None:
    status = seen.show.get("ExecMainStatus")
    if seen.program_exists is not False and status != "203" and "exec" not in seen.findings:
        return None
    evidence = [f"ExecStart: {seen.program or '?'} " + ("is NOT there" if seen.program_exists is False else "")]
    if status == "203":
        evidence.append("exit status 203/EXEC: the program could not be started")
    evidence += _lines(seen, "exec")
    action = None
    if seen.package and case.target.get("distro") in ("ubuntu", "debian"):
        action = actions.build("reinstall_package", package=seen.package).to_dict()
    return Hypothesis("program_missing", f"the program {_label(seen)} starts is missing or cannot run", 85,
                      evidence, tells_apart=f"`ls -l {seen.program}`; `dpkg -S` names the package that ships it",
                      action=action)


def _port_in_use(case: Case, seen: Observations) -> Hypothesis | None:
    if "port_in_use" not in seen.findings:
        return None
    evidence = _lines(seen, "port_in_use")
    action = None
    if seen.listeners:
        evidence.append(f"port {seen.port}: " + "; ".join(row["process"] for row in seen.listeners))
        holder = next((row for row in seen.listeners if row.get("pid")), None)
        if holder is not None and holder.get("unit"):
            action = actions.build("stop_service", name=holder["unit"], scope="system",
                                   why=f"it holds port {seen.port}, which {seen.name} needs").to_dict()
            evidence.append(f"{holder['unit']} is a running service: stopping it (or moving one of the two to "
                            "another port) is the owner's choice")
        elif holder is not None and holder["name"] != seen.name.split(".")[0]:
            action = actions.build("end_process", pid=holder["pid"], name=holder["name"], own=holder["own"],
                                   frees=f"port {seen.port}").to_dict()
    elif seen.port:
        evidence.append(f"port {seen.port}: its owner is not visible (another user's process: the owner can run "
                        f"`sudo ss -tulpn` to see it)" if case.state_of("port") == ABSENT else
                        f"nobody listens on port {seen.port} now (the conflict may be gone: a restart may work)")
    return Hypothesis("port_in_use", f"{_label(seen)} cannot open its port: another program holds it", 85
                      if seen.listeners else 70, evidence, tells_apart="the program that holds the port is stopped "
                      "(or this service moved to another port), then the service starts", action=action
                      or (_restart(seen) if case.state_of("port") == CONFIRMED else None))


def _config_error(case: Case, seen: Observations) -> Hypothesis | None:
    if "config" not in seen.findings:
        return None
    return Hypothesis("config_error", f"{_label(seen)}'s configuration has an error", 80, _lines(seen, "config", 3),
                      tells_apart="the line the journal names: read the file with sys_config, fix the exact text with "
                      "sys_fix edit_config; the program's own test (nginx -t, apachectl configtest, sshd -t) passes")


def _permission(case: Case, seen: Observations) -> Hypothesis | None:
    if "permission" not in seen.findings:
        return None
    return Hypothesis("permission", f"{_label(seen)} is refused access to a file or port", 65,
                      _lines(seen, "permission", 3),
                      tells_apart="the path in the line above, its owner and mode (`ls -l`); the unit's User= "
                      f"({seen.show.get('User') or 'root'}) must be able to open it; ports below 1024 need root")


def _bad_user(case: Case, seen: Observations) -> Hypothesis | None:
    if seen.show.get("ExecMainStatus") != "217" and "user" not in seen.findings:
        return None
    return Hypothesis("bad_user", f"the user {_label(seen)} runs as does not exist", 80,
                      [f"User={seen.show.get('User') or '?'}", "exit status 217/USER"] + _lines(seen, "user"),
                      tells_apart=f"`id {seen.show.get('User') or '<user>'}`: the package's install creates it "
                      "(reinstall), or the unit file names a wrong user")


def _dependency(case: Case, seen: Observations) -> Hypothesis | None:
    if "dependency" not in seen.findings and seen.show.get("Result") != "dependency":
        return None
    others = [unit for unit, _ in seen.failed if unit != seen.name]
    return Hypothesis("dependency", f"a unit {_label(seen)} needs failed first", 75,
                      _lines(seen, "dependency") + ([f"other failed units: {', '.join(others[:5])}"] if others else []),
                      tells_apart=f"the failed unit it depends on ({others[0] if others else 'see the journal'}): "
                      "ask the check for that one")


def _start_limit(case: Case, seen: Observations) -> Hypothesis | None:
    if seen.show.get("Result") != "start-limit-hit" and "start_limit" not in seen.findings:
        return None
    other = any(kind in seen.findings for kind in ("port_in_use", "config", "permission", "exec"))
    return Hypothesis("start_limit", f"{_label(seen)} failed too often in a row and systemd stopped trying",
                      45 if other else 65, [f"Result {seen.show.get('Result')}, restarts "
                                            f"{seen.show.get('NRestarts', '0')}"] + _lines(seen, "start_limit", 1),
                      ["the reason it failed each time comes first (the other causes listed)"] if other else [],
                      tells_apart="after reset-failed the next start shows the real error, if any",
                      action=actions.build("reset_and_restart", name=seen.name, scope=seen.scope).to_dict())


def _oom(case: Case, seen: Observations) -> Hypothesis | None:
    if seen.show.get("Result") != "oom-kill" and "oom" not in seen.findings:
        return None
    return Hypothesis("oom", f"{_label(seen)} was killed for lack of memory", 75,
                      [f"Result {seen.show.get('Result')}"] + _lines(seen, "oom"),
                      tells_apart="sys_overview: the memory and the processes using it; a MemoryMax= of the unit")


def _crashed(case: Case, seen: Observations) -> Hypothesis | None:
    if seen.show.get("Result") not in ("signal", "core-dump"):
        return None
    return Hypothesis("crashed", f"{_label(seen)} crashed ({seen.show.get('Result')}, "
                      f"{seen.show.get('ExecMainStatus') or '?'})", 60, [f"Result {seen.show.get('Result')}"]
                      + [f"journal: {line}" for line in seen.journal[-2:]],
                      tells_apart="`coredumpctl info` (the owner) shows where it crashed; an update of its package "
                      "(sys_packages) may fix it", action=_restart(seen))


def _exit_failure(case: Case, seen: Observations) -> Hypothesis | None:
    if not seen.found or seen.running or seen.show.get("Result") in ("start-limit-hit", "oom-kill", "signal",
                                                                         "core-dump", "dependency"):
        return None
    if any(kind in seen.findings for kind in ("port_in_use", "config", "permission", "exec", "user")):
        return None
    evidence = [f"{seen.show.get('ActiveState')} ({seen.show.get('SubState')}), result {seen.show.get('Result')}, "
                f"exit status {seen.show.get('ExecMainStatus')}"]
    evidence += [f"journal: {line}" for line in seen.journal[-3:]]
    against = ["its journal is closed to this user: the error line was not read"] \
        if case.state_of("journal") == DENIED else []
    return Hypothesis("exit_failure", f"{_label(seen)} exited with an error", 45, evidence, against,
                      tells_apart="restart it once: if it fails again, its last journal lines name the error",
                      action=_restart(seen))


RULES = (_not_found, _masked, _unit_file_error, _needs_reload, _program_missing, _port_in_use, _config_error,
         _permission, _bad_user, _dependency, _start_limit, _oom, _crashed, _exit_failure)
