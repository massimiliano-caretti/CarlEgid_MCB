"""
The webcam case, part 2: the rules. From the observations (webcam.py) to the likely causes, each with a score, the
evidence for and against it, the single check that tells it apart and, when there is one, the typed fix
(actions.py). Fixed, verifiable rules: the model explains them, it never decides them.

  other_host        the app (a browser) runs on another machine: no check here speaks for its camera
  not_enumerated    no USB video device, no IPU, no node: cable / port / privacy switch / BIOS, the kernel log's
                    USB errors when readable
  driver_not_bound  a USB video interface without uvcvideo bound (module not loaded / refused)
  mipi_pipeline     an Intel IPU camera: needs a libcamera / HAL pipeline, not a plain /dev/video node
  metadata_node     a node with metadata only (a UVC 1.5 camera's second node gives no picture)
  permission        a capture node this user may not open (group, ACL of a session that is not the seat's)
  busy              another program holds the camera (seen in /proc, or the capture refused with "busy")
  snap_interface    the app is a snap whose camera interface is not connected
  flatpak_access    the app is a flatpak without device access / with the camera portal's "no"
  session_manager   wireplumber not running on a Wayland desktop (PipeWire / portal camera apps)
  secure_boot       an out-of-tree camera module refused by module signature checks (only with that evidence)
  app_side          the camera works on this computer: the app's own setting or the browser's site permission

verify() repeats the check that failed first and the capture: "resolved and verified" only when both pass.
"""

from __future__ import annotations

from engine.domains.computing.sysadmin.technician import actions, probes
from engine.domains.computing.sysadmin.technician.evidence import (
    ABSENT, CONFIRMED, DENIED, DIAGNOSED, NO_FAULT, NOT_RESOLVED, RESOLVED, WAITING, Case, Hypothesis)
from engine.domains.computing.sysadmin.technician.webcam import Observations

MIPI_PACKAGES = ("libcamera-tools", "gstreamer1.0-libcamera", "pipewire-libcamera")
DECISIVE = 40                                   # a cause below this score is listed, never acted on
# the check a cause rests on: the verification repeats it
FAILED_CHECK = {"not_enumerated": "usb", "driver_not_bound": "nodes", "mipi_pipeline": "nodes",
                "permission": "access", "busy": "holders", "snap_interface": "snap_camera",
                "flatpak_access": "flatpak_camera", "session_manager": "wireplumber", "app_side": "capture"}


def diagnose(case: Case, seen: Observations) -> None:
    """Ranks the causes, picks the outcome and the next step."""
    host = case.target
    hypotheses = [rule(case, seen, host) for rule in RULES]
    case.hypotheses = [item for item in hypotheses if item is not None]
    case.rank()
    top = case.top
    capture_ok = case.state_of("capture") == CONFIRMED
    if top is None or top.score < DECISIVE:
        case.outcome = NO_FAULT if capture_ok else DIAGNOSED
        case.next_step = ("the camera works on this computer (frames captured): check the app's own camera choice "
                          "and permission" if capture_ok else
                          "no cause stands out: let CarlEgid run the minimal capture (it asks your consent) or name "
                          "the app that does not see the camera")
        return
    case.next_step = _next_step(top)
    case.data["failed_check"] = FAILED_CHECK.get(top.cause, "")


def _next_step(top: Hypothesis) -> str:
    action = top.action
    if not action:
        return f"{top.title}: {top.tells_apart}" if top.tells_apart else top.title
    if action.get("needs_root"):
        return (f"{top.title}. The fix needs administrator rights, so CarlEgid does not run it: give the owner "
                f"`{action['command']}` (why: {action['effect']}; undo: {action['undo']})"
                + (f"; after it: {action['after']}" if action.get("after") else "")
                + "; then ask for the check again")
    if action.get("via"):
        return (f"{top.title}. Explain the fix in one sentence, then call {action['via']}: it runs `{action['command']}`"
                f" only after the owner confirms in its dialog (undo: {action['undo']}); then run the check again")
    return (f"{top.title}. The owner runs `{action['command']}` himself (no administrator rights; no typed fix of "
            f"CarlEgid runs it yet; undo: {action['undo']})" + (f"; after it: {action['after']}"
                                                              if action.get("after") else ""))


# --------------------------------------------------------------------------- #
# The rules (each returns a Hypothesis or None)
# --------------------------------------------------------------------------- #

def _other_host(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    nothing_here = not (seen.enumerated or seen.ipu or seen.nodes)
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
        evidence.append("no camera of any kind is visible on this machine")
    return Hypothesis("other_host", "the camera is on the machine where the app or browser runs, not on the engine's "
                      "machine", score, evidence, tells_apart="on the browser's machine: open about:support / "
                      "chrome://media-internals, or run `ls /dev/video*` there; the engine's checks cannot see it")


def _not_enumerated(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    if seen.enumerated or seen.ipu or seen.nodes:
        return None
    usb_errors = seen.kernel.get("usb_error", [])
    evidence = ["no USB video interface in /sys/bus/usb/devices and no camera named by lsusb", "no /dev/video node"]
    evidence += [f"kernel: {line}" for line in usb_errors[:3]]
    against = ["the kernel log was not readable (no adm / systemd-journal group)"] if case.state_of("kernel") == DENIED \
        else []
    if host.get("server") or host.get("remote_session") or host.get("container"):
        against.append("this machine is not a local desktop: the camera is more likely on the app's machine")
    score = 80 if usb_errors else 45 if against and not usb_errors else 65
    return Hypothesis("not_enumerated", "the camera is not seen on the USB bus at all (cable, port, privacy switch, "
                      "BIOS setting or a failing device)", score, evidence, against,
                      tells_apart="check the camera's privacy switch / Fn key and the BIOS camera setting, plug it into "
                      "another port (an external camera), then ask for the check again: a new USB device must appear")


def _driver_not_bound(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    unbound = [item for item in seen.usb if item["driver"] != "uvcvideo"]
    if not seen.usb or not unbound or seen.capture_nodes:
        return None
    loaded = seen.modules.get("uvcvideo", False)
    evidence = [f"{item['name']} [{item['id']}]: video interface {item['interface']} with driver "
                f"{item['driver'] or 'NONE'}" for item in unbound]
    evidence.append("uvcvideo is " + ("loaded but not bound to it" if loaded else "NOT loaded"))
    evidence += [f"kernel: {line}" for line in seen.kernel.get("uvc_error", [])[:3]]
    action = None if loaded else actions.build("load_kernel_module", module="uvcvideo").to_dict()
    return Hypothesis("driver_not_bound", "the camera is on the USB bus but its UVC driver is not bound", 80 if not loaded
                      else 65, evidence, tells_apart="after loading uvcvideo a /dev/video node appears and the kernel "
                      "log says 'Found UVC'", action=action)


def _mipi(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    if not seen.ipu or any(item["driver"] == "uvcvideo" for item in seen.usb):
        return None
    ipu_nodes = [n for n in seen.nodes if "ipu" in (n.get("name", "") + n.get("driver", "")).lower()]
    evidence = [f"{item['name']} (driver {item['driver'] or 'NONE'})" for item in seen.ipu]
    if ipu_nodes:
        evidence.append(f"{len(ipu_nodes)} raw IPU nodes (not a picture an app can open directly)")
    evidence += [f"kernel: {line}" for line in (seen.kernel.get("ipu", []) + seen.kernel.get("firmware", []))[:3]]
    available = apt_candidates(MIPI_PACKAGES) if host.get("distro") in ("ubuntu", "debian") else []
    action = actions.build("install_packages", manager="apt", packages=available).to_dict() if available else None
    against = [] if available else ["no libcamera package of this release found in the local apt index"]
    return Hypothesis("mipi_pipeline", "a MIPI camera behind the Intel IPU: apps need the libcamera / camera HAL "
                      "pipeline (PipeWire), not a plain /dev/video node", 85 if ipu_nodes or not seen.nodes else 70,
                      evidence, against, tells_apart="`cam -l` (libcamera-tools) lists the sensor; the IPU driver "
                      "bound in lspci -k", action=action)


def _metadata(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    meta = seen.meta_nodes
    if not meta:
        return None
    named = [n["node"] for n in meta if n["node"] in case.data.get("request", "")]
    pictures = ", ".join(n["node"] for n in seen.capture_nodes) or "none"
    return Hypothesis("metadata_node", "the app opens a metadata-only node, which carries no picture",
                      70 if named else 15, [f"{n['node']}: Metadata Capture only" for n in meta]
                      + [f"the picture is on: {pictures}"], tells_apart=f"choose {pictures} in the app's camera list")


def _permission(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    closed = [n for n in seen.capture_nodes or seen.nodes if n.get("exists") and n.get("access") is False]
    if not closed:
        return None
    node = closed[0]
    group, user = node.get("group", "video"), seen.user.get("name", "")
    listed, now = group in seen.user.get("listed", []), group in seen.user.get("groups", [])
    evidence = [f"{node['node']} {node.get('mode', '?')} group {group}: this user may not open it",
                f"{user} groups now: {', '.join(seen.user.get('groups', [])) or '?'}"]
    if listed and not now:
        evidence.append(f"{user} is in {group} in the group database but not in this session: it applies after a "
                        "new login")
        return Hypothesis("permission", "the camera node is closed to this user (group membership not active yet)",
                          80, evidence, tells_apart="log out and in again (or reboot), restart CarlEgid, then ask "
                          "for the check again")
    if host.get("remote_session") or host.get("server"):
        evidence.append("not a local desktop seat: the automatic camera access of the seat's user does not apply")
    try:
        action = actions.build("add_user_to_group", user=user, group=group).to_dict()
    except actions.ActionError:
        action = None
    return Hypothesis("permission", "the camera node is closed to this user", 80, evidence,
                      tells_apart=f"`id` lists {group} after a new login and {node['node']} opens", action=action)


def _busy(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    from engine.domains.computing.sysadmin.fixes import carlegid_pids

    ours = carlegid_pids()
    holders = [h for h in seen.holders if h.pid not in ours]
    refused_busy = bool(seen.capture.get("busy"))
    if not holders and not refused_busy:
        return None
    evidence = [f"{h.name} (pid {h.pid}) has {h.node} open" + ("" if h.own else " (another user's)")
                for h in holders]
    if refused_busy:
        evidence.append(f"the minimal capture from {seen.capture.get('node')} was refused: device busy")
    action = None
    if holders:
        first = holders[0]
        action = actions.build("end_process", pid=first.pid, name=first.name, own=first.own).to_dict()
    tells = "close that program and ask for the check again" if holders else \
        "the holder is not visible without rights: the owner can run `sudo fuser -v /dev/video*` to see it"
    return Hypothesis("busy", "another program is using the camera", 95 if holders and refused_busy else 80,
                      evidence, tells_apart=tells, action=action)


def _snap(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    app = seen.app
    if app.get("kind") != "snap" or app.get("camera"):
        return None
    return Hypothesis("snap_interface", f"{app['id']} is a snap whose camera interface is not connected", 85,
                      [f"snap connections {app['id']}: camera not connected"],
                      tells_apart=f"`snap connections {app['id']}` shows camera connected",
                      action=actions.build("snap_connect", snap=app["id"]).to_dict())


def _flatpak(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    app = seen.app
    if app.get("kind") != "flatpak" or "all" in str(app.get("devices", "")).split(";") \
            or app.get("portal") == "yes":
        return None
    if app.get("portal") == "no":
        action = actions.build("flatpak_portal_camera", app=app["id"]).to_dict()
        why = "the camera portal stored 'no' for it"
    else:
        action = actions.build("flatpak_device_access", app=app["id"]).to_dict()
        why = "it has no device access (devices=all missing)"
    return Hypothesis("flatpak_access", f"{app['id']} is a flatpak that may not use the camera: {why}", 75,
                      [f"flatpak devices={app.get('devices') or '(none)'}, portal={app.get('portal') or '(not asked)'}"],
                      tells_apart=f"`flatpak info --show-permissions {app['id']}`", action=action)


def _session_manager(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    if host.get("session") != "wayland" or seen.wireplumber in ("", "active"):
        return None
    portal_app = seen.app.get("kind") == "flatpak" or seen.app.get("browser")
    return Hypothesis("session_manager", "the PipeWire session manager is not running (camera apps that go through "
                      "PipeWire or the portal see no camera)", 60 if portal_app else 45,
                      [f"systemctl --user is-active wireplumber: {seen.wireplumber}"],
                      tells_apart="wireplumber active and the app lists the camera",
                      action=actions.build("restart_user_service", name="wireplumber").to_dict())


def _secure_boot(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    lines = seen.kernel.get("signature", [])
    if not lines:
        return None
    state = probes.run(["mokutil", "--sb-state"], timeout=5)
    evidence = [f"kernel: {line}" for line in lines[:3]] + ([f"mokutil: {state.stdout.strip()}"] if state.ok else [])
    return Hypothesis("secure_boot", "an out-of-tree camera module is refused by Secure Boot's module signature check",
                      60, evidence, tells_apart="`mokutil --sb-state` and the DKMS key enrolled (mokutil "
                      "--list-enrolled); the owner enrols it at the next boot (MOK manager)")


def _app_side(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    if case.state_of("capture") != CONFIRMED:
        return None
    if seen.app.get("browser"):
        tells = ("in the browser: the camera icon in the address bar (or Settings > Privacy > Camera) allows the "
                 "site; if the browser runs on another computer, its camera is that computer's")
    else:
        tells = "the app's own camera setting picks this camera; restart the app after a fix"
    return Hypothesis("app_side", "the camera works on this computer: what is left is the app's setting or permission",
                      55, [check.line() for check in case.checks if check.id == "capture"], tells_apart=tells)


RULES = (_other_host, _not_enumerated, _driver_not_bound, _mipi, _metadata, _permission, _busy, _snap, _flatpak,
         _session_manager, _secure_boot, _app_side)


# --------------------------------------------------------------------------- #
# Package names of the exact release, and the verification
# --------------------------------------------------------------------------- #

def apt_candidates(names: tuple[str, ...]) -> list[str]:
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


def verify(case: Case, earlier: dict) -> None:
    """After a fix: the check that failed first and the capture, run again; the outcome says what they show."""
    failed = str(earlier.get("failed_check") or "")
    cause = str(earlier.get("cause") or "")
    still = any(item.cause == cause and item.score >= DECISIVE for item in case.hypotheses)
    if failed == "access":
        opened = [c.state for c in case.checks if c.id.startswith("access:")]
        now = (DENIED if DENIED in opened else CONFIRMED) if opened else ""
    else:
        now = case.state_of(failed) if failed else ""
    capture = case.state_of("capture")
    case.verification = [f"the cause found first ({cause or '?'}) is " + ("STILL present" if still else "gone"),
                         f"the check that failed first ({failed or '?'}) is now {now or 'not repeated'}",
                         f"minimal capture: {capture or 'not run (needs your consent)'}"]
    if still:
        case.outcome = NOT_RESOLVED
    elif capture == CONFIRMED:
        case.outcome = RESOLVED
        case.next_step = ("resolved and verified on this computer: the camera gives frames; open the app again "
                          "(a browser: reload the page and allow the camera)")
    elif capture in ("", ABSENT):
        case.outcome = WAITING
        case.next_step = "the first failing check passes now; the minimal capture needs your consent to verify"
    else:
        case.outcome = NOT_RESOLVED
