"""
The technician offline (DI26): a whole case and a kit plan open no socket and start no program that goes online.

  - the offline guard of the probes: outside the closed program list, programs that go online (ping, a DNS lookup,
    curl, apt-get update / install), changing verbs and options (snap connect, journalctl --vacuum, v4l2-ctl --set,
    dmesg -C), a capture that would keep a frame: all refused BEFORE they run, as a result, never an exception;
  - the extensions' programs (pactl, wpctl, amixer, aplay, df, ss, nmcli, bluetoothctl, dpkg, dpkg-deb, systemctl)
    only in their read forms: setting a volume / a default sink, switching a radio, scanning or connecting, killing a
    socket, playing a file, installing or extracting a package, reset-failed: all refused;
  - integration: every socket entry point (IPv4 and IPv6 connect, create_connection, getaddrinfo / gethostbyname
    for DNS) is watched while the webcam case (with its capture), the sound, disk, service, Wi-Fi and Bluetooth
    cases and the kit plan run: no call at all, not even to loopback; every program the cases started passes the
    guard.
"""

from __future__ import annotations

import socket

import pytest

from engine.domains.computing.sysadmin import commands
from engine.domains.computing.sysadmin.technician import host, kit, probes, webcam, webcam_rules
from engine.domains.computing.sysadmin.technician.evidence import Case
from tests.support.samples import technician_samples as T
from tests.unit.domains.computing.sysadmin.test_sysadmin_engine import FakeRunner
from tests.unit.domains.computing.sysadmin.test_technician_webcam import FakeFs, _uvc_table, _uvc_tree


@pytest.mark.parametrize("argv", [
    ["ping", "-c", "1", "8.8.8.8"], ["host", "example.com"], ["dig", "example.com"], ["nslookup", "example.com"],
    ["curl", "https://example.com"], ["wget", "http://example.com/x.deb"], ["apt-get", "update"],
    ["apt-get", "install", "-y", "v4l-utils"], ["apt-get", "download", "v4l-utils"], ["dnf", "install", "x"],
    ["snap", "connect", "zoom-client:camera"], ["snap", "refresh"], ["flatpak", "override", "--user", "x.y.z"],
    ["flatpak", "permission-set", "devices", "camera", "x.y.z", "yes"], ["systemctl", "restart", "nginx"],
    ["journalctl", "--vacuum-size=10M"], ["v4l2-ctl", "-d", "/dev/video0", "--set-ctrl=brightness=10"],
    ["v4l2-ctl", "-d", "/dev/video0", "--stream-mmap", "--stream-to=/tmp/frame.raw"], ["dmesg", "-C"],
    ["ffmpeg", "-f", "v4l2", "-i", "/dev/video0", "-frames:v", "1", "/tmp/me.jpg"],
    ["ffmpeg", "-i", "http://example.com/x", "-f", "null", "-"], ["modprobe", "uvcvideo"], ["sudo", "lsusb"],
    ["sh", "-c", "lsusb"], ["mokutil", "--import", "key.der"], [],
    ["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"], ["pactl", "set-default-sink", "x"], ["pactl", "load-module",
                                                                                            "module-null-sink"],
    ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "50%"], ["wpctl", "set-default", "65"],
    ["amixer", "-c", "1", "sset", "Master", "unmute"], ["aplay", "/usr/share/sounds/alsa/Front_Center.wav"],
    ["nmcli", "radio", "wifi", "on"], ["nmcli", "device", "wifi", "rescan"], ["nmcli", "device", "wifi", "list"],
    ["nmcli", "connection", "up", "Home"], ["nmcli", "general", "hostname", "x"], ["bluetoothctl", "power", "on"],
    ["bluetoothctl", "scan", "on"], ["bluetoothctl", "connect", "00:11:22:33:44:55"], ["ss", "-K", "dst", "1.2.3.4"],
    ["dpkg", "-i", "x.deb"], ["dpkg", "--purge", "x"], ["dpkg-deb", "-x", "x.deb", "/tmp/x"],
    ["systemctl", "reset-failed", "nginx.service"], ["systemctl", "--user", "restart", "pipewire"],
    ["df", "--output=source", "/", ";", "rm"], ["rfkill", "unblock", "wifi"],
])
def test_the_offline_guard_refuses_before_running(argv, monkeypatch):
    def never(*args, **kwargs):
        raise AssertionError("a refused probe must never reach commands.run")

    monkeypatch.setattr(commands, "run", never)
    assert probes.refusal(argv)
    result = probes.run(argv)
    assert result.code is None and not result.ok and probes.REFUSED in result.stderr


@pytest.mark.parametrize("argv", [
    ["lsusb"], ["lspci", "-nnk"], ["v4l2-ctl", "-d", "/dev/video0", "--info"], ["journalctl", "-k", "-b", "0"],
    ["apt-cache", "policy", "v4l-utils"], ["apt-get", "--print-uris", "-qq", "install", "v4l-utils"],
    ["dpkg-query", "-W", "kmod"], ["snap", "connections", "zoom-client"], ["systemctl", "--user", "is-active", "x"],
    ["v4l2-ctl", "-d", "/dev/video0", "--stream-mmap", "--stream-count=5", "--stream-to=/dev/null"],
    ["ffmpeg", "-hide_banner", "-f", "v4l2", "-i", "/dev/video0", "-frames:v", "5", "-f", "null", "-"],
    ["pactl", "info"], ["pactl", "list", "sinks"], ["wpctl", "status"], ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"],
    ["wpctl", "inspect", "65"], ["amixer", "-c", "1", "scontents"], ["aplay", "-l"], ["df", "-P", "-T", "-k"],
    ["df", "-P", "-i"], ["ss", "-H", "-tulpn"], ["nmcli", "-t", "-f", "RUNNING,STATE,WIFI-HW,WIFI", "general"],
    ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"], ["bluetoothctl", "show"],
    ["systemctl", "list-units", "--failed", "--no-legend", "--plain", "--no-pager"],
    ["systemctl", "is-failed", "nginx.service"], ["journalctl", "--disk-usage"], ["dpkg", "-S", "/usr/sbin/nginx"],
])
def test_the_reads_pass_the_guard(argv):
    assert probes.refusal(argv) == ""


class Watch:
    """Every socket entry point, recorded (and refused) while the case runs."""

    def __init__(self, monkeypatch):
        self.calls: list[str] = []
        for owner, name in ((socket.socket, "connect"), (socket.socket, "connect_ex"), (socket, "create_connection"),
                            (socket, "getaddrinfo"), (socket, "gethostbyname"), (socket, "gethostbyname_ex")):
            monkeypatch.setattr(owner, name, self._refuse(name))

    def _refuse(self, name):
        def refused(*args, **kwargs):
            self.calls.append(f"{name}{args[1:] if name.startswith('connect') else args}")
            raise OSError("network watched by the technician's offline test")
        return refused


def test_a_whole_case_and_a_kit_plan_open_no_socket(tmp_path, monkeypatch):
    runner = FakeRunner(_uvc_table() + [("--stream-mmap", "", 0), ("snap list", "", 1), ("dpkg-query", T.DPKG_QUERY, 0),
                                        ("apt-cache policy", T.APT_POLICY, 0), ("--print-uris", T.print_uris(), 0),
                                        ("apt-cache show", T.apt_show(), 0)])
    monkeypatch.setattr(commands, "run", runner.run)
    monkeypatch.setattr(commands, "which", runner.which)
    watch = Watch(monkeypatch)
    _uvc_tree(tmp_path)
    monkeypatch.setattr(host, "_read", lambda path: T.OS_RELEASE_NOBLE if path == "/etc/os-release" else "")
    profile = host.profile(env={"XDG_SESSION_TYPE": "wayland"})
    case = Case("webcam", target=profile.to_dict())
    seen = webcam.collect(case, FakeFs(tmp_path), "Firefox non vede la webcam")
    seen.capture = webcam.capture(case, "/dev/video0")
    webcam_rules.diagnose(case, seen)
    manifest = kit.plan(["diagnosis"], {**profile.to_dict(), "distro": "ubuntu"})
    assert manifest["packages"] and case.checks
    assert watch.calls == []                                       # IPv4, IPv6 and DNS: not one call
    started = [line.split() for line in runner.calls]
    assert started and all(probes.refusal(argv) == "" for argv in started)


def test_the_extension_cases_open_no_socket(tmp_path, monkeypatch):
    from engine.domains.computing.sysadmin.technician import (
        audio, audio_rules, disk, disk_rules, radio, radio_rules, service, service_rules)
    from tests.support.samples import technician_cases_samples as S
    from tests.unit.domains.computing.sysadmin import test_technician_disk as D
    from tests.unit.domains.computing.sysadmin.test_technician_audio import _table as audio_table
    from tests.unit.domains.computing.sysadmin.test_technician_radio import _table as radio_table
    from tests.unit.domains.computing.sysadmin.test_technician_service import _table as service_table

    runner = FakeRunner(audio_table() + D._table() + service_table() + radio_table())
    monkeypatch.setattr(commands, "run", runner.run)
    monkeypatch.setattr(commands, "which", runner.which)
    monkeypatch.setattr(disk, "folder_size", lambda fs, path, seconds=2.0: D.SIZES.get(path))
    monkeypatch.setattr(disk, "biggest", lambda fs, path, seconds: (D.CHILDREN.get(path, []), True, []))
    monkeypatch.setattr(disk, "file_size", lambda fs, path: D.SNAPS.get(path))
    watch = Watch(monkeypatch)
    S.sound_tree(tmp_path, S.ASOUND_CARDS)
    S.radio_tree(tmp_path)
    (tmp_path / "var/log").mkdir(parents=True, exist_ok=True)
    fs = S.case_fs(tmp_path)
    target = {"label": "Ubuntu 24.04 amd64", "distro": "ubuntu", "like": ["debian"], "virtualization": "none"}
    for kind, observations, rules, request in (
            ("audio", audio, audio_rules, "non sento nessun suono dalle casse"),
            ("disk", disk, disk_rules, "il disco è pieno"), ("service", service, service_rules,
                                                             "the nginx service does not start"),
            ("wifi", radio, radio_rules, "il wifi non funziona"), ("bluetooth", radio, radio_rules,
                                                                   "il bluetooth non si accende")):
        case = Case(kind, target=dict(target), data={"request": request})
        rules.diagnose(case, observations.collect(case, fs, request, {}, {}))
        assert case.checks, kind
    assert watch.calls == []
    started = [line.split() for line in runner.calls]
    assert started and all(probes.refusal(argv) == "" for argv in started)
