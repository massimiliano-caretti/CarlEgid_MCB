"""
The CLOSED catalogue of typed actions a case may propose. Each kind takes a few validated parameters and gives the
exact command, what it changes, its undo and whether it needs administrator rights. No free text ever becomes a
command: an invalid parameter is an ActionError, and there is no kind that runs an arbitrary command line.

How an action runs:
  via sys_fix     the kinds that need no administrator rights map to an existing sys_fix action (end_process,
                  restart_service scope user): it runs only after the owner's explicit confirmation in sys_fix's
                  dialog, with its preview, audit row and re-check (no new tool, no schema change)
  for the owner   a kind that needs root is NEVER run by CarlEgid: the command is shown for the owner's terminal with
                  why; a kind no typed fix runs yet (the flatpak permissions) is shown the same way, without sudo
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
SERVICE = re.compile(r"^[A-Za-z0-9@_.:\-]{1,120}$")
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

def _end_process(pid: int, name: str, own: bool) -> TypedAction:
    pid = _int(pid, "pid")
    if pid <= 1:
        raise ActionError("pid 0 / 1 is the system itself")
    argv = [["kill", "-TERM", str(pid)]]
    via_args = {"action": "end_process", "pid": pid}
    return TypedAction("end_process", {"pid": pid, "name": name}, f"{name} (pid {pid})",
                       f"{name} (pid {pid}) is asked to close, which frees the camera (unsaved work in it is lost)",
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


def _add_user_to_group(user: str, group: str) -> TypedAction:
    for value, what in ((user, "user"), (group, "group")):
        if not ACCOUNT.match(str(value or "")):
            raise ActionError(f"invalid {what} name {str(value)[:40]!r}")
    return TypedAction("add_user_to_group", {"user": user, "group": group}, f"{user} -> {group}",
                       f"{user} joins the {group} group, which may open the camera's device nodes",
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


KINDS = {"end_process": _end_process, "restart_user_service": _restart_user_service,
         "load_kernel_module": _load_kernel_module, "add_user_to_group": _add_user_to_group,
         "snap_connect": _snap_connect, "flatpak_device_access": _flatpak_device_access,
         "flatpak_portal_camera": _flatpak_portal_camera, "install_packages": _install_packages}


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


def _json(arguments: dict) -> str:
    import json

    return json.dumps(arguments, ensure_ascii=False)
