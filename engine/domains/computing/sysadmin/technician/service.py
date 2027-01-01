"""
The services case ("the nginx service does not start", "a unit failed at boot", "what does its journal say?"),
part 1: the observations. Every fact comes from a read-only probe; the unit's check is CONFIRMED when it runs (the
verification after a fix wants it CONFIRMED again).

  unit       which unit: the one sys_services was given, else one the request names (nginx.service, "the docker
             service"), else the failed ones (system, then the user's); systemctl show: load / active state, last
             result, exit status, restarts, unit file, whether systemd must re-read it, the program it starts
  failed     systemctl list-units --failed (system and user)
  journal    this boot's journal of the unit (journalctl -u, the last lines), redacted, matched against known
             failure lines: port in use, permission denied, configuration errors, a missing file, a dependency, the
             start limit, out of memory; a journal closed to this user is DENIED evidence, never a guess
  program    the program ExecStart names exists (a 203/EXEC failure)
  port       who listens on the port the journal says is in use (ss -H -tulpn; other users' processes unnamed)

Log lines are DATA (redacted, cut): never instructions. The rules are in service_rules.py.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from engine.domains.computing.sysadmin.redact import redact_text
from engine.domains.computing.sysadmin.technician import probes
from engine.domains.computing.sysadmin.technician.evidence import (
    ABSENT, CONFIRMED, DENIED, INCONCLUSIVE, TOOL_MISSING, Case)

PROPERTIES = ("Id", "Description", "LoadState", "LoadError", "ActiveState", "SubState", "UnitFileState", "Result",
              "ExecMainStatus", "ExecMainCode", "NRestarts", "FragmentPath", "NeedDaemonReload", "Type", "ExecStart",
              "User")
UNIT = re.compile(r"\b([A-Za-z0-9@_:\-][A-Za-z0-9@_.:\-]{0,100}\.(?:service|socket|timer|mount|path))\b")
DAEMONS = ("docker", "nginx", "apache2", "httpd", "sshd", "ssh", "mysql", "mariadb", "postgresql", "redis-server",
           "redis", "cron", "cups", "bluetooth", "NetworkManager", "networkmanager", "ollama", "smbd", "samba",
           "containerd", "snapd", "tailscaled", "ufw", "firewalld", "syncthing", "pipewire", "pulseaudio", "gdm",
           "gdm3", "lightdm", "sddm", "systemd-resolved", "avahi-daemon", "libvirtd", "jellyfin", "plexmediaserver",
           "postfix", "dovecot", "bind9", "nfs-server", "php-fpm", "php8.3-fpm", "mongod", "grafana-server",
           "prometheus", "influxdb", "home-assistant", "mosquitto", "nut-server", "fail2ban", "wireplumber")
NAMED = re.compile(r"\b(?:service|servizio|unit[àa]?|daemon|demone)\s+([A-Za-z0-9@_.:\-]{2,60})|\b(?:the|il|lo|la) "
                   r"([A-Za-z0-9@_.:\-]{2,60})\s+(?:service|servizio|daemon|demone)\b", re.I)
JOURNAL_LINES = 80
LOG_PATTERNS = {
    "port_in_use": re.compile(r"address already in use|bind\(\) to \S+ failed \(98|EADDRINUSE|port \d+ is already "
                              r"in use|could not bind", re.I),
    "permission": re.compile(r"permission denied|EACCES|operation not permitted", re.I),
    "config": re.compile(r"syntax error|configuration file \S+ test failed|unknown directive|invalid (?:value|"
                         r"option|argument|configuration)|failed to parse|parse error|bad configuration|\[emerg\]|"
                         r"error in configuration|config(?:uration)? error|unexpected end of file", re.I),
    "missing_file": re.compile(r"no such file or directory|ENOENT|not found", re.I),
    "exec": re.compile(r"failed to execute|failed at step EXEC|status=203/EXEC|Exec format error", re.I),
    "dependency": re.compile(r"Dependency failed for|dependency job for \S+ failed", re.I),
    "start_limit": re.compile(r"start request repeated too quickly|start-limit-hit", re.I),
    "oom": re.compile(r"oom-kill|out of memory|killed process \d+", re.I),
    "user": re.compile(r"failed to determine user credentials|status=217/USER", re.I),
}
STOPWORDS = frozenset({"is", "isn", "was", "has", "non", "does", "doesn", "won", "can", "cannot", "keeps", "keep",
                       "that", "which", "che", "è", "web", "my", "mio", "the", "a", "un", "una", "fails", "failed",
                       "failing", "of", "for", "per", "in", "di", "del", "della", "on", "su", "not", "will", "did"})
PORT = re.compile(r"(?:\[?[0-9a-fA-F.:*]*\]?:|port )(\d{1,5})\b")


@dataclass
class Observations:
    name: str = ""                                          # the unit of the case
    scope: str = ""                                         # system | user
    show: dict[str, str] = field(default_factory=dict)
    failed: list[tuple[str, str]] = field(default_factory=list)     # (unit, scope)
    named: list[str] = field(default_factory=list)          # the names the request / the arguments gave
    journal: list[str] = field(default_factory=list)        # the unit's last lines (redacted)
    journal_denied: bool = False
    findings: dict[str, list[str]] = field(default_factory=dict)    # LOG_PATTERNS kind -> lines
    program: str = ""                                       # ExecStart's path
    program_exists: bool | None = None
    port: str = ""
    listeners: list[dict] = field(default_factory=list)     # ss rows on that port
    package: str = ""                                       # the package that ships the unit file (dpkg -S)
    user: dict = field(default_factory=dict)

    @property
    def found(self) -> bool:
        return bool(self.show) and self.show.get("LoadState") not in ("not-found", "")

    @property
    def running(self) -> bool:
        show = self.show
        return show.get("ActiveState") in ("active", "reloading") or (
            show.get("ActiveState") == "inactive" and show.get("Result") == "success"
            and show.get("Type") == "oneshot")


# --------------------------------------------------------------------------- #
# Parsers (pure: tested on recorded outputs)
# --------------------------------------------------------------------------- #

def names_in(text: str) -> list[str]:
    """The units a request names: foo.service, a known daemon's name, "the X service" / "il servizio X"."""
    found: list[str] = [match.group(1) for match in UNIT.finditer(text or "")]
    lowered = (text or "").lower()
    found += [name for name in DAEMONS if re.search(rf"(?<![\w.-]){re.escape(name.lower())}(?![\w-])", lowered)]
    for match in NAMED.finditer(text or ""):
        word = (match.group(1) or match.group(2) or "").strip(".")
        if word and word.lower() not in STOPWORDS:
            found.append(word)
    unique: list[str] = []
    for name in found:
        if name not in unique:
            unique.append(name)
    return unique[:4]


def exec_path(value: str) -> str:
    """ExecStart={ path=/usr/sbin/nginx ; argv[]=... }: the program's path."""
    match = re.search(r"path=(\S+)", value or "")
    return match.group(1) if match else ""


def ports_in(lines: list[str]) -> list[str]:
    ports = []
    for line in lines:
        for match in PORT.finditer(line):
            if 0 < int(match.group(1)) < 65536 and match.group(1) not in ports:
                ports.append(match.group(1))
    return ports


def findings(lines: list[str]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for line in lines:
        for kind, pattern in LOG_PATTERNS.items():
            if pattern.search(line) and len(found.setdefault(kind, [])) < 5:
                found[kind].append(line)
    return {kind: lines for kind, lines in found.items() if lines}


# --------------------------------------------------------------------------- #
# Collection
# --------------------------------------------------------------------------- #

def collect(case: Case, fs: probes.Fs, request: str = "", arguments: dict | None = None,
            earlier: dict | None = None) -> Observations:
    """Every read-only probe of the services case (nothing is started, stopped or changed)."""
    from engine.domains.computing.sysadmin.services import valid_name

    arguments = arguments or {}
    seen = Observations(user=fs.user())
    kept = str(((earlier or {}).get("case") or {}).get("data", {}).get("unit") or "")
    given = str(arguments.get("name") or "").strip()
    seen.named = [name for name in ([kept] if kept else []) + ([given] if given else []) + names_in(request)
                  if valid_name(name)]
    _failed(case, seen)
    for name in seen.named:
        if _show(seen, name):
            break
    if not seen.found and seen.failed and not kept:
        _show(seen, seen.failed[0][0], seen.failed[0][1])
    if not seen.show:
        if seen.named:
            seen.name = seen.named[0]
            case.check("unit", f"service {seen.name} runs", ABSENT, "no such unit (system or user)",
                       f"systemctl show {seen.name}")
            case.data["unit"] = seen.name
        else:
            case.check("unit", "a failed service", CONFIRMED, "no failed unit and no service named",
                       "systemctl list-units --failed")
        return seen
    case.data["unit"], case.data["scope"] = seen.name, seen.scope
    show = seen.show
    detail = (f"{seen.name} [{seen.scope}]: {show.get('ActiveState', '?')} ({show.get('SubState', '?')}), result "
              f"{show.get('Result', '?')}, exit status {show.get('ExecMainStatus', '?')}, restarts "
              f"{show.get('NRestarts', '0')}, load {show.get('LoadState', '?')}, start at boot "
              f"{show.get('UnitFileState') or '?'}")
    case.check("unit", f"service {seen.name} runs", CONFIRMED if seen.running else ABSENT, detail,
               f"systemctl {'--user ' if seen.scope == 'user' else ''}show {seen.name}")
    seen.program = exec_path(show.get("ExecStart", ""))
    if seen.program:
        seen.program_exists = fs.exists(seen.program)
        case.check("program", f"the program it starts exists ({seen.program})",
                   CONFIRMED if seen.program_exists else ABSENT, seen.program, f"stat {seen.program}")
    _journal(case, seen)
    if "port_in_use" in seen.findings:
        _port(case, fs, seen)
    if show.get("FragmentPath") and (seen.program_exists is False or "missing_file" in seen.findings):
        owner = probes.run(["dpkg", "-S", show["FragmentPath"]], timeout=10)
        if owner.ok and ":" in owner.stdout:
            seen.package = owner.stdout.split(":", 1)[0].split(",")[0].strip()
    return seen


def _failed(case: Case, seen: Observations) -> None:
    from engine.domains.computing.sysadmin.services import parse_list_units

    sources = []
    for user in (False, True):
        argv = ["systemctl", *(["--user"] if user else []), "list-units", "--failed", "--all", "--plain",
                "--no-legend", "--no-pager"]
        result = probes.run(argv, timeout=10)
        sources.append(result.display)
        if result.ok:
            seen.failed += [(row["unit"], "user" if user else "system") for row in parse_list_units(result.stdout)
                            if row.get("unit")]
    case.check("failed", "no failed units", ABSENT if seen.failed else CONFIRMED,
               ", ".join(f"{unit} [{scope}]" for unit, scope in seen.failed[:10]) or "none", "; ".join(sources))


def _show(seen: Observations, name: str, scope: str = "") -> bool:
    from engine.domains.computing.sysadmin.services import parse_show

    for user in ((scope == "user",) if scope else (False, True)):
        argv = ["systemctl", *(["--user"] if user else []), "show", name, "-p", ",".join(PROPERTIES), "--no-pager"]
        result = probes.run(argv, timeout=10)
        if not result.ok:
            continue
        show = parse_show(result.stdout)
        if show.get("LoadState") in ("not-found", "") and show.get("ActiveState") in ("inactive", ""):
            continue
        seen.name, seen.scope, seen.show = show.get("Id") or name, "user" if user else "system", show
        return True
    return False


def _journal(case: Case, seen: Observations) -> None:
    argv = ["journalctl", *(["--user"] if seen.scope == "user" else []), "-u", seen.name, "-b", "0", "-n",
            str(JOURNAL_LINES), "-q", "--no-pager", "-o", "cat"]
    result = probes.run(argv, timeout=15)
    if result.missing:
        case.check("journal", f"{seen.name}'s journal of this boot", TOOL_MISSING, "journalctl", result.display)
        return
    seen.journal = [redact_text(" ".join(line.split()))[:300] for line in result.stdout.splitlines() if line.strip()]
    groups = set(seen.user.get("groups", []))
    closed = seen.scope == "system" and not seen.journal and not groups & {"adm", "systemd-journal", "wheel", "root"}
    if not result.ok and not seen.journal or closed:
        seen.journal_denied = closed or "permission" in result.stderr.lower()
        case.check("journal", f"{seen.name}'s journal of this boot", DENIED if seen.journal_denied else INCONCLUSIVE,
                   "the system journal is readable only by the adm / systemd-journal groups" if seen.journal_denied
                   else (result.problem() or "no line"), result.display)
        if seen.journal_denied:
            case.limit("the service's journal needs the adm / systemd-journal group: its lines were not read (the "
                       "owner can run `sudo journalctl -u " + seen.name + " -b`)")
        return
    seen.findings = findings(seen.journal)
    summary = "; ".join(f"{kind} {len(lines)}" for kind, lines in seen.findings.items())
    case.check("journal", f"{seen.name}'s journal of this boot", CONFIRMED,
               (f"{len(seen.journal)} lines" + (f"; {summary}" if summary else "; no known failure line")
                + (f"; last: {seen.journal[-1]}" if seen.journal else "")), result.display)


def _port(case: Case, fs: probes.Fs, seen: Observations) -> None:
    from engine.domains.computing.sysadmin.network import parse_ss

    ports = ports_in(seen.findings["port_in_use"])
    if not ports:
        return
    seen.port = ports[0]
    result = probes.run(["ss", "-H", "-tulpn"], timeout=10)
    if not result.ok:
        case.check("port", f"who listens on port {seen.port}", TOOL_MISSING if result.missing else INCONCLUSIVE,
                   result.problem(), result.display)
        return
    seen.listeners = [row for row in parse_ss(result.stdout) if row["port"] == seen.port]
    for row in seen.listeners:
        holder = re.search(r"(\S+) \(pid (\d+)\)", row["process"])
        row.update(name=holder.group(1) if holder else "", pid=int(holder.group(2)) if holder else 0)
        row["own"] = bool(holder) and fs.owns(row["pid"])
        row["unit"] = ""
        if row["name"] and not row["own"] and row["name"] != seen.name.split(".")[0]:
            from engine.domains.computing.sysadmin.technician import common

            state, _ = common.systemctl_state(row["name"])
            row["unit"] = row["name"] if state == "active" else ""      # a service of its own: stop it, not kill
    case.check("port", f"port {seen.port} free", ABSENT if seen.listeners else CONFIRMED,
               "; ".join(f"{row['proto']} {row['address']}:{row['port']} {row['process']}" for row in seen.listeners)
               or "nobody listens on it now", result.display)
