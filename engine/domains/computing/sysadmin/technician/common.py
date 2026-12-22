"""
What every case shares after its observations: the next step of the top cause, the outcome, the verification after a
fix, the package names of the exact release, the kernel log of this boot and the USB interfaces of a class.

A case module (webcam.py, audio.py, disk.py, service.py, radio.py) gives

  collect(case, fs, request, arguments) -> observations     every read-only probe, each one a check of the case
  diagnose(case, seen)                                       its rules module: the ranked causes and the outcome
  verify(case, earlier)                                      after a fix: the check that failed first, repeated

and this module keeps the parts that must read the same in every case: a cause below DECISIVE is listed, never acted
on; "resolved and verified" only when the cause found first is gone, the check it rested on was repeated and passes,
and no other cause stands out now.
"""

from __future__ import annotations

import re

from engine.domains.computing.sysadmin.technician import probes
from engine.domains.computing.sysadmin.technician.evidence import (
    ABSENT, CONFIRMED, DENIED, DIAGNOSED, INCONCLUSIVE, NO_FAULT, NOT_RESOLVED, RESOLVED, TOOL_MISSING, WAITING, Case,
    Hypothesis)

DECISIVE = 40                                   # a cause below this score is listed, never acted on
NOT_REPEATED = ("", INCONCLUSIVE, DENIED, TOOL_MISSING)


def next_step(top: Hypothesis) -> str:
    """The step the model gives the owner for the top cause: its typed fix (sys_fix / an existing tool after the
    owner's confirmation, or the owner's command), else the check that tells it apart."""
    action = top.action
    if not action:
        return f"{top.title}: {top.tells_apart}" if top.tells_apart else top.title
    if action.get("via"):
        root = (" and administrator rights come only from the system's own password dialog (polkit; without it "
                "sys_fix gives the owner the command)") if action.get("needs_root") else ""
        return (f"{top.title}. Explain the fix in one sentence, then call {action['via']}: it runs `{action['command']}`"
                f" only after the owner confirms in its dialog{root} (undo: {action['undo']})"
                + (f"; after it: {action['after']}" if action.get("after") else "") + "; then run the check again")
    if action.get("needs_root"):
        return (f"{top.title}. The fix needs administrator rights, so CarlEgid does not run it: give the owner "
                f"`{action['command']}` (why: {action['effect']}; undo: {action['undo']})"
                + (f"; after it: {action['after']}" if action.get("after") else "")
                + "; then ask for the check again")
    return (f"{top.title}. The owner runs `{action['command']}` in a terminal (no administrator rights; no typed fix "
            f"of CarlEgid runs it yet; undo: {action['undo']})" + (f"; after it: {action['after']}"
                                                                  if action.get("after") else ""))


def finish(case: Case, failed_check: dict[str, str], no_fault: str, undecided: str) -> None:
    """Ranks the causes, sets the outcome, the next step and the check the top cause rests on."""
    case.rank()
    top = case.top
    if top is None or top.score < DECISIVE:
        case.outcome = NO_FAULT if top is None else DIAGNOSED
        case.next_step = no_fault if top is None else undecided
        return
    case.outcome = DIAGNOSED
    case.next_step = next_step(top)
    case.data["failed_check"] = failed_check.get(top.cause, "")


def verify(case: Case, earlier: dict, passes: dict[str, tuple[str, ...]] | None = None) -> None:
    """After a fix: the cause found first and the check it rested on, repeated (`passes`: the states of that check
    that mean "fixed", CONFIRMED by default)."""
    failed = str(earlier.get("failed_check") or "")
    cause = str(earlier.get("cause") or "")
    still = any(item.cause == cause and item.score >= DECISIVE for item in case.hypotheses)
    now = case.state_of(failed) if failed else ""
    good = (passes or {}).get(failed, (CONFIRMED,))
    case.verification = [f"the cause found first ({cause or '?'}) is " + ("STILL present" if still else "gone"),
                         f"the check that failed first ({failed or '?'}) is now {now or 'not repeated'}"]
    other = next((item for item in case.hypotheses if item.cause != cause and item.score >= DECISIVE), None)
    if still:
        case.outcome = NOT_RESOLVED
    elif now in NOT_REPEATED and failed:
        case.outcome = WAITING
        case.next_step = (f"the cause found first is gone, but the check it rested on ({failed}) could not be "
                          f"repeated now ({now or 'not run'}): ask for the check again when it can run")
    elif now not in good and failed:
        case.outcome = NOT_RESOLVED
    elif other is not None:
        case.outcome = NOT_RESOLVED
        case.verification.append(f"another cause stands out now: {other.title}")
        case.next_step = next_step(other)
    else:
        case.outcome = RESOLVED
        case.next_step = "resolved and verified on this computer: the check that failed first passes now"


def apt_candidates(names: tuple[str, ...] | list[str]) -> list[str]:
    """The names this release's LOCAL apt index has a candidate for (apt-cache policy: offline, no rights)."""
    result = probes.run(["apt-cache", "policy", *names], timeout=15)
    if not result.ok:
        return []
    found, current = [], ""
    for line in result.stdout.splitlines():
        if line and not line.startswith(" ") and line.endswith(":"):
            current = line[:-1].strip()
        elif current and line.strip().startswith("Candidate:") and "(none)" not in line:
            found.append(current)
    return [name for name in names if name in found]


def apt_missing(names: tuple[str, ...] | list[str]) -> list[str]:
    """The names this release's local apt index has a candidate for and that are NOT installed yet."""
    from engine.domains.computing.sysadmin.technician.kit import parse_policy

    result = probes.run(["apt-cache", "policy", *names], timeout=15)
    if not result.ok:
        return []
    installed = {name for name, version in _installed_lines(result.stdout).items() if version}
    policy = parse_policy(result.stdout)
    return [name for name in names if policy.get(name) and name not in installed]


def _installed_lines(text: str) -> dict[str, str]:
    found, current = {}, ""
    for line in text.splitlines():
        if line and not line.startswith(" ") and line.rstrip().endswith(":"):
            current = line.rstrip()[:-1].strip()
        elif current and line.strip().startswith("Installed:"):
            value = line.split(":", 1)[1].strip()
            found[current] = "" if value == "(none)" else value
    return found


def install_action(host: dict, names: tuple[str, ...]) -> dict | None:
    """install_packages for the names of this release that apt knows and that are not installed (Debian / Ubuntu),
    else None."""
    from engine.domains.computing.sysadmin.technician import actions

    if host.get("distro") not in ("ubuntu", "debian") and "debian" not in (host.get("like") or []):
        return None
    available = apt_missing(names)
    return actions.build("install_packages", manager="apt", packages=available).to_dict() if available else None


# --------------------------------------------------------------------------- #
# Shared probes
# --------------------------------------------------------------------------- #

def kernel_log(grep: str) -> tuple[probes.CommandResult, probes.CommandResult | None]:
    """This boot's kernel lines matching `grep` (journalctl's own filter), else dmesg (often restricted)."""
    base = ["journalctl", "-k", "-b", "0", "--no-pager", "-q", "-o", "short-monotonic"]
    result = probes.run([*base, "--case-sensitive=false", "-g", grep, "-n", "2000"], timeout=15)
    if result.code not in (0, 1) and "pattern" in (result.stderr or "").lower():
        result = probes.run([*base, "-n", "5000"], timeout=15)
    if result.ok and result.stdout.strip() or result.code == 1 and not result.stderr.strip():
        return result, None
    return result, probes.run(["dmesg"], timeout=10)


def kernel_check(case: Case, result, fallback, patterns: dict[str, re.Pattern], limit: int = 20,
                 what: str = "kernel log of this boot") -> dict[str, list[str]]:
    """The kernel log as the check "kernel": its lines by kind (redacted), or why it could not be read."""
    from engine.domains.computing.sysadmin.redact import redact_text

    source = result.display if fallback is None else f"{result.display}; {fallback.display}"
    text = result.stdout if fallback is None else (fallback.stdout if fallback.ok else "")
    if fallback is not None and not text:
        why = (result.stderr or fallback.stderr or result.problem() or fallback.problem()).strip()[:200]
        denied = any(word in why.lower() for word in ("permission", "not permitted", "insufficient"))
        case.check("kernel", what, DENIED if denied else
                   TOOL_MISSING if result.missing and fallback.missing else INCONCLUSIVE, why, source)
        if denied:
            case.limit("the kernel log needs the adm / systemd-journal group: its lines were not read")
        return {}
    found: dict[str, list[str]] = {}
    for line in text.splitlines():
        for kind, pattern in patterns.items():
            if pattern.search(line) and len(found.setdefault(kind, [])) < limit:
                found[kind].append(redact_text(" ".join(line.split()))[:300])
    summary = "; ".join(f"{kind} {len(lines)}" for kind, lines in found.items()) or "no related line"
    case.check("kernel", what, CONFIRMED, summary, source)
    return found


def usb_interfaces(fs: probes.Fs, classes: tuple[str, ...]) -> list[dict]:
    """The USB interfaces of these classes (bInterfaceClass, hex): device, id, name, the driver bound."""
    found: list[dict] = []
    for entry in fs.listdir("/sys/bus/usb/devices"):
        if ":" not in entry or fs.read(f"/sys/bus/usb/devices/{entry}/bInterfaceClass").lower() not in classes:
            continue
        device = entry.split(":")[0]
        base = f"/sys/bus/usb/devices/{device}"
        if any(item["device"] == device for item in found):
            continue
        found.append({"device": device, "interface": entry,
                      "id": f"{fs.read(f'{base}/idVendor')}:{fs.read(f'{base}/idProduct')}",
                      "name": " ".join(filter(None, (fs.read(f"{base}/manufacturer"), fs.read(f"{base}/product"))))
                      or "USB device", "class": fs.read(f"/sys/bus/usb/devices/{entry}/bInterfaceClass").lower(),
                      "driver": fs.link_name(f"/sys/bus/usb/devices/{entry}/driver")})
    return found


def pci_devices(case: Case, pattern: re.Pattern, check: str, what: str) -> list[dict]:
    """lspci -nnk rows whose class or name matches: slot, name, driver, modules (the check `check`)."""
    from engine.domains.computing.sysadmin.hardware import parse_lspci_k

    result = probes.run(["lspci", "-nnk"], timeout=10)
    if result.missing:
        case.check(check, what, TOOL_MISSING, "lspci (package pciutils)", result.display)
        return []
    rows = [row for row in parse_lspci_k(result.stdout) if pattern.search(f"{row['class']} {row['name']}")]
    case.check(check, what, CONFIRMED if rows else ABSENT,
               "; ".join(f"{row['name']} driver {row['driver'] or 'NONE'}" for row in rows) or "none",
               result.display)
    return rows


def other_host(case: Case, nothing_here: bool, what: str) -> Hypothesis | None:
    """The app or browser runs on another machine: the engine's checks cannot speak for its device."""
    host = case.target
    elsewhere = host.get("server") or host.get("remote_session") or host.get("container")
    if host.get("remote_client") is True:
        score = 80
    elif nothing_here and elsewhere:
        score = 75
    else:
        return None
    evidence = ["the browser runs on another machine (the interface said so)" if host.get("remote_client") else
                "this machine is " + ", ".join(w for w, on in (("a server without a desktop", host.get("server")),
                                                              ("reached over SSH", host.get("remote_session")),
                                                              ("a container", host.get("container"))) if on)]
    if nothing_here:
        evidence.append(f"no {what} of any kind is visible on this machine")
    return Hypothesis("other_host", f"the {what} that matters is on the machine where the app or browser runs, not "
                      "on the engine's machine", score, evidence,
                      tells_apart=f"check the {what} on that machine; the engine's checks cannot see it")


def systemctl_state(unit: str, user: bool = False) -> tuple[str, probes.CommandResult]:
    """`systemctl [--user] is-active unit`: active / inactive / failed / ... ("" when it could not tell)."""
    result = probes.run(["systemctl", *(["--user"] if user else []), "is-active", unit], timeout=5)
    state = result.stdout.strip().splitlines()[0] if result.stdout.strip() else ""
    return state, result


def unit_loaded(unit: str) -> bool | None:
    """The unit file exists (`systemctl show -p LoadState`): False when not-found, None when it could not tell."""
    result = probes.run(["systemctl", "show", unit, "-p", "LoadState", "--no-pager"], timeout=5)
    if not result.ok or "LoadState=" not in result.stdout:
        return None
    return "LoadState=not-found" not in result.stdout
