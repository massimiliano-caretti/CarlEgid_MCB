"""
The webcam case, part 1: the observations ("the webcam is connected but the app does not see it"). Every fact comes
from a read-only probe of the engine's machine and becomes a check of the case with one of the five states.

  usb        USB enumeration: interfaces of class 0e (video) in /sys/bus/usb/devices, their device's id and name,
             the driver bound to the interface; lsusb for the names (usbutils)
  ipu        a MIPI camera behind an Intel IPU (lspci -nnk): such a camera needs a libcamera / HAL pipeline, not uvc
  nodes      /sys/class/video4linux: each /dev/videoN, its driver, its device caps (v4l2-ctl --info, v4l-utils):
             video capture or metadata only; the node's mode, group and whether this user may open it
  modules    uvcvideo and the IPU modules loaded (/sys/module)
  kernel     the kernel log of this boot (journalctl -k, else dmesg) filtered to USB / UVC / IPU / firmware /
             module-signature lines; a refusal is DENIED evidence, never a guess
  holders    the processes that have a capture node open (/proc/<pid>/fd; other users' processes are not visible)
  app        the app the owner named: a snap (its camera interface), a flatpak (device access, the camera portal),
             a browser (its site permission is the owner's check)
  session    the PipeWire session manager (wireplumber) on a Wayland desktop
  capture    a minimal capture (5 frames to /dev/null: nothing is kept) ONLY with the owner's consent

The rules that rank the causes are in webcam_rules.py.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from engine.domains.computing.sysadmin.redact import redact_text
from engine.domains.computing.sysadmin.technician import probes
from engine.domains.computing.sysadmin.technician.evidence import (
    ABSENT, CONFIRMED, DENIED, INCONCLUSIVE, TOOL_MISSING, Case)

VIDEO_CLASS = "0e"
CAMERA_WORDS = re.compile(r"camera|webcam|\buvc\b|imaging|hd ?cam|facetime|integrated (?:rgb|ir|c\b)", re.I)
IPU = re.compile(r"\bIPU\s?[4-7]\b|image processing unit|imaging unit|\bipu[4-7]|intel[-_ ]ipu", re.I)
NODE = re.compile(r"^/dev/video\d{1,3}$")
KERNEL_LINES = {
    "usb_error": re.compile(r"device descriptor read|not accepting address|unable to enumerate|can't set config|"
                            r"string descriptor 0 read error|over-current|error -71\b|error -110\b", re.I),
    "uvc_found": re.compile(r"Found UVC \d|uvcvideo .*: Found", re.I),
    "uvc_error": re.compile(r"uvcvideo.*(?:fail|error|unable|not supported)", re.I),
    "firmware": re.compile(r"Direct firmware load for \S+ failed|firmware: failed to load", re.I),
    "signature": re.compile(r"module verification failed|Lockdown:.*unsigned module|Key was rejected by service|"
                            r"Loading of unsigned module", re.I),
    "ipu": re.compile(r"intel[-_]ipu\d.*(?:error|fail|firmware)|\bipu\d.*(?:error|fail)", re.I),
}
MAX_KERNEL_LINES = 20
# The apps a request names -> (snap name, flatpak id, a browser?)
APPS = {
    "firefox": ("firefox", "org.mozilla.firefox", True), "chrome": ("chromium", "com.google.Chrome", True),
    "chromium": ("chromium", "org.chromium.Chromium", True), "brave": ("brave", "com.brave.Browser", True),
    "edge": ("", "com.microsoft.Edge", True), "browser": ("", "", True), "zoom": ("zoom-client", "us.zoom.Zoom", False),
    "teams": ("teams-for-linux", "com.github.IsmaelMartinez.teams_for_linux", False),
    "skype": ("skype", "com.skype.Client", False), "discord": ("discord", "com.discordapp.Discord", False),
    "slack": ("slack", "com.slack.Slack", False), "obs": ("obs-studio", "com.obsproject.Studio", False),
    "cheese": ("cheese", "org.gnome.Cheese", False), "snapshot": ("", "org.gnome.Snapshot", False),
    "telegram": ("telegram-desktop", "org.telegram.desktop", False), "webex": ("webex", "", False),
}
APP_WORDS = re.compile(r"\b(" + "|".join(sorted(APPS, key=len, reverse=True)) + r"|navigatore|browser)\b", re.I)
MODULES = ("uvcvideo", "intel_ipu6", "intel_ipu6_isys", "intel_ipu7", "ipu_bridge")


@dataclass
class Observations:
    usb: list[dict] = field(default_factory=list)          # video interfaces: id, name, driver, interface
    usb_named: list[str] = field(default_factory=list)     # lsusb rows whose name says camera
    ipu: list[dict] = field(default_factory=list)
    nodes: list[dict] = field(default_factory=list)
    modules: dict[str, bool] = field(default_factory=dict)
    kernel: dict[str, list[str]] = field(default_factory=dict)
    holders: list = field(default_factory=list)            # probes.Holder
    holders_hidden: bool = False
    user: dict = field(default_factory=dict)
    app: dict = field(default_factory=dict)
    wireplumber: str = ""
    capture: dict = field(default_factory=dict)            # node, state, detail

    @property
    def capture_nodes(self) -> list[dict]:
        return [node for node in self.nodes if node.get("capture")]

    @property
    def meta_nodes(self) -> list[dict]:
        return [node for node in self.nodes if node.get("meta") and not node.get("capture")]

    @property
    def enumerated(self) -> bool:
        return bool(self.usb or self.usb_named)


# --------------------------------------------------------------------------- #
# Parsers (pure: tested on recorded outputs)
# --------------------------------------------------------------------------- #

def parse_v4l2_info(text: str) -> dict:
    """v4l2-ctl --info: driver, card, bus and the DEVICE caps (the node's own, not the whole device's)."""
    info: dict = {"caps": []}
    in_device_caps = False
    for line in text.splitlines():
        stripped = line.strip()
        if line.startswith("\t\t") and stripped:            # a capability under the key above it
            if in_device_caps:
                info["caps"].append(stripped)
            continue
        in_device_caps = stripped.startswith("Device Caps")
        key, sep, value = stripped.partition(":")
        if sep and key.strip() in ("Driver name", "Card type", "Bus info"):
            info[key.strip().split()[0].lower()] = value.strip()
    return info


def parse_snap_connections(text: str) -> dict[str, str]:
    """snap connections <snap>: interface -> slot ("-" = not connected)."""
    found = {}
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 3:
            found.setdefault(parts[0], parts[2])
    return found


def parse_flatpak_devices(text: str, app: str) -> str:
    """flatpak permissions devices: the camera answer stored for this app ("" = none stored)."""
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0] == "devices" and parts[1] == "camera" and parts[2] == app:
            return parts[3]
    return ""


def kernel_findings(text: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for line in text.splitlines():
        for kind, pattern in KERNEL_LINES.items():
            if pattern.search(line) and len(found.setdefault(kind, [])) < MAX_KERNEL_LINES:
                found[kind].append(redact_text(" ".join(line.split()))[:300])
    return found


def named_app(text: str) -> str:
    match = APP_WORDS.search(text or "")
    if not match:
        return ""
    word = match.group(1).lower()
    return "browser" if word == "navigatore" else word


# --------------------------------------------------------------------------- #
# Collection
# --------------------------------------------------------------------------- #

def collect(case: Case, fs: probes.Fs, request: str = "") -> Observations:
    """Every read-only probe of the webcam case (no capture: that needs the owner's consent, see capture())."""
    from concurrent.futures import ThreadPoolExecutor

    seen = Observations()
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="technician-kernel-log") as pool:
        kernel_log = pool.submit(_read_kernel_log)        # the slow read (seconds on a long boot), beside the rest
        _collect_devices(case, fs, seen, request)
        _kernel(case, seen, *kernel_log.result())
    return seen


def _collect_devices(case: Case, fs: probes.Fs, seen: Observations, request: str) -> None:
    _usb(case, fs, seen)
    _ipu(case, seen)
    _nodes(case, fs, seen)
    seen.modules = {name: fs.exists(f"/sys/module/{name}") for name in MODULES}
    loaded = [name for name, on in seen.modules.items() if on]
    case.check("modules", "camera kernel modules loaded", CONFIRMED if loaded else ABSENT,
               ", ".join(loaded) or "none of " + ", ".join(MODULES), "/sys/module")
    _holders(case, fs, seen)
    seen.user = fs.user()
    app = named_app(request)
    if app:
        _app(case, app, seen)
    if case.target.get("session") == "wayland":
        result = probes.run(["systemctl", "--user", "is-active", "wireplumber"], timeout=5)
        seen.wireplumber = result.stdout.strip() if result.stdout.strip() else ""
        if seen.wireplumber:
            case.check("wireplumber", "PipeWire session manager (wireplumber)",
                       CONFIRMED if seen.wireplumber == "active" else ABSENT, seen.wireplumber, result.display)


def _usb(case: Case, fs: probes.Fs, seen: Observations) -> None:
    for entry in fs.listdir("/sys/bus/usb/devices"):
        if ":" not in entry or fs.read(f"/sys/bus/usb/devices/{entry}/bInterfaceClass").lower() != VIDEO_CLASS:
            continue
        device = entry.split(":")[0]
        base = f"/sys/bus/usb/devices/{device}"
        name = " ".join(filter(None, (fs.read(f"{base}/manufacturer"), fs.read(f"{base}/product")))) or "USB video"
        usb_id = f"{fs.read(f'{base}/idVendor')}:{fs.read(f'{base}/idProduct')}"
        if any(item["device"] == device for item in seen.usb):
            continue
        seen.usb.append({"device": device, "interface": entry, "id": usb_id, "name": name,
                         "driver": fs.link_name(f"/sys/bus/usb/devices/{entry}/driver")})
    result = probes.run(["lsusb"], timeout=10)
    if result.ok:
        seen.usb_named = [line.split(" ", 5)[-1] for line in result.stdout.splitlines()
                          if CAMERA_WORDS.search(line.split("ID ", 1)[-1])]
    detail = "; ".join(f"{item['name']} [{item['id']}] interface {item['interface']} driver "
                       f"{item['driver'] or 'NONE'}" for item in seen.usb)
    if not detail and seen.usb_named:
        detail = "lsusb names a camera (no video-class interface): " + "; ".join(seen.usb_named)
    case.check("usb", "USB camera enumerated", CONFIRMED if seen.enumerated else ABSENT,
               detail or "no USB video interface, no camera in lsusb",
               "/sys/bus/usb/devices/*/bInterfaceClass; " + result.display)
    if result.missing:
        case.limit("lsusb is not installed (package usbutils): names read from /sys only")


def _ipu(case: Case, seen: Observations) -> None:
    result = probes.run(["lspci", "-nnk"], timeout=10)
    if result.missing:
        case.check("ipu", "MIPI camera behind an Intel IPU", TOOL_MISSING, "lspci (package pciutils)", result.display)
        return
    from engine.domains.computing.sysadmin.hardware import parse_lspci_k

    for device in parse_lspci_k(result.stdout):
        if IPU.search(device["name"]) or any(IPU.search(module) for module in device["modules"]):
            seen.ipu.append({"slot": device["slot"], "name": device["name"], "driver": device["driver"]})
    case.check("ipu", "MIPI camera behind an Intel IPU", CONFIRMED if seen.ipu else ABSENT,
               "; ".join(f"{d['name']} driver {d['driver'] or 'NONE'}" for d in seen.ipu) or "no IPU", result.display)


def _nodes(case: Case, fs: probes.Fs, seen: Observations) -> None:
    names = [n for n in fs.listdir("/sys/class/video4linux") if re.fullmatch(r"video\d{1,3}", n)]
    tool = probes.run(["v4l2-ctl", "--version"], timeout=5)
    for name in sorted(names, key=lambda n: int(n[5:])):
        base = f"/sys/class/video4linux/{name}"
        node = {"node": f"/dev/{name}", "name": fs.read(f"{base}/name"), "driver": fs.link_name(f"{base}/device/driver"),
                "device": fs.resolve(f"{base}/device"), **fs.node(f"/dev/{name}")}
        caps: list[str] = []
        if not tool.missing:
            info = probes.run(["v4l2-ctl", "-d", node["node"], "--info"], timeout=5)
            caps = parse_v4l2_info(info.stdout)["caps"] if info.ok else []
            node["source"] = info.display
        if not caps and node.get("access"):
            caps = fs.querycap(node["node"])
        node["caps"] = caps
        node["capture"] = any(c in ("Video Capture", "Video Capture Multiplanar") for c in caps)
        node["meta"] = "Metadata Capture" in caps
        node["known"] = bool(caps)
        seen.nodes.append(node)
    if tool.missing:
        case.limit("v4l2-ctl is not installed (package v4l-utils): capture / metadata told apart only where the "
                   "node could be opened")
    if not names:
        case.check("nodes", "V4L2 video nodes", ABSENT, "no /sys/class/video4linux/video* (no /dev/video*)",
                   "/sys/class/video4linux")
        return
    lines = [f"{n['node']} '{n['name']}' driver {n['driver'] or '?'}: " + (
        "video capture" if n["capture"] else "metadata only" if n["meta"] else "caps unknown" if not n["known"]
        else "no capture") for n in seen.nodes]
    case.check("nodes", "V4L2 video nodes", CONFIRMED, "; ".join(lines),
               "/sys/class/video4linux; " + ("v4l2-ctl --info" if not tool.missing else "VIDIOC_QUERYCAP"))
    for node in seen.capture_nodes or [n for n in seen.nodes if not n["known"]]:
        if not node.get("exists"):
            continue
        state = CONFIRMED if node.get("access") else DENIED
        case.check(f"access:{node['node']}", f"this user may open {node['node']}", state,
                   f"{node.get('mode', '?')} group {node.get('group', '?')}", f"stat / access({node['node']})")
    media = [f"/dev/{n}" for n in fs.listdir("/dev") if re.fullmatch(r"media\d{1,3}", n)]
    if media:
        case.data["media"] = media


KERNEL_GREP = "usb|uvc|video|ipu[0-9]|firmware|module verification|lockdown|key was rejected|unsigned module"


def _read_kernel_log() -> tuple[probes.CommandResult, probes.CommandResult | None]:
    """This boot's kernel lines about the camera (journalctl's own filter), else dmesg (often restricted)."""
    base = ["journalctl", "-k", "-b", "0", "--no-pager", "-q", "-o", "short-monotonic"]
    result = probes.run([*base, "--case-sensitive=false", "-g", KERNEL_GREP, "-n", "2000"], timeout=15)
    if result.code not in (0, 1) and "pattern" in (result.stderr or "").lower():
        result = probes.run([*base, "-n", "5000"], timeout=15)    # a journal built without pattern matching
    if result.ok and result.stdout.strip() or result.code == 1 and not result.stderr.strip():
        return result, None                                       # 1 with no error: no matching line
    return result, probes.run(["dmesg"], timeout=10)


def _kernel(case: Case, seen: Observations, result, fallback) -> None:
    source = result.display if fallback is None else f"{result.display}; {fallback.display}"
    text = result.stdout if fallback is None else (fallback.stdout if fallback.ok else "")
    if fallback is not None and not text:
        why = (result.stderr or fallback.stderr or result.problem() or fallback.problem()).strip()[:200]
        denied = any(word in why.lower() for word in ("permission", "not permitted", "insufficient"))
        case.check("kernel", "kernel log of this boot", DENIED if denied else
                   TOOL_MISSING if result.missing and fallback.missing else INCONCLUSIVE, why, source)
        if denied:
            case.limit("the kernel log needs the adm / systemd-journal group: its lines were not read")
        return
    seen.kernel = kernel_findings(text)
    summary = "; ".join(f"{kind} {len(lines)}" for kind, lines in seen.kernel.items()) or "no camera-related line"
    case.check("kernel", "kernel log of this boot", CONFIRMED, summary, source)


def _holders(case: Case, fs: probes.Fs, seen: Observations) -> None:
    nodes = [n["node"] for n in seen.capture_nodes]
    if not nodes:
        return
    seen.holders, seen.holders_hidden = fs.holders(nodes)
    detail = "; ".join(f"{h.name} (pid {h.pid}) has {h.node} open" for h in seen.holders)
    if seen.holders_hidden:
        case.limit("other users' processes are not visible without administrator rights")
    case.check("holders", "processes holding the camera", CONFIRMED if seen.holders else
               INCONCLUSIVE if seen.holders_hidden else ABSENT, detail or "none visible", "/proc/*/fd")


def _app(case: Case, app: str, seen: Observations) -> None:
    snap, flatpak, browser = APPS.get(app, ("", "", app == "browser"))
    seen.app = {"name": app, "browser": browser, "kind": ""}
    if snap:
        listed = probes.run(["snap", "list", snap], timeout=10)
        if listed.ok:
            seen.app.update(kind="snap", id=snap)
            connections = probes.run(["snap", "connections", snap], timeout=10)
            slot = parse_snap_connections(connections.stdout).get("camera", "")
            seen.app["camera"] = bool(slot) and slot != "-"
            case.check("snap_camera", f"{snap} snap: camera interface", CONFIRMED if seen.app["camera"] else ABSENT,
                       f"slot {slot or 'none (no camera plug)'}", connections.display)
            return
    if flatpak:
        info = probes.run(["flatpak", "info", "--show-permissions", flatpak], timeout=10)
        if info.ok:
            devices = re.search(r"^devices=(.*)$", info.stdout, re.M)
            stored = parse_flatpak_devices(probes.run(["flatpak", "permissions", "devices"], timeout=10).stdout,
                                           flatpak)
            seen.app.update(kind="flatpak", id=flatpak, devices=devices.group(1) if devices else "",
                            portal=stored)
            allowed = "all" in seen.app["devices"].split(";") or stored == "yes"
            case.check("flatpak_camera", f"{flatpak} flatpak: camera access", CONFIRMED if allowed else ABSENT,
                       f"devices={seen.app['devices'] or '(none)'}, camera portal={stored or '(not asked)'}",
                       info.display + "; flatpak permissions devices")
            return
    seen.app["kind"] = "deb or other"


# --------------------------------------------------------------------------- #
# The minimal capture (only with the owner's consent)
# --------------------------------------------------------------------------- #

def capture(case: Case, node: str) -> dict:
    """Five frames from `node` straight to /dev/null (nothing is kept); the result is the check "capture"."""
    if not NODE.match(node):
        raise ValueError(f"not a video node: {node!r}")
    result = probes.run(["v4l2-ctl", "-d", node, "--stream-mmap", "--stream-count=5", "--stream-to=/dev/null"],
                        timeout=15)
    if result.missing:
        result = probes.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "v4l2", "-i", node,
                             "-frames:v", "5", "-f", "null", "-"], timeout=20)
    text = (result.stderr + " " + result.stdout).lower()
    if result.missing:
        state, detail = TOOL_MISSING, "neither v4l2-ctl (v4l-utils) nor ffmpeg is installed"
    elif result.ok:
        state, detail = CONFIRMED, "5 frames captured and discarded"
    elif "busy" in text:
        state, detail = DENIED, "device or resource busy: another program is using the camera"
    elif "permission denied" in text:
        state, detail = DENIED, "permission denied"
    else:
        state, detail = INCONCLUSIVE, result.problem()
    case.check("capture", f"minimal capture from {node} (frames discarded)", state, detail, result.display)
    return {"node": node, "state": state, "detail": detail, "busy": "busy" in text}
