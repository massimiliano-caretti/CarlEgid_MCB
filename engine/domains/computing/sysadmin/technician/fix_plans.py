"""
The technician's typed fixes that sys_fix runs (DI26, the owner's OK of 2026-12-22 for the new action values), and
the review sys_fix asks of its existing cleanup actions while sysadmin.technician is on.

  plan(os_name, action, args)    audio_output, alsa_unmute, rfkill_unblock, radio_on, reset_service, unmask_service,
                                 daemon_reload: the name given is checked against what the technician's read-only
                                 probes find NOW (the sinks the sound server lists, the default output's card and its
                                 switches, /sys/class/rfkill, NetworkManager / bluetoothctl, systemctl show); nothing
                                 to do is a FixError, never a run. Each Plan carries its exact argv, its undo (or why
                                 there is none) and the re-check: the same probe that showed the problem.
  review(os_name, plan, args)    the disk cleanups (vacuum_journal, clean_package_cache, autoremove_packages, a snap
                                 revision's remove_package): the space each frees, measured first and shown in the
                                 confirmation; a snap revision only when it is a disabled (old) one.

Nothing here runs a change: sys_fix runs the steps after the owner's confirmation; root comes only from the system's
own administrator dialog (elevation.py), else the command is the owner's. Imported only when one of these is asked.
"""

from __future__ import annotations

import re

from engine.domains.computing.sysadmin import commands, fixes
from engine.domains.computing.sysadmin.fixes.common import SIZE_PATTERN, FixError, Plan
from engine.domains.computing.sysadmin.report import Report
from engine.domains.computing.sysadmin.technician import probes
from engine.domains.computing.sysadmin.technician.actions import CONTROL, SERVICE, SINK
from engine.domains.computing.sysadmin.technician.evidence import Case

ALSA_SWITCHES = ("Master", "Speaker", "Headphone", "PCM", "Front")      # the switches the sound case reads
RADIOS = {"wifi": "wifi", "wlan": "wifi", "bluetooth": "bluetooth"}


def plan(os_name: str, action: str, args: dict) -> Plan:
    if os_name != "linux":
        raise FixError(f"{action} is a fix of the Linux technician")
    return BUILDERS[action](args)


# --------------------------------------------------------------------------- #
# Sound
# --------------------------------------------------------------------------- #

def _outputs():
    """The sound server's outputs as the sound case reads them (audio._outputs): Observations."""
    from engine.domains.computing.sysadmin.technician import audio

    seen = audio.Observations()
    audio._outputs(Case("audio"), seen)
    return seen


def _key(seen, sink: dict) -> str:
    """The name sys_fix takes for a sink: its name with pactl, its node id with wpctl."""
    return str((sink.get("name") if seen.backend == "pactl" else sink.get("id")) or "")


def _audio_output(args: dict) -> Plan:
    name = _name(args, SINK, "the output: its sink name (pactl) or node id (wpctl), from the sound case")
    seen = _outputs()
    if not seen.server_reached:
        raise FixError("no sound server answered (pactl / wpctl): there is no output to choose")
    listed = {_key(seen, sink): sink for sink in seen.real_sinks}
    if name not in listed:
        raise FixError(f"{name} is not one of the outputs the sound server lists now ({', '.join(listed) or 'none'})")
    previous = _key(seen, seen.default)
    if previous == name:
        raise FixError(f"{name} is already the default output")
    verb = ["pactl", "set-default-sink"] if seen.backend == "pactl" else ["wpctl", "set-default"]
    label = listed[name].get("description") or name
    before = seen.default.get("description") or previous or "no output"

    def check() -> tuple[bool, Report]:
        now = _outputs()
        report = Report("sys_hardware", "linux")
        report.source("pactl info; pactl list sinks" if now.backend == "pactl" else "wpctl status")
        report.fact(f"default output now: {now.default.get('description') or _key(now, now.default) or 'none'}")
        return _key(now, now.default) == name, report

    undo = commands.display([*verb, previous]) if previous else "choose the old output in the sound settings"
    return Plan("audio_output", label, [[*verb, name]], False, f"the sound goes to {label} instead of {before}",
                undo, "low: an app already playing may keep the old output until it is restarted",
                lambda: fixes._wait_until(check, 4.0), timeout=30)


def _mixer() -> tuple[int | None, dict[str, dict]]:
    """The default output's ALSA card and its playback switches, read as the sound case reads them."""
    from engine.domains.computing.sysadmin.technician import audio

    card = str(_outputs().default.get("card") or "")
    if not card.isdigit():
        cards = audio.parse_cards(probes.Fs().read("/proc/asound/cards"))
        card = str(cards[0]["index"]) if len(cards) == 1 else ""
    if not card.isdigit():
        return None, {}
    result = probes.run(["amixer", "-c", card, "scontents"], timeout=5)
    if not result.ok:
        return None, {}
    controls = audio.parse_amixer(result.stdout)
    return int(card), {name: item for name, item in controls.items() if name in ALSA_SWITCHES}


def _alsa_unmute(args: dict) -> Plan:
    control = _name(args, CONTROL, "the ALSA switch: " + ", ".join(ALSA_SWITCHES))
    card, controls = _mixer()
    if card is None:
        raise FixError("the default output's sound card and its mixer could not be read (amixer, alsa-utils)")
    if control not in controls:
        raise FixError(f"card {card} has no playback switch {control} (it has: {', '.join(controls) or 'none'})")
    if not controls[control]["muted"]:
        raise FixError(f"{control} of card {card} is already on")

    def check() -> tuple[bool, Report]:
        now_card, now = _mixer()
        report = Report("sys_hardware", "linux")
        report.source(f"amixer -c {card} scontents")
        state = "unknown" if now_card != card or control not in now else "off" if now[control]["muted"] else "on"
        report.fact(f"card {card} {control}: {state}")
        return state == "on", report

    return Plan("alsa_unmute", f"card {card} {control}", [["amixer", "-c", str(card), "-q", "sset", control,
                                                            "unmute"]], False,
                f"the {control} switch of sound card {card} is turned on (the driver's own mixer, below the sound "
                "server)", f"amixer -c {card} -q sset {commands.display([control])} mute",
                "low: it plays at the volume that switch had", lambda: fixes._wait_until(check, 3.0), timeout=30)


# --------------------------------------------------------------------------- #
# Wi-Fi and Bluetooth
# --------------------------------------------------------------------------- #

def _radio(args: dict) -> str:
    radio = RADIOS.get(str(args.get("name") or "").strip().lower())
    if radio is None:
        raise FixError("name: wifi or bluetooth")
    return radio


def _rfkill(radio: str):
    from engine.domains.computing.sysadmin.technician import radio as radio_case

    seen = radio_case.Observations(radio=radio)
    radio_case._rfkill(Case(radio), probes.Fs(), seen)
    return seen


def _rfkill_unblock(args: dict) -> Plan:
    radio = _radio(args)
    seen = _rfkill(radio)
    if not seen.rfkill:
        raise FixError(f"no {radio} radio is listed in /sys/class/rfkill")
    if seen.hard_blocked:
        raise FixError(f"the {radio} radio is switched off in hardware (a switch, the Fn + radio key or the BIOS): "
                       "no command can turn it on, turn that on first")
    if not seen.soft_blocked:
        raise FixError(f"the {radio} radio is not blocked in software: nothing to unblock")
    admin = not seen.rfkill_writable

    def check() -> tuple[bool, Report]:
        now = _rfkill(radio)
        report = Report("sys_network", "linux")
        report.source("/sys/class/rfkill/*/{type,soft,hard}")
        report.fact(f"{radio} rfkill: " + ("; ".join(f"{item['name']} soft {'on' if item['soft'] else 'off'}"
                                                     for item in now.rfkill) or "no radio"))
        return bool(now.rfkill) and not now.soft_blocked, report

    return Plan("rfkill_unblock", radio, [["rfkill", "unblock", radio]], admin,
                f"the {radio} radio's software switch (rfkill, airplane mode) is turned on",
                f"{'sudo ' if admin else ''}rfkill block {radio}", "none", lambda: fixes._wait_until(check, 3.0),
                timeout=30)


def _nm_wifi() -> dict[str, str]:
    from engine.domains.computing.sysadmin.technician import radio as radio_case

    result = probes.run(["nmcli", "-t", "-f", "RUNNING,STATE,WIFI-HW,WIFI", "general"], timeout=5)
    return radio_case.parse_nmcli_general(result.stdout) if result.ok else {}


def _bt_show() -> dict[str, str]:
    from engine.domains.computing.sysadmin.technician import radio as radio_case

    result = probes.run(["bluetoothctl", "show"], timeout=5)
    return radio_case.parse_bluetoothctl_show(result.stdout) if result.ok else {}


def _radio_on(args: dict) -> Plan:
    radio = _radio(args)
    if _rfkill(radio).soft_blocked:
        raise FixError(f"the {radio} radio is blocked in software: rfkill_unblock {radio} first")
    if radio == "wifi":
        general = _nm_wifi()
        if not general:
            raise FixError("NetworkManager did not answer (nmcli general): it is not running or not installed")
        if general.get("wifi") != "disabled":
            raise FixError(f"NetworkManager's Wi-Fi radio is {general.get('wifi') or 'unknown'}, not disabled")
        steps, undo, source = [["nmcli", "radio", "wifi", "on"]], "nmcli radio wifi off", "nmcli general"
        changes = "NetworkManager turns the Wi-Fi radio on"
        done = lambda: _nm_wifi().get("wifi") == "enabled"                          # noqa: E731
    else:
        show = _bt_show()
        if not show or show.get("controller") == "no":
            raise FixError("no Bluetooth adapter answers (bluetoothctl show): check the bluetooth service first")
        if show.get("Powered") != "no":
            raise FixError(f"the Bluetooth adapter is already powered ({show.get('Powered') or 'unknown'})")
        steps, undo, source = [["bluetoothctl", "power", "on"]], "bluetoothctl power off", "bluetoothctl show"
        changes = "the Bluetooth adapter is powered on"
        done = lambda: _bt_show().get("Powered") == "yes"                           # noqa: E731

    def check() -> tuple[bool, Report]:
        passed = done()
        report = Report("sys_network", "linux")
        report.source(source)
        report.fact(f"{radio} radio: {'on' if passed else 'still off'}")
        return passed, report

    return Plan("radio_on", radio, steps, False, changes, undo, "none", lambda: fixes._wait_until(check, 5.0),
                timeout=30)


# --------------------------------------------------------------------------- #
# systemd units
# --------------------------------------------------------------------------- #

def _unit(args: dict) -> tuple[str, str, dict[str, str]]:
    """(name, scope, systemctl show) of a unit that exists in that scope."""
    from engine.domains.computing.sysadmin.technician import service

    name = _name(args, SERVICE, "the unit, e.g. nginx.service")
    scope = str(args.get("scope") or "system").strip().lower()
    if scope not in ("system", "user"):
        raise FixError("scope: system or user")
    seen = service.Observations()
    if not service._show(seen, name, scope):
        raise FixError(f"there is no unit {name} in the {scope} service manager")
    return seen.name or name, scope, seen.show


def _systemctl(scope: str) -> list[str]:
    return ["systemctl", *(["--user"] if scope == "user" else [])]


def _unit_check(name: str, scope: str, passed):
    def check() -> tuple[bool, Report]:
        from engine.domains.computing.sysadmin.technician import service

        seen = service.Observations()
        found = service._show(seen, name, scope)
        report = Report("sys_services", "linux")
        report.source(f"{' '.join(_systemctl(scope))} show {name}")
        show = seen.show if found else {}
        report.fact(f"{name} ({scope}): LoadState {show.get('LoadState', '?')}, ActiveState "
                    f"{show.get('ActiveState', '?')}, NeedDaemonReload {show.get('NeedDaemonReload', '?')}")
        return found and passed(seen), report

    return lambda: fixes._wait_until(check, 8.0)


def _reset_service(args: dict) -> Plan:
    name, scope, show = _unit(args)
    if show.get("ActiveState") in ("active", "reloading"):
        raise FixError(f"{name} is {show['ActiveState']}: nothing to reset (restart_service restarts it)")
    if "masked" in (show.get("LoadState"), show.get("UnitFileState")):
        raise FixError(f"{name} is masked: unmask_service first")
    prefix = _systemctl(scope)
    return Plan("reset_service", f"{name} ({scope})", [[*prefix, "reset-failed", name], [*prefix, "restart", name]],
                scope == "system", f"systemd forgets {name}'s failed starts (its start limit) and starts it again",
                "nothing to undo: only the failure counter is cleared; stop_service stops it again",
                "low: if the cause is still there it fails again, with the real error in its journal",
                _unit_check(name, scope, lambda seen: seen.running), timeout=120)


def _unmask_service(args: dict) -> Plan:
    name, scope, show = _unit(args)
    if "masked" not in (show.get("LoadState"), show.get("UnitFileState")):
        raise FixError(f"{name} is not masked")
    prefix = _systemctl(scope)
    return Plan("unmask_service", f"{name} ({scope})", [[*prefix, "unmask", name]], scope == "system",
                f"{name} is unmasked: it may be started again (by hand, at boot when enabled, or by a unit that "
                "needs it)", f"{'sudo ' if scope == 'system' else ''}{' '.join(prefix)} mask {name}",
                "medium: someone may have masked it on purpose", _unit_check(
                    name, scope, lambda seen: "masked" not in (seen.show.get("LoadState"),
                                                               seen.show.get("UnitFileState"))),
                timeout=60)


def _daemon_reload(args: dict) -> Plan:
    name, scope, show = _unit(args)
    if show.get("NeedDaemonReload") != "yes":
        raise FixError(f"{name} does not need a daemon-reload (NeedDaemonReload {show.get('NeedDaemonReload')})")
    return Plan("daemon_reload", f"systemd ({scope})", [[*_systemctl(scope), "daemon-reload"]], scope == "system",
                "systemd re-reads the unit files as they are on disk now (no unit is started or stopped)",
                "nothing to undo: systemd only re-read the files", "low",
                _unit_check(name, scope, lambda seen: seen.show.get("NeedDaemonReload") != "yes"),
                timeout=60)


BUILDERS = {"audio_output": _audio_output, "alsa_unmute": _alsa_unmute, "rfkill_unblock": _rfkill_unblock,
            "radio_on": _radio_on, "reset_service": _reset_service, "unmask_service": _unmask_service,
            "daemon_reload": _daemon_reload}


# --------------------------------------------------------------------------- #
# The disk cleanups: the space first
# --------------------------------------------------------------------------- #

def review(os_name: str, plan: Plan, args: dict) -> Plan:
    """The space a disk cleanup frees, measured now and put first in what it changes; a snap revision must be a
    disabled one. Other plans are returned as they are."""
    if os_name != "linux":
        return plan
    action = plan.action
    if action == "vacuum_journal":
        frees = _journal_frees(plan.target)
    elif action == "clean_package_cache" and plan.target == "apt":
        frees = _measure("folder", "/var/cache/apt/archives")
    elif action == "autoremove_packages" and plan.target == "apt":
        frees = _autoremove_frees()
    elif action == "remove_package" and str(args.get("revision") or "").strip():
        frees = _snap_frees(str(args.get("package") or args.get("name") or "").strip(),
                            str(args.get("revision")).strip())
    else:
        return plan
    from engine.domains.computing.sysadmin.technician.disk import human

    plan.changes = (f"frees about {human(frees)}: " if frees is not None else
                    "frees an amount that could not be measured now: ") + plan.changes
    return plan


def _measure(kind: str, path: str) -> int | None:
    from engine.domains.computing.sysadmin.technician import disk

    fs = probes.Fs()
    return disk.folder_size(fs, path) if kind == "folder" else disk.file_size(fs, path)


def _journal_frees(size: str) -> int | None:
    from engine.domains.computing.sysadmin.disks import parse_journal_usage

    match = SIZE_PATTERN.match(size)
    result = probes.run(["journalctl", "--disk-usage"], timeout=15)
    used = parse_journal_usage(result.stdout) if result.ok else None
    if used is None or not match:
        return None
    target = int(match.group(1)) * {"K": 1024, "M": 1024 ** 2, "G": 1024 ** 3}[match.group(2).upper()]
    return max(0, used - target)


def _autoremove_frees() -> int | None:
    from engine.domains.computing.sysadmin.technician import disk

    simulated = probes.run(["apt-get", "-s", "autoremove"], timeout=30)
    if not simulated.ok:
        return None
    names = disk.parse_autoremove(simulated.stdout)
    if not names:
        return 0
    sizes = disk.parse_installed_sizes(probes.run(["dpkg-query", "-W", "-f", "${Package}\t${Installed-Size}\n",
                                                   *names], timeout=15).stdout)
    return sum(sizes.get(name, 0) for name in names)


def _snap_frees(snap: str, revision: str) -> int | None:
    from engine.domains.computing.sysadmin.technician import disk

    listed = probes.run(["snap", "list", "--all"], timeout=15)
    disabled = {(row["name"], row["revision"]) for row in disk.parse_disabled_snaps(listed.stdout)} if listed.ok \
        else set()
    if (snap, revision) not in disabled:
        raise FixError(f"revision {revision} of {snap} is not a disabled (old) revision in `snap list --all`: the "
                       "revision in use is never removed this way")
    return _measure("file", f"/var/lib/snapd/snaps/{snap}_{revision}.snap")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _name(args: dict, pattern: re.Pattern, what: str) -> str:
    name = str(args.get("name") or "").strip()
    if not pattern.match(name):
        raise FixError(f"name: {what} (got {name[:60]!r})")
    return name
