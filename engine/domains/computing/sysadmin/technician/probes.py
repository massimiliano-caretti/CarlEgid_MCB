"""
The read-only probes of a case: programs from a CLOSED list (fixed argv, the time limit and the capped output of
commands.run, the C locale) and direct reads of /sys, /dev and /proc through one small file-system view that a test
points at a recorded tree.

Offline by construction: a probe never starts a program outside LOCAL_PROGRAMS, never one whose command line goes
online (engine/core/platform/net_argv.py: ping, a DNS lookup, curl, apt-get update...), and the case itself opens no
socket (tests/unit/domains/computing/sysadmin/test_technician_offline.py watches IPv4, IPv6 and DNS while a whole
case runs). A refused probe is a result ("refused by the offline guard"), never an exception.
"""

from __future__ import annotations

import grp
import os
import pwd
import re
import stat
import struct
from dataclasses import dataclass
from pathlib import Path

from engine.domains.computing.sysadmin import commands
from engine.domains.computing.sysadmin.commands import CommandResult  # noqa: F401  (the probes' result type)

# The programs a case may run (each read-only with the arguments the cases give it)
LOCAL_PROGRAMS = frozenset({
    "lsusb", "lspci", "lsmod", "modinfo", "v4l2-ctl", "journalctl", "dmesg", "systemd-detect-virt", "systemctl",
    "dpkg", "dpkg-query", "dpkg-deb", "apt-cache", "apt-get", "snap", "flatpak", "mokutil", "cam", "ffmpeg", "gpgv",
    "fuser", "getfacl", "rpm", "pacman", "zypper", "dnf",
    # the cases after the webcam (audio, disk space, services, Wi-Fi / Bluetooth): each only in its READ_FORMS
    "aplay", "amixer", "pactl", "wpctl", "df", "ss", "nmcli", "bluetoothctl",
})
# apt-get, dnf, zypper and pacman only in their dry-run / print forms (never a transaction, never a download)
DRY_FORMS = {"apt-get": ("--print-uris", "-s", "--simulate"), "dnf": ("--assumeno",), "zypper": ("--dry-run",),
             "pacman": ("-Sp", "--print")}
CHANGING_VERBS = frozenset({"install", "remove", "uninstall", "update", "refresh", "connect", "disconnect",
                            "override", "permission-set", "permission-remove", "download", "repair", "revert"})
SYSTEMCTL_READS = frozenset({"is-active", "is-enabled", "is-failed", "show", "status", "list-units",
                             "list-unit-files"})
# programs allowed only in these read forms: the words that are not options, from the first (a closed list; a
# changing verb such as `pactl set-sink-mute`, `nmcli radio wifi on` or `amixer sset` is refused)
READ_FORMS: dict[str, tuple[tuple[str, ...], ...]] = {
    "aplay": (), "df": (),                                       # options only: aplay -l / -L lists, never plays
    "amixer": (("scontents",), ("sget",), ("get",), ("info",)),
    "pactl": (("info",), ("list",), ("get-default-sink",), ("get-default-source",), ("get-sink-mute",),
              ("get-sink-volume",)),
    "wpctl": (("status",), ("get-volume",), ("inspect",)),
    "nmcli": (("general",), ("general", "status"), ("radio",), ("radio", "all"), ("radio", "wifi"),
              ("device",), ("device", "status"), ("device", "show")),
    "bluetoothctl": (("show",), ("list",)),
    "ss": (),
    "dpkg": (), "dpkg-deb": (),
}
# options of those programs that are allowed (the rest are refused: they could change something or read stdin)
READ_OPTIONS: dict[str, frozenset[str]] = {
    "aplay": frozenset({"-l", "-L", "--list-devices", "--list-pcms"}),
    "df": frozenset({"-P", "-T", "-k", "-i", "--output", "-B1", "--portability"}),
    "amixer": frozenset({"-c", "-D", "-M", "-R"}),
    "pactl": frozenset({"short", "sinks", "sources", "cards", "sink-inputs", "modules", "clients", "@DEFAULT_SINK@",
                        "@DEFAULT_SOURCE@"}),
    "wpctl": frozenset({"@DEFAULT_AUDIO_SINK@", "@DEFAULT_AUDIO_SOURCE@", "@DEFAULT_SINK@"}),
    "nmcli": frozenset({"-t", "-f", "-g", "--terse", "--fields", "--get-values", "-c", "no", "--colors"}),
    "bluetoothctl": frozenset({"--timeout"}),
    "ss": frozenset({"-l", "-t", "-u", "-n", "-p", "-H", "-ltnp", "-lunp", "-ltnpH", "-lunpH", "-ltunpH", "-tulpn",
                     "--listening", "--tcp", "--udp", "--numeric", "--processes", "--no-header"}),
    "dpkg": frozenset({"-S", "--search", "-L", "--listfiles", "-l", "--list", "-s", "--status",
                       "--print-architecture", "--print-foreign-architectures"}),
    "dpkg-deb": frozenset({"-f", "--field", "-I", "--info", "-c", "--contents"}),
}
VALUE_OPTIONS = frozenset({"-c", "-D", "-f", "-g", "--fields", "--get-values", "--timeout", "--colors"})
# the read forms that name ONE object (a control, a sink, a node id, a device): validated by OBJECT
OBJECT_FORMS = frozenset({("amixer", "sget"), ("amixer", "get"), ("wpctl", "get-volume"), ("wpctl", "inspect"),
                          ("pactl", "get-sink-mute"), ("pactl", "get-sink-volume"), ("nmcli", "device", "show")})
OBJECT = re.compile(r"[A-Za-z0-9@_.:+,' \-]{1,120}")
CHANGING_OPTIONS = {"journalctl": ("--vacuum", "--rotate", "--flush", "--relinquish", "--setup-keys", "--sync"),
                    "v4l2-ctl": ("--set", "-c", "-s", "-p", "--stream-out", "--stream-to-host", "--stream-from"),
                    "dmesg": ("-C", "-c", "--clear", "--read-clear", "-n", "--console"),
                    "mokutil": ("--import", "--delete", "--enable", "--disable", "--reset", "--password",
                                "--set", "--revoke", "--trust", "--untrust")}
REFUSED = "refused by the offline guard of the case"
PROBE_TIMEOUT_S = 15.0
# struct v4l2_capability (104 bytes: driver[16] card[32] bus_info[32] version capabilities device_caps reserved[3])
QUERYCAP_SIZE = 104
VIDIOC_QUERYCAP = 0x80685600
CAP_DEVICE_CAPS = 0x80000000
CAP_NAMES = ((0x00000001, "Video Capture"), (0x00001000, "Video Capture Multiplanar"),
             (0x00800000, "Metadata Capture"), (0x04000000, "Streaming"))


def refusal(argv: list[str]) -> str:
    """Why this argv may not run in a case ("" = it may)."""
    from engine.core.platform import net_argv

    if not argv:
        return "empty command"
    program = os.path.basename(str(argv[0]))
    if program not in LOCAL_PROGRAMS:
        return f"{program} is not one of the case's read-only programs"
    forms = DRY_FORMS.get(program)
    if forms and not any(word in forms for word in argv[1:]):
        return f"{program} only in a dry-run form ({', '.join(forms)})"
    if program in ("snap", "flatpak") and len(argv) > 1 and argv[1] in CHANGING_VERBS:
        return f"{program} {argv[1]} changes the system or goes online"
    if program == "systemctl" and not any(word in SYSTEMCTL_READS for word in argv[1:]):
        return "systemctl only to read a unit's state"
    if program in READ_FORMS:
        why = _read_form(program, [str(word) for word in argv[1:]])
        if why:
            return why
    if any(str(word).startswith(prefix) for word in argv[1:] for prefix in CHANGING_OPTIONS.get(program, ())):
        return f"{program} with an option that changes something"
    if program in ("v4l2-ctl", "ffmpeg") and _keeps_frames(program, [str(word) for word in argv[1:]]):
        return "a frame would be kept (the capture check discards every frame)"
    if forms:
        return ""                                  # a dry run / a printed plan: it never fetches anything
    use = net_argv.command([str(part) for part in argv])
    return f"it goes online ({use.reason})" if use is not None else ""


def _read_form(program: str, words: list[str]) -> str:
    """"" when `program words` is one of its read forms (READ_FORMS / READ_OPTIONS), else why not."""
    allowed, forms = READ_OPTIONS.get(program, frozenset()), READ_FORMS[program]
    options = [word.split("=", 1)[0] for word in words if word.startswith("-")]
    if any(name not in allowed for name in options):
        return f"{program} with an option outside its read forms ({next(n for n in options if n not in allowed)})"
    if program in ("dpkg", "dpkg-deb"):
        return "" if options else f"{program} only to read (-S, -L, -l, -s / -f, -I, -c)"
    positional: list[str] = []
    skip_value = False
    for word in words:
        if skip_value:                                  # the value of -c / -D / -f / --timeout (a card, fields...)
            skip_value = False
        elif word.startswith("-"):
            skip_value = "=" not in word and word in VALUE_OPTIONS
        else:
            positional.append(word)
    if not forms:                                       # options only: aplay -l, df -P -T -k, ss -ltnpH
        return "" if not positional and options else f"{program} only with its listing options"
    for form in sorted(forms, key=len, reverse=True):
        if tuple(positional[:len(form)]) != form:
            continue
        extra = positional[len(form):]
        if (program, *form) in OBJECT_FORMS:
            ok = len(extra) <= 1 and all(OBJECT.fullmatch(word) for word in extra)
        else:
            ok = all(word in allowed for word in extra)
        return "" if ok else f"{program} {' '.join(form)} only in its read form"
    return f"{program} {' '.join(positional[:2]) or '(no command)'} is not one of its read forms"


def _keeps_frames(program: str, words: list[str]) -> bool:
    if program == "v4l2-ctl":
        return any(word.startswith("--stream-to") and word != "--stream-to=/dev/null" for word in words)
    # ffmpeg: only the null muxer to "-" (no output file); its inputs are the case's own /dev/video nodes
    return not (words[-2:] == ["null", "-"] and "-f" in words[:-2]) or any(
        "://" in word for word in words)


def run(argv: list[str], timeout: float = PROBE_TIMEOUT_S) -> CommandResult:
    """One probe: refused (a result, code None) when the offline guard says no, else commands.run."""
    argv = [str(part) for part in argv]
    why = refusal(argv)
    if why:
        return CommandResult(argv, None, "", f"{REFUSED}: {why}")
    return commands.run(argv, timeout=timeout)


# --------------------------------------------------------------------------- #
# The file-system view (/sys, /dev, /proc, the user)
# --------------------------------------------------------------------------- #

@dataclass
class Holder:
    pid: int
    name: str
    node: str
    own: bool                         # the engine's user owns it (ending it needs no administrator rights)


class Fs:
    """Reads under `root` ("/" on the machine; a recorded tree in the tests)."""

    def __init__(self, root: str | Path = "/"):
        self.root = Path(root)

    def path(self, absolute: str) -> Path:
        return self.root / absolute.lstrip("/")

    def read(self, absolute: str) -> str:
        try:
            return self.path(absolute).read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return ""

    def exists(self, absolute: str) -> bool:
        return self.path(absolute).exists()

    def listdir(self, absolute: str) -> list[str]:
        try:
            return sorted(os.listdir(self.path(absolute)))
        except OSError:
            return []

    def link_name(self, absolute: str) -> str:
        """The last part of a symlink's target ("" when it is none): a device's driver, its subsystem."""
        try:
            return Path(os.readlink(self.path(absolute))).name
        except OSError:
            return ""

    def resolve(self, absolute: str) -> str:
        """The real sysfs path of a link, as an absolute path of the machine ("" when unreadable)."""
        try:
            real = self.path(absolute).resolve(strict=True)
        except OSError:
            return ""
        try:
            return "/" + str(real.relative_to(self.root.resolve()))
        except ValueError:
            return str(real)

    # ------------------------------------------------------------------ device nodes
    def node(self, absolute: str) -> dict:
        """mode, owner group and whether THIS process may open it for reading and writing (ACLs included)."""
        path = self.path(absolute)
        try:
            info = path.stat()
        except PermissionError:
            return {"exists": True, "readable": False, "error": "permission denied"}
        except OSError:
            return {"exists": False}
        try:
            group = grp.getgrgid(info.st_gid).gr_name
        except KeyError:
            group = str(info.st_gid)
        return {"exists": True, "mode": stat.filemode(info.st_mode), "group": group,
                "char_device": stat.S_ISCHR(info.st_mode), "access": os.access(path, os.R_OK | os.W_OK)}

    def querycap(self, absolute: str) -> list[str]:
        """The node's device caps by VIDIOC_QUERYCAP (opens it without streaming: no frame); [] when it cannot."""
        import fcntl

        try:
            descriptor = os.open(self.path(absolute), os.O_RDWR | os.O_NONBLOCK)
        except OSError:
            return []
        try:
            buffer = bytearray(QUERYCAP_SIZE)
            fcntl.ioctl(descriptor, VIDIOC_QUERYCAP, buffer)
        except OSError:
            return []
        finally:
            os.close(descriptor)
        capabilities, device_caps = struct.unpack_from("<II", buffer, 84)
        caps = device_caps if capabilities & CAP_DEVICE_CAPS else capabilities
        return [name for bit, name in CAP_NAMES if caps & bit]

    # ------------------------------------------------------------------ the user
    def user(self) -> dict:
        """The engine's user, the groups this process has now, and the groups the database lists for it."""
        name = pwd.getpwuid(os.getuid()).pw_name
        now = sorted({_group_name(gid) for gid in os.getgroups()})
        listed = sorted({group.gr_name for group in grp.getgrall() if name in group.gr_mem}
                        | {_group_name(pwd.getpwuid(os.getuid()).pw_gid)})
        return {"name": name, "groups": now, "listed": listed}

    def owns(self, pid: int) -> bool:
        """The engine's user owns process `pid` (ending it needs no administrator rights)."""
        uid = re.search(r"^Uid:\s+(\d+)", self.read(f"/proc/{int(pid)}/status"), re.M)
        return bool(uid) and int(uid.group(1)) == os.getuid()

    def home(self) -> str:
        """The engine user's home folder, as an absolute path of the machine."""
        return pwd.getpwuid(os.getuid()).pw_dir

    # ------------------------------------------------------------------ deleted files still open (disk space)
    def deleted_open(self, min_bytes: int, limit: int = 12) -> tuple[list[dict], bool]:
        """Files deleted while a process still holds them open (their space is freed only when it closes them):
        pid, process, path, size, own; and whether some processes could not be looked at."""
        found: list[dict] = []
        hidden = False
        me = os.getuid()
        for entry in self.listdir("/proc"):
            if not entry.isdigit():
                continue
            fds = f"/proc/{entry}/fd"
            try:
                names = os.listdir(self.path(fds))
            except PermissionError:
                hidden = True
                continue
            except OSError:
                continue
            for fd in names:
                try:
                    target = os.readlink(self.path(f"{fds}/{fd}"))
                    if not target.endswith(" (deleted)") or not target.startswith("/") or target.startswith(
                            ("/dev/", "/memfd:", "/proc/")):
                        continue
                    info = os.stat(self.path(f"{fds}/{fd}"))
                except OSError:
                    continue
                if not stat.S_ISREG(info.st_mode) or info.st_size < min_bytes:
                    continue
                status = self.read(f"/proc/{entry}/status")
                uid = re.search(r"^Uid:\s+(\d+)", status, re.M)
                found.append({"pid": int(entry), "name": self.read(f"/proc/{entry}/comm") or "?",
                              "path": target[:-len(" (deleted)")], "size": info.st_size,
                              "own": bool(uid) and int(uid.group(1)) == me})
        found.sort(key=lambda item: -item["size"])
        return found[:limit], hidden

    # ------------------------------------------------------------------ who holds a node
    def holders(self, nodes: list[str]) -> tuple[list[Holder], bool]:
        """The processes with one of these nodes open, and whether some processes could not be looked at."""
        wanted = set(nodes)
        found: list[Holder] = []
        hidden = False
        me = os.getuid()
        for entry in self.listdir("/proc"):
            if not entry.isdigit():
                continue
            fds = f"/proc/{entry}/fd"
            try:
                names = os.listdir(self.path(fds))
            except PermissionError:
                hidden = True
                continue
            except OSError:
                continue
            for fd in names:
                try:
                    target = os.readlink(self.path(f"{fds}/{fd}"))
                except OSError:
                    continue
                if target in wanted:
                    status = self.read(f"/proc/{entry}/status")
                    uid = re.search(r"^Uid:\s+(\d+)", status, re.M)
                    found.append(Holder(int(entry), self.read(f"/proc/{entry}/comm") or "?", target,
                                        bool(uid) and int(uid.group(1)) == me))
                    break
        return found, hidden


def _group_name(gid: int) -> str:
    try:
        return grp.getgrgid(gid).gr_name
    except KeyError:
        return str(gid)
