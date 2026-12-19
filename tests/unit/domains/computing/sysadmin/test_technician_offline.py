"""
The technician offline (DI26): a whole case and a kit plan open no socket and start no program that goes online.

  - the offline guard of the probes: outside the closed program list, programs that go online (ping, a DNS lookup,
    curl, apt-get update / install), changing verbs and options (snap connect, journalctl --vacuum, v4l2-ctl --set,
    dmesg -C), a capture that would keep a frame: all refused BEFORE they run, as a result, never an exception;
  - integration: every socket entry point (IPv4 and IPv6 connect, create_connection, getaddrinfo / gethostbyname
    for DNS) is watched while the webcam case (with its capture) and the kit plan run: no call at all, not even to
    loopback; every program the case started passes the guard.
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
