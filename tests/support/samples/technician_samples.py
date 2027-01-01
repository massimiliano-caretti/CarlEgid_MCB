"""
Recorded outputs and a recorded /sys tree for the Linux technician's tests (engine/domains/computing/sysadmin/
technician). The program outputs were recorded on Ubuntu (C locale) and trimmed; names and serials are generic.
"""

from __future__ import annotations

import os
from pathlib import Path

OS_RELEASE_NOBLE = """PRETTY_NAME="Ubuntu 24.04.1 LTS"
NAME="Ubuntu"
VERSION_ID="24.04"
VERSION="24.04.1 LTS (Noble Numbat)"
VERSION_CODENAME=noble
ID=ubuntu
ID_LIKE=debian
UBUNTU_CODENAME=noble
"""

LSUSB = """Bus 002 Device 001: ID 1d6b:0003 Linux Foundation 3.0 root hub
Bus 001 Device 003: ID 5986:211b Acer, Inc HD Webcam
Bus 001 Device 002: ID 8087:0026 Intel Corp. AX201 Bluetooth
Bus 001 Device 001: ID 1d6b:0002 Linux Foundation 2.0 root hub
"""
LSUSB_NO_CAMERA = """Bus 002 Device 001: ID 1d6b:0003 Linux Foundation 3.0 root hub
Bus 001 Device 002: ID 8087:0026 Intel Corp. AX201 Bluetooth
Bus 001 Device 001: ID 1d6b:0002 Linux Foundation 2.0 root hub
"""

LSPCI = """00:02.0 VGA compatible controller [0300]: Intel Corporation TigerLake-LP GT2 [Iris Xe Graphics] [8086:9a49] (rev 01)
\tKernel driver in use: i915
\tKernel modules: i915
00:14.0 USB controller [0c03]: Intel Corporation Tiger Lake-LP USB 3.2 Gen 2x1 xHCI Host Controller [8086:a0ed] (rev 20)
\tKernel driver in use: xhci_hcd
"""
LSPCI_IPU6 = LSPCI + """00:05.0 Multimedia controller [0480]: Intel Corporation Tiger Lake-LP Image Processing Unit [8086:9a19] (rev 01)
\tSubsystem: Dell Device [1028:0a1f]
\tKernel driver in use: intel-ipu6
\tKernel modules: intel_ipu6
"""

V4L2_CAPTURE = """Driver Info:
\tDriver name      : uvcvideo
\tCard type        : HD Webcam: HD Webcam
\tBus info         : usb-0000:00:14.0-6
\tDriver version   : 6.8.12
\tCapabilities     : 0x84a00001
\t\tVideo Capture
\t\tMetadata Capture
\t\tStreaming
\t\tExtended Pix Format
\t\tDevice Capabilities
\tDevice Caps      : 0x04200001
\t\tVideo Capture
\t\tStreaming
\t\tExtended Pix Format
Media Driver Info:
\tDriver name      : uvcvideo
\tModel            : HD Webcam: HD Webcam
"""
V4L2_META = V4L2_CAPTURE.replace("""\tDevice Caps      : 0x04200001
\t\tVideo Capture
\t\tStreaming""", """\tDevice Caps      : 0x04a00000
\t\tMetadata Capture
\t\tStreaming""")
V4L2_IPU_RAW = """Driver Info:
\tDriver name      : isys
\tCard type        : ipu6
\tBus info         : PCI:0000:00:05.0
\tCapabilities     : 0xa4a01000
\t\tVideo Capture Multiplanar
\t\tDevice Capabilities
\tDevice Caps      : 0x24201000
\t\tVideo Capture Multiplanar
\t\tStreaming
"""

JOURNAL_USB_ERRORS = """[    3.101] kernel: usb 1-6: new high-speed USB device number 3 using xhci_hcd
[    3.402] kernel: usb 1-6: device descriptor read/64, error -71
[    3.903] kernel: usb 1-6: device not accepting address 3, error -71
[    4.211] kernel: usb usb1-port6: unable to enumerate USB device
"""
JOURNAL_UVC_OK = """[    3.101] kernel: usb 1-6: new high-speed USB device number 3 using xhci_hcd
[    3.402] kernel: usb 1-6: Found UVC 1.00 device HD Webcam (5986:211b)
"""
JOURNAL_SIGNATURE = """[    5.101] kernel: v4l2loopback: module verification failed: signature and/or required key missing - tainting kernel
[    5.102] kernel: Lockdown: modprobe: unsigned module loading is restricted; see man kernel_lockdown.7
"""
JOURNAL_DENIED = "No journal files were opened due to insufficient permissions.\n"
DMESG_DENIED = "dmesg: read kernel buffer failed: Operation not permitted\n"

SNAP_CONNECTIONS_UNCONNECTED = """Interface        Plug                     Slot              Notes
audio-playback   zoom-client:audio-playback :audio-playback  -
camera           zoom-client:camera       -                 -
network          zoom-client:network      :network          -
"""
SNAP_CONNECTIONS_CONNECTED = SNAP_CONNECTIONS_UNCONNECTED.replace(
    "camera           zoom-client:camera       -                 -",
    "camera           zoom-client:camera       :camera           manual")
SNAP_LIST_ZOOM = """Name         Version  Rev  Tracking       Publisher  Notes
zoom-client  6.2.0    250  latest/stable  ogra       -
"""
FLATPAK_PERMISSIONS = """[Context]
shared=network;ipc;
sockets=x11;wayland;pulseaudio;
devices=dri;
"""
FLATPAK_PORTAL_NO = """Table   Object  App                    Permissions  Data
devices camera  org.chromium.Chromium  no           0x00
"""

WIREPLUMBER_FAILED = "failed\n"

# --------------------------------------------------------------------------- #
# The offline kit (apt), recorded on noble amd64
# --------------------------------------------------------------------------- #

DPKG_QUERY = "pciutils\t1:3.10.0-2build1\tamd64\t256\tii \nusbutils\t1:017-3build1\tamd64\t300\tii \n" \
             "kmod\t31+20240202-2ubuntu7\tamd64\t260\tii \n"
APT_POLICY = """v4l-utils:
  Installed: (none)
  Candidate: 1.26.1-4build3
  Version table:
     1.26.1-4build3 500
        500 http://archive.ubuntu.com/ubuntu noble/universe amd64 Packages
pciutils:
  Installed: 1:3.10.0-2build1
  Candidate: 1:3.10.0-2build1
usbutils:
  Installed: 1:017-3build1
  Candidate: 1:017-3build1
kmod:
  Installed: 31+20240202-2ubuntu7
  Candidate: 31+20240202-2ubuntu7
"""
APT_POLICY_MISSING = """v4l-utils:
  Installed: (none)
  Candidate: (none)
"""


def deb_bytes(name: str) -> bytes:
    """A stand-in .deb body (dpkg-deb is faked: its control fields come from DPKG_DEB_FIELDS)."""
    return (f"!<arch>\ndebian-binary   {name}\n").encode() * 8


def sha256(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


V4L_DEB, LIB_DEB = "v4l-utils_1.26.1-4build3_amd64.deb", "libv4l-0t64_1.26.1-4build3_amd64.deb"


def print_uris() -> str:
    rows = []
    for name in (LIB_DEB, V4L_DEB):
        data = deb_bytes(name)
        rows.append(f"'http://archive.ubuntu.com/ubuntu/pool/universe/v/v4l-utils/{name}' {name} {len(data)} "
                    f"MD5Sum:0123456789abcdef0123456789abcdef")
    return "\n".join(rows) + "\n"


def apt_show(tamper: str = "") -> str:
    records = []
    for package, name in (("libv4l-0t64", LIB_DEB), ("v4l-utils", V4L_DEB)):
        digest = sha256(deb_bytes(name)) if name != tamper else "0" * 64
        records.append(f"Package: {package}\nArchitecture: amd64\nVersion: 1.26.1-4build3\nSize: "
                       f"{len(deb_bytes(name))}\nSHA256: {digest}\n")
    return "\n".join(records)


def dpkg_deb_fields(filename: str) -> str:
    package = filename.split("_")[0]
    return f"Package: {package}\nVersion: 1.26.1-4build3\nArchitecture: amd64\n"


# --------------------------------------------------------------------------- #
# A recorded /sys + /dev tree
# --------------------------------------------------------------------------- #

def write(root: Path, relative: str, text: str = "") -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def link(root: Path, relative: str, target: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(target, path)


def usb_camera(root: Path, device: str = "1-6", driver: str = "uvcvideo", name: str = "HD Webcam") -> None:
    base = f"sys/bus/usb/devices/{device}"
    for key, value in (("idVendor", "5986"), ("idProduct", "211b"), ("manufacturer", "Acer"), ("product", name)):
        write(root, f"{base}/{key}", value + "\n")
    write(root, f"{base}:1.0/bInterfaceClass", "0e\n")
    write(root, f"{base}:1.1/bInterfaceClass", "0e\n")
    if driver:
        link(root, f"{base}:1.0/driver", f"../../../../bus/usb/drivers/{driver}")
        (root / "sys/bus/usb/drivers" / driver).mkdir(parents=True, exist_ok=True)


def video_node(root: Path, index: int, name: str = "HD Webcam: HD Webcam", device: str = "1-6:1.0") -> None:
    link(root, f"sys/class/video4linux/video{index}/device", f"../../../bus/usb/devices/{device}")
    write(root, f"sys/class/video4linux/video{index}/name", name + "\n")
    write(root, f"dev/video{index}")


def module(root: Path, name: str) -> None:
    (root / "sys/module" / name).mkdir(parents=True, exist_ok=True)
