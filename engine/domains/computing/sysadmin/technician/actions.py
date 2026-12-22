"""
The CLOSED catalogue of typed actions a case may propose. Each kind takes a few validated parameters and gives the
exact command, what it changes, its undo and whether it needs administrator rights. No free text ever becomes a
command: an invalid parameter is an ActionError, and there is no kind that runs an arbitrary command line.

How an action runs:
  via sys_fix     the kinds with a sys_fix action (end_process, the services, the default output, the ALSA switch,
                  rfkill, the Wi-Fi radio / Bluetooth power, the disk cleanups): it runs only after the owner's
                  explicit confirmation in sys_fix's dialog, with its preview, undo, audit row and re-check. The ones
                  that need root (ROOT_BY_OWNER, the owner's OK of 2026-12-22) get it only from the system's own
                  administrator dialog (polkit's pkexec: the owner types the password there, never to CarlEgid);
                  without that dialog sys_fix returns the command for the owner
  via a tool      the output's mute and volume map to system_volume (unmute / set), which asks every time
  for the owner   the other kinds that need root (a kernel module, a group, a snap interface, a package install) are
                  NEVER run by CarlEgid: the command is shown for the owner's terminal with why; a kind no typed fix
                  runs yet (the flatpak permissions) is shown the same way, without sudo
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from engine.domains.computing.sysadmin import commands

MODULE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
ACCOUNT = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
SNAP = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$")
FLATPAK_APP = re.compile(r"^[A-Za-z_][\w-]*(?:\.[A-Za-z_][\w-]*){2,}$")
PACKAGE = re.compile(r"^[a-z0-9][a-z0-9+.\-]{0,99}(?:=[A-Za-z0-9.+~:\-]{1,100})?$")   # name or name=version
SERVICE = re.compile(r"^(?!-)[A-Za-z0-9@_.:\-]{1,120}$")
SINK = re.compile(r"^(?!-)[A-Za-z0-9_.:@+\-]{1,200}$")                  # a PipeWire / PulseAudio sink name or id
CONTROL = re.compile(r"^[A-Za-z][A-Za-z0-9 _\-]{0,40}$")                  # an ALSA simple mixer control
SIZE = re.compile(r"^(\d{1,5})([MG])$")
RADIO = ("wifi", "wlan", "bluetooth")
# the kinds that need root which sys_fix may run for the open case's proposed action, through the system's own
# administrator dialog after the owner's confirmation (owner 2026-12-22: "Sì, amplialo ora")
ROOT_BY_OWNER = frozenset({"restart_service", "reset_and_restart", "unmask_service", "daemon_reload",
                           "clean_package_cache", "vacuum_journal", "autoremove_packages", "remove_snap_revision",
                           "rfkill_unblock"})
RELOGIN = ("log out and in again (or reboot) so the new group applies to the session, then restart CarlEgid; "
           "ask for the check again afterwards")


class ActionError(ValueError):
    """The action cannot be built (unknown kind, invalid parameter): the reason, for the model."""


@dataclass
class TypedAction:
    kind: str
    params: dict
    target: str
    effect: str                               # what it changes, in plain words
    argv: list[list[str]]                     # the exact command(s), without sudo
    undo: str
    needs_root: bool
    via: str = ""                             # the sys_fix call that runs it ("" = shown for the owner)
    via_args: dict = field(default_factory=dict)
    after: str = ""                           # a re-login / reboot / app restart needed before the verification

    @property
    def command(self) -> str:
        prefix = "sudo " if self.needs_root else ""
        return " && ".join(prefix + commands.display(step) for step in self.argv)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["command"] = self.command
        return data


# --------------------------------------------------------------------------- #
# The kinds
# --------------------------------------------------------------------------- #

def _end_process(pid: int, name: str, own: bool, frees: str = "the camera") -> TypedAction:
    pid = _int(pid, "pid")
    if pid <= 1:
        raise ActionError("pid 0 / 1 is the system itself")
    argv = [["kill", "-TERM", str(pid)]]
    via_args = {"action": "end_process", "pid": pid}
    return TypedAction("end_process", {"pid": pid, "name": name}, f"{name} (pid {pid})",
                       f"{name} (pid {pid}) is asked to close, which frees {frees} (unsaved work in it is lost)",
                       argv, f"start {name} again", needs_root=not own,
                       via="" if not own else f"sys_fix {_json(via_args)}", via_args={} if not own else via_args)


def _restart_user_service(name: str) -> TypedAction:
    if not SERVICE.match(str(name or "")):
        raise ActionError(f"invalid service name {str(name)[:60]!r}")
    via_args = {"action": "restart_service", "name": name, "scope": "user"}
    return TypedAction("restart_user_service", {"name": name}, name,
                       f"the {name} service of the owner's session is restarted (apps using it reconnect)",
                       [["systemctl", "--user", "restart", name]], "nothing to undo (the service was restarted)",
                       needs_root=False, via=f"sys_fix {_json(via_args)}", via_args=via_args)


def _load_kernel_module(module: str) -> TypedAction:
    if not MODULE.match(str(module or "")):
        raise ActionError(f"invalid module name {str(module)[:60]!r}")
    return TypedAction("load_kernel_module", {"module": module}, module, f"the kernel module {module} is loaded now "
                       "(until the next boot)", [["modprobe", module]], f"sudo modprobe -r {module}", needs_root=True,
                       after="unplug and plug the camera back in if no /dev/video node appears")


def _add_user_to_group(user: str, group: str, device: str = "the camera's device nodes") -> TypedAction:
    for value, what in ((user, "user"), (group, "group")):
        if not ACCOUNT.match(str(value or "")):
            raise ActionError(f"invalid {what} name {str(value)[:40]!r}")
    return TypedAction("add_user_to_group", {"user": user, "group": group}, f"{user} -> {group}",
                       f"{user} joins the {group} group, which may open {device}",
                       [["usermod", "-aG", group, user]], f"sudo gpasswd -d {user} {group}", needs_root=True,
                       after=RELOGIN)


def _snap_connect(snap: str, plug: str = "camera") -> TypedAction:
    if not SNAP.match(str(snap or "")) or plug != "camera":
        raise ActionError(f"invalid snap {str(snap)[:40]!r} or interface {plug!r} (only camera)")
    return TypedAction("snap_connect", {"snap": snap, "plug": plug}, f"{snap}:{plug}",
                       f"the {snap} snap gets its camera interface connected", [["snap", "connect", f"{snap}:{plug}"]],
                       f"sudo snap disconnect {snap}:{plug}", needs_root=True, after=f"restart {snap}")


def _flatpak_device_access(app: str) -> TypedAction:
    _flatpak(app)
    return TypedAction("flatpak_device_access", {"app": app}, app,
                       f"the {app} flatpak may open the devices of this computer (cameras included), for this user",
                       [["flatpak", "override", "--user", "--device=all", app]],
                       f"flatpak override --user --nodevice=all {app}", needs_root=False, after=f"restart {app}")


def _flatpak_portal_camera(app: str) -> TypedAction:
    _flatpak(app)
    return TypedAction("flatpak_portal_camera", {"app": app}, app,
                       f"the camera portal lets {app} use the camera (the answer the portal's dialog stored as no)",
                       [["flatpak", "permission-set", "devices", "camera", app, "yes"]],
                       f"flatpak permission-set devices camera {app} no", needs_root=False, after=f"restart {app}")


def _install_packages(manager: str, packages: list[str], kit: str = "") -> TypedAction:
    names = [str(name) for name in packages or []]
    if manager != "apt" or not names or not all(PACKAGE.match(name) for name in names):
        raise ActionError("install_packages: apt and valid package names only")
    argv = ["apt-get", "install", *(["--no-download", "-o", f"Dir::Cache::Archives={kit}"] if kit else []), *names]
    return TypedAction("install_packages", {"manager": manager, "packages": names, "kit": kit}, ", ".join(names),
                       f"{', '.join(names)} installed by apt" + (" from the verified offline kit" if kit else ""),
                       [argv], f"sudo apt-get remove {' '.join(name.split('=')[0] for name in names)}",
                       needs_root=True)


# ---- sound (audio.py) ----

def _unmute_output(backend: str = "wpctl") -> TypedAction:
    argv = {"wpctl": ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"],
            "pactl": ["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"],
            "amixer": ["amixer", "-q", "set", "Master", "unmute"]}.get(backend)
    if argv is None:
        raise ActionError(f"unknown volume backend {backend!r}")
    via_args = {"action": "unmute"}
    return TypedAction("unmute_output", {"backend": backend}, "the default output",
                       "the default sound output is unmuted (its volume stays as it is)", [argv],
                       "system_volume mute", needs_root=False, via=f"system_volume {_json(via_args)}",
                       via_args=via_args)


def _set_volume(percent: int, previous: int, backend: str = "wpctl") -> TypedAction:
    percent, previous = _int(percent, "volume"), _int(previous, "volume")
    if not 1 <= percent <= 100 or not 0 <= previous <= 100:
        raise ActionError("volume: 1-100 (never above 100: it distorts and can damage speakers)")
    argv = {"wpctl": ["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", f"{percent / 100:.2f}"],
            "pactl": ["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{percent}%"],
            "amixer": ["amixer", "-q", "set", "Master", f"{percent}%"]}.get(backend)
    if argv is None:
        raise ActionError(f"unknown volume backend {backend!r}")
    via_args = {"action": "set", "value": str(percent)}
    return TypedAction("set_volume", {"percent": percent, "previous": previous, "backend": backend},
                       "the default output", f"the default output's volume goes from {previous}% to {percent}%",
                       [argv], f'system_volume {_json({"action": "set", "value": str(previous)})}', needs_root=False,
                       via=f"system_volume {_json(via_args)}", via_args=via_args)


def _set_default_sink(sink: str, previous: str, backend: str = "pactl", label: str = "",
                      previous_label: str = "") -> TypedAction:
    for value in (sink, previous):
        if not SINK.match(str(value or "")):
            raise ActionError(f"invalid sink {str(value)[:60]!r}")
    if backend not in ("pactl", "wpctl") or backend == "wpctl" and not (str(sink).isdigit()
                                                                        and str(previous).isdigit()):
        raise ActionError("set_default_sink: pactl with sink names, or wpctl with node ids")
    verb = ["pactl", "set-default-sink"] if backend == "pactl" else ["wpctl", "set-default"]
    return TypedAction("set_default_sink", {"sink": sink, "previous": previous, "backend": backend},
                       label or sink, f"the sound goes to {label or sink} instead of {previous_label or previous}",
                       [[*verb, str(sink)]], " ".join([*verb, str(previous)]), needs_root=False,
                       after="restart the app if it keeps playing to the old output",
                       **_via({"action": "audio_output", "name": str(sink)}))


def _alsa_unmute(card: int, control: str) -> TypedAction:
    card = _int(card, "card")
    if not 0 <= card <= 63 or not CONTROL.match(str(control or "")):
        raise ActionError(f"invalid ALSA card {card} or control {str(control)[:40]!r}")
    return TypedAction("alsa_unmute", {"card": card, "control": control}, f"card {card} {control}",
                       f"the {control} switch of sound card {card} is turned on (the driver's own mixer, below the "
                       "sound server)", [["amixer", "-c", str(card), "-q", "sset", control, "unmute"]],
                       f"amixer -c {card} -q sset {commands.display([control])} mute", needs_root=False,
                       **_via({"action": "alsa_unmute", "name": control}))


# ---- services (service.py) ----

def _service_kind(kind: str, verb: str, name: str, scope: str, effect: str, undo: str) -> TypedAction:
    if not SERVICE.match(str(name or "")) or scope not in ("system", "user"):
        raise ActionError(f"invalid service {str(name)[:60]!r} or scope {scope!r}")
    user = scope == "user"
    argv = [["systemctl", *(["--user"] if user else []), verb, name]]
    fix = {"restart_service": "restart_service", "stop_service": "stop_service", "reset_and_restart": "reset_service",
           "unmask_service": "unmask_service"}.get(kind, "")
    via_args = {"action": fix, "name": name, "scope": scope} if fix and (user or kind in ROOT_BY_OWNER) else {}
    return TypedAction(kind, {"name": name, "scope": scope}, f"{name} ({scope})", effect, argv,
                       undo if not user else undo.replace("sudo systemctl", "systemctl --user"), needs_root=not user,
                       **_via(via_args))


def _restart_service(name: str, scope: str = "system") -> TypedAction:
    return _service_kind("restart_service", "restart", name, scope, f"the {name} service is restarted",
                         "nothing to undo (the service was restarted)")


def _stop_service(name: str, scope: str = "system", why: str = "") -> TypedAction:
    return _service_kind("stop_service", "stop", name, scope, f"the {name} service is stopped" + (f" ({why})" if
                         why else ""), f"sudo systemctl start {name}")


def _reset_and_restart(name: str, scope: str = "system") -> TypedAction:
    action = _service_kind("reset_and_restart", "reset-failed", name, scope,
                           f"systemd forgets {name}'s failed starts (its start limit) and starts it again",
                           "nothing to undo")
    prefix = ["systemctl", *(["--user"] if scope == "user" else [])]
    action.argv = [[*prefix, "reset-failed", name], [*prefix, "restart", name]]
    return action


def _unmask_service(name: str, scope: str = "system") -> TypedAction:
    return _service_kind("unmask_service", "unmask", name, scope, f"{name} is unmasked: it may be started again",
                         f"sudo systemctl mask {name}")


def _daemon_reload(scope: str = "system", name: str = "") -> TypedAction:
    if scope not in ("system", "user") or not SERVICE.match(str(name or "")):
        raise ActionError(f"invalid scope {scope!r} or unit {str(name)[:60]!r}")
    user = scope == "user"
    return TypedAction("daemon_reload", {"scope": scope, "name": name}, f"systemd ({scope})",
                       f"systemd reads the changed unit files again ({name} needs it)",
                       [["systemctl", *(["--user"] if user else []), "daemon-reload"]], "nothing to undo",
                       needs_root=not user, **_via({"action": "daemon_reload", "name": name, "scope": scope}))


def _reinstall_package(package: str) -> TypedAction:
    if not PACKAGE.match(str(package or "")) or "=" in str(package):
        raise ActionError(f"invalid package name {str(package)[:60]!r}")
    return TypedAction("reinstall_package", {"package": package}, package,
                       f"{package} is installed again (its missing files come back; the configuration is kept)",
                       [["apt-get", "install", "--reinstall", package]], "nothing to undo (the same version)",
                       needs_root=True, after="offline: only from the apt cache or a verified offline kit")


# ---- disk space (disk.py): system caches only, never a user file ----

def _clean_package_cache(manager: str = "apt") -> TypedAction:
    if manager != "apt":
        raise ActionError("clean_package_cache: apt only")
    return TypedAction("clean_package_cache", {"manager": manager}, "/var/cache/apt/archives",
                       "the downloaded .deb files of apt's cache are deleted (no installed program changes)",
                       [["apt-get", "clean"]], "not reversible: apt downloads them again when needed (offline: the "
                       "technician's kit is kept apart and is not touched)", needs_root=True,
                       **_via({"action": "clean_package_cache", "manager": "apt"}))


def _vacuum_journal(size: str) -> TypedAction:
    match = SIZE.match(str(size or "").upper())
    if not match or (int(match.group(1)) * (1024 if match.group(2) == "G" else 1)) < 50:
        raise ActionError("vacuum_journal: a size like 500M or 1G, at least 50M")
    size = str(size).upper()
    return TypedAction("vacuum_journal", {"size": size}, "the system journal",
                       f"the oldest archived journal files are deleted until the journal takes at most {size}",
                       [["journalctl", f"--vacuum-size={size}"]], "not reversible: the old log entries are gone "
                       "(system logs, not user files)", needs_root=True,
                       **_via({"action": "vacuum_journal", "size": size}))


def _autoremove_packages(packages: list[str]) -> TypedAction:
    names = [str(name) for name in packages or []]
    if not names or not all(PACKAGE.match(name) and "=" not in name for name in names):
        raise ActionError("autoremove_packages: the package names apt's simulation listed")
    return TypedAction("autoremove_packages", {"packages": names}, ", ".join(names[:8]),
                       f"apt removes {len(names)} packages nothing needs any more (old kernels included) and their "
                       "system configuration: " + ", ".join(names[:8]) + ("…" if len(names) > 8 else ""),
                       [["apt-get", "autoremove", "--purge", "-y"]], f"sudo apt-get install {' '.join(names[:12])}",
                       needs_root=True, **_via({"action": "autoremove_packages", "manager": "apt"}))


def _remove_snap_revision(snap: str, revision: str) -> TypedAction:
    if not SNAP.match(str(snap or "")) or not str(revision).isdigit():
        raise ActionError(f"invalid snap {str(snap)[:40]!r} or revision {str(revision)[:12]!r}")
    return TypedAction("remove_snap_revision", {"snap": snap, "revision": str(revision)}, f"{snap} rev {revision}",
                       f"the disabled revision {revision} of {snap} is removed (the current one stays)",
                       [["snap", "remove", snap, f"--revision={revision}"]],
                       "not reversible (an older, disabled revision)", needs_root=True,
                       **_via({"action": "remove_package", "manager": "snap", "package": snap,
                               "revision": str(revision)}))


# ---- Wi-Fi and Bluetooth (radio.py) ----

def _rfkill_unblock(radio: str, needs_root: bool = False) -> TypedAction:
    if radio not in RADIO:
        raise ActionError(f"invalid radio {radio!r} (wifi or bluetooth)")
    return TypedAction("rfkill_unblock", {"radio": radio}, radio,
                       f"the {radio} radio's software switch (rfkill) is turned on",
                       [["rfkill", "unblock", radio]], f"{'sudo ' if needs_root else ''}rfkill block {radio}",
                       needs_root=bool(needs_root),
                       **_via({"action": "rfkill_unblock", "name": "wifi" if radio == "wlan" else radio}))


def _wifi_radio_on() -> TypedAction:
    return TypedAction("wifi_radio_on", {}, "Wi-Fi", "NetworkManager turns the Wi-Fi radio on",
                       [["nmcli", "radio", "wifi", "on"]], "nmcli radio wifi off", needs_root=False,
                       **_via({"action": "radio_on", "name": "wifi"}))


def _bluetooth_power_on() -> TypedAction:
    return TypedAction("bluetooth_power_on", {}, "the Bluetooth adapter", "the Bluetooth adapter is powered on",
                       [["bluetoothctl", "power", "on"]], "bluetoothctl power off", needs_root=False,
                       **_via({"action": "radio_on", "name": "bluetooth"}))


KINDS = {"end_process": _end_process, "restart_user_service": _restart_user_service,
         "load_kernel_module": _load_kernel_module, "add_user_to_group": _add_user_to_group,
         "snap_connect": _snap_connect, "flatpak_device_access": _flatpak_device_access,
         "flatpak_portal_camera": _flatpak_portal_camera, "install_packages": _install_packages,
         "unmute_output": _unmute_output, "set_volume": _set_volume, "set_default_sink": _set_default_sink,
         "alsa_unmute": _alsa_unmute, "restart_service": _restart_service, "stop_service": _stop_service,
         "reset_and_restart": _reset_and_restart, "unmask_service": _unmask_service, "daemon_reload": _daemon_reload,
         "reinstall_package": _reinstall_package, "clean_package_cache": _clean_package_cache,
         "vacuum_journal": _vacuum_journal, "autoremove_packages": _autoremove_packages,
         "remove_snap_revision": _remove_snap_revision, "rfkill_unblock": _rfkill_unblock,
         "wifi_radio_on": _wifi_radio_on, "bluetooth_power_on": _bluetooth_power_on}


def build(kind: str, **params) -> TypedAction:
    """One typed action of the closed catalogue (ActionError for an unknown kind or an invalid parameter)."""
    builder = KINDS.get(kind)
    if builder is None:
        raise ActionError(f"unknown action kind {kind!r}; the kinds: {', '.join(KINDS)}")
    try:
        return builder(**params)
    except TypeError as exc:
        raise ActionError(f"{kind}: {exc}") from None


def matches(action: dict, sys_fix_arguments: dict) -> bool:
    """A sys_fix call is the one this proposed action runs through."""
    wanted = action.get("via_args") or {}
    return bool(wanted) and all(sys_fix_arguments.get(key) == value for key, value in wanted.items())


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _int(value, what: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ActionError(f"invalid {what} {str(value)[:20]!r}") from None


def _flatpak(app: str) -> None:
    if not FLATPAK_APP.match(str(app or "")):
        raise ActionError(f"invalid flatpak application id {str(app)[:60]!r}")


def _via(arguments: dict) -> dict:
    """The TypedAction fields of the sys_fix call that runs it ({} = none)."""
    return {"via": f"sys_fix {_json(arguments)}" if arguments else "", "via_args": dict(arguments)}


def _json(arguments: dict) -> str:
    import json

    return json.dumps(arguments, ensure_ascii=False)
