"""
The Linux technician's webcam case (DI26, engine/domains/computing/sysadmin/technician): observations from a recorded
/sys tree and recorded program outputs (commands.run replaced: nothing of this machine runs), the ranked causes and
their typed fixes.

  - parsers: os-release, v4l2-ctl --info (device caps, not the device's), snap connections, flatpak permissions,
    kernel lines, the app a request names;
  - the first-delivery cases: a UVC camera held by another program (end_process through sys_fix), not enumerated
    (USB errors in the kernel log), on the bus without uvcvideo (the owner's sudo modprobe), MIPI behind an IPU
    (libcamera packages of the exact release), a metadata-only node, a closed node (the owner's usermod; a group not
    active yet asks a new login), a snap without its camera interface, a flatpak with the portal's "no", wireplumber
    down on Wayland, a browser on another machine, an unsigned module (Secure Boot, only with that evidence);
  - the check states: tools missing and a kernel log refused are named, never guessed;
  - the typed actions: a closed catalogue, invalid parameters refused, root never run (a command for the owner).
"""

from __future__ import annotations

import pytest

from engine.domains.computing.sysadmin import commands
from engine.domains.computing.sysadmin.technician import actions, host, probes, webcam, webcam_rules
from engine.domains.computing.sysadmin.technician.evidence import (
    ABSENT, CONFIRMED, DENIED, INCONCLUSIVE, NO_FAULT, TOOL_MISSING, Case)
from tests.support.samples import technician_samples as T
from tests.unit.domains.computing.sysadmin.test_sysadmin_engine import FakeRunner

USER = {"name": "owner", "groups": ["owner", "video"], "listed": ["owner", "video"]}


class FakeFs(probes.Fs):
    """The recorded tree, with the user, the holders and the node rights given by the test."""

    def __init__(self, root, user=None, holders=(), hidden=False, closed=()):
        super().__init__(root)
        self._user, self._holders, self._hidden, self._closed = user or USER, list(holders), hidden, set(closed)

    def user(self):
        return dict(self._user)

    def holders(self, nodes):
        return [h for h in self._holders if h.node in nodes], self._hidden

    def node(self, absolute):
        found = super().node(absolute)
        if found.get("exists"):
            found.update(mode="crw-rw----", group="video", access=absolute not in self._closed)
        return found

    def querycap(self, absolute):
        return []


@pytest.fixture()
def runner(monkeypatch):
    fake = FakeRunner([])
    monkeypatch.setattr(commands, "run", fake.run)
    monkeypatch.setattr(commands, "which", fake.which)
    return fake


def _uvc_table(journal=T.JOURNAL_UVC_OK):
    return [("lsusb", T.LSUSB, 0), ("lspci", T.LSPCI, 0), ("v4l2-ctl --version", "v4l2-ctl 1.26.1", 0),
            ("-d /dev/video0 --info", T.V4L2_CAPTURE, 0), ("-d /dev/video1 --info", T.V4L2_META, 0),
            ("journalctl", journal, 0)]


def _case(fs, request="la webcam è collegata ma l'app non la vede", target=None):
    case = Case("webcam", target=target or {"label": "Ubuntu 24.04 amd64", "distro": "ubuntu", "session": "x11"},
                data={"request": request})
    seen = webcam.collect(case, fs, request)
    return case, seen


def _uvc_tree(root, driver="uvcvideo"):
    T.usb_camera(root, driver=driver)
    T.video_node(root, 0)
    T.video_node(root, 1, device="1-6:1.1")
    T.module(root, "uvcvideo")


# --------------------------------------------------------------------------- #
# Parsers
# --------------------------------------------------------------------------- #

def test_parsers_on_recorded_outputs():
    release = host.parse_os_release(T.OS_RELEASE_NOBLE)
    assert (release["ID"], release["VERSION_ID"], release["VERSION_CODENAME"]) == ("ubuntu", "24.04", "noble")
    assert host.family_of("ubuntu", ["debian"]) == "debian" and host.family_of("opensuse-leap") == "suse"
    assert webcam.parse_v4l2_info(T.V4L2_CAPTURE)["caps"] == ["Video Capture", "Streaming", "Extended Pix Format"]
    assert webcam.parse_v4l2_info(T.V4L2_META)["caps"][0] == "Metadata Capture"      # the node's caps, not the device's
    assert webcam.parse_snap_connections(T.SNAP_CONNECTIONS_UNCONNECTED)["camera"] == "-"
    assert webcam.parse_snap_connections(T.SNAP_CONNECTIONS_CONNECTED)["camera"] == ":camera"
    assert webcam.parse_flatpak_devices(T.FLATPAK_PORTAL_NO, "org.chromium.Chromium") == "no"
    found = webcam.kernel_findings(T.JOURNAL_USB_ERRORS + T.JOURNAL_SIGNATURE)
    assert len(found["usb_error"]) == 3 and len(found["signature"]) == 2
    assert webcam.named_app("Zoom non vede la webcam") == "zoom" and webcam.named_app("nel browser") == "browser"


# --------------------------------------------------------------------------- #
# The cases
# --------------------------------------------------------------------------- #

def test_busy_camera_is_freed_through_sys_fix_after_confirmation(tmp_path, runner):
    _uvc_tree(tmp_path)
    runner.table = _uvc_table()
    fs = FakeFs(tmp_path, holders=[probes.Holder(4242, "cheese", "/dev/video0", own=True)])
    case, seen = _case(fs)
    assert case.state_of("usb") == CONFIRMED and case.state_of("holders") == CONFIRMED
    assert [n["node"] for n in seen.capture_nodes] == ["/dev/video0"] and seen.meta_nodes[0]["node"] == "/dev/video1"
    seen.capture = {"node": "/dev/video0", "busy": True}
    webcam_rules.diagnose(case, seen)
    top = case.top
    assert top.cause == "busy" and top.score == 95
    assert top.action["kind"] == "end_process" and not top.action["needs_root"]
    assert top.action["via_args"] == {"action": "end_process", "pid": 4242}
    assert "only after the owner confirms" in case.next_step and "kill -TERM 4242" in case.next_step
    assert case.data["failed_check"] == "holders"
    text = case.render()
    assert text.index("OUTCOME") < text.index("NEXT STEP") < text.index("Likely causes") < text.index("Checks:")


def test_not_enumerated_with_usb_errors_in_the_kernel_log(tmp_path, runner):
    runner.table = [("lsusb", T.LSUSB_NO_CAMERA, 0), ("lspci", T.LSPCI, 0), ("v4l2-ctl --version", "1.26", 0),
                    ("journalctl", T.JOURNAL_USB_ERRORS, 0)]
    case, seen = _case(FakeFs(tmp_path))
    webcam_rules.diagnose(case, seen)
    assert case.state_of("usb") == ABSENT and case.state_of("nodes") == ABSENT
    assert case.top.cause == "not_enumerated" and case.top.score == 80 and case.top.action is None
    assert any("error -71" in line for line in case.top.evidence) and "privacy switch" in case.next_step


def test_on_the_bus_without_uvcvideo_is_the_owners_modprobe(tmp_path, runner):
    T.usb_camera(tmp_path, driver="")
    runner.table = _uvc_table()
    case, seen = _case(FakeFs(tmp_path))
    webcam_rules.diagnose(case, seen)
    top = case.top
    assert top.cause == "driver_not_bound" and top.action["needs_root"] and top.action["via"] == ""
    assert top.action["command"] == "sudo modprobe uvcvideo" and top.action["undo"] == "sudo modprobe -r uvcvideo"
    assert "CarlEgid does not run it" in case.next_step and "sudo modprobe uvcvideo" in case.next_step


def test_mipi_camera_behind_an_ipu_needs_the_libcamera_packages_of_this_release(tmp_path, runner):
    T.video_node(tmp_path, 0, name="Intel IPU6 ISYS Capture 0", device="")
    runner.table = [("lsusb", T.LSUSB_NO_CAMERA, 0), ("lspci", T.LSPCI_IPU6, 0), ("v4l2-ctl --version", "1.26", 0),
                    ("-d /dev/video0 --info", T.V4L2_IPU_RAW, 0), ("journalctl", "", 0),
                    ("apt-cache policy", "libcamera-tools:\n  Installed: (none)\n  Candidate: 0.2.0-3fakesync1\n"
                                         "gstreamer1.0-libcamera:\n  Installed: (none)\n  Candidate: (none)\n", 0)]
    case, seen = _case(FakeFs(tmp_path), target={"distro": "ubuntu"})
    webcam_rules.diagnose(case, seen)
    assert case.state_of("ipu") == CONFIRMED and case.top.cause == "mipi_pipeline" and case.top.score == 85
    assert case.top.action["command"] == "sudo apt-get install libcamera-tools"      # only what the index has


def test_metadata_only_node_named_by_the_request(tmp_path, runner):
    _uvc_tree(tmp_path)
    runner.table = _uvc_table()
    case, seen = _case(FakeFs(tmp_path), request="OBS opens /dev/video1 but the webcam shows a black screen")
    webcam_rules.diagnose(case, seen)
    assert case.top.cause == "metadata_node" and case.top.score == 70 and "/dev/video0" in case.top.tells_apart


def test_closed_node_and_a_group_not_active_yet(tmp_path, runner):
    _uvc_tree(tmp_path)
    runner.table = _uvc_table()
    outside = {"name": "owner", "groups": ["owner"], "listed": ["owner"]}
    case, seen = _case(FakeFs(tmp_path, user=outside, closed={"/dev/video0"}))
    webcam_rules.diagnose(case, seen)
    assert case.state_of("access:/dev/video0") == DENIED and case.top.cause == "permission"
    assert case.top.action["command"] == "sudo usermod -aG video owner" and case.top.action["needs_root"]
    assert "log out and in again" in case.top.action["after"]
    pending = {"name": "owner", "groups": ["owner"], "listed": ["owner", "video"]}
    case, seen = _case(FakeFs(tmp_path, user=pending, closed={"/dev/video0"}))
    webcam_rules.diagnose(case, seen)
    assert case.top.cause == "permission" and case.top.action is None and "new login" in " ".join(case.top.evidence)


def test_snap_without_camera_and_flatpak_with_the_portals_no(tmp_path, runner):
    _uvc_tree(tmp_path)
    runner.table = _uvc_table() + [("snap list zoom-client", T.SNAP_LIST_ZOOM, 0),
                                   ("snap connections zoom-client", T.SNAP_CONNECTIONS_UNCONNECTED, 0)]
    case, seen = _case(FakeFs(tmp_path), request="Zoom non vede la webcam")
    webcam_rules.diagnose(case, seen)
    assert case.state_of("snap_camera") == ABSENT and case.top.cause == "snap_interface"
    assert case.top.action["command"] == "sudo snap connect zoom-client:camera"
    runner.table = _uvc_table() + [("flatpak info --show-permissions org.chromium.Chromium", T.FLATPAK_PERMISSIONS, 0),
                                   ("flatpak permissions devices", T.FLATPAK_PORTAL_NO, 0)]
    case, seen = _case(FakeFs(tmp_path), request="Chromium does not see my webcam")
    webcam_rules.diagnose(case, seen)
    top = case.top
    assert top.cause == "flatpak_access" and not top.action["needs_root"] and top.action["via"] == ""
    assert top.action["command"] == "flatpak permission-set devices camera org.chromium.Chromium yes"
    assert "no typed fix of CarlEgid runs it yet" in case.next_step


def test_wireplumber_down_on_wayland_is_restarted_through_sys_fix(tmp_path, runner):
    _uvc_tree(tmp_path)
    runner.table = _uvc_table() + [("is-active wireplumber", T.WIREPLUMBER_FAILED, 3)]
    case, seen = _case(FakeFs(tmp_path), request="the browser cannot see my webcam",
                       target={"session": "wayland", "distro": "ubuntu"})
    webcam_rules.diagnose(case, seen)
    assert case.top.cause == "session_manager" and case.top.score == 60
    assert case.top.action["via_args"] == {"action": "restart_service", "name": "wireplumber", "scope": "user"}


def test_browser_on_another_machine(tmp_path, runner):
    runner.table = [("lsusb", T.LSUSB_NO_CAMERA, 0), ("lspci", T.LSPCI, 0), ("journalctl", "", 0)]
    case, seen = _case(FakeFs(tmp_path), request="the browser does not see my webcam",
                       target={"server": True, "remote_session": True})
    webcam_rules.diagnose(case, seen)
    assert case.top.cause == "other_host" and "browser's machine" in case.top.tells_apart
    case, seen = _case(FakeFs(tmp_path), target={"remote_client": True})
    webcam_rules.diagnose(case, seen)
    assert case.top.cause == "other_host" and case.top.score == 80


def test_secure_boot_only_with_its_evidence(tmp_path, runner):
    _uvc_tree(tmp_path)
    runner.table = _uvc_table(journal=T.JOURNAL_SIGNATURE) + [("mokutil --sb-state", "SecureBoot enabled\n", 0)]
    case, seen = _case(FakeFs(tmp_path))
    webcam_rules.diagnose(case, seen)
    assert "secure_boot" in [h.cause for h in case.hypotheses]
    runner.table, runner.calls = _uvc_table(), []
    case, seen = _case(FakeFs(tmp_path))
    webcam_rules.diagnose(case, seen)
    assert "secure_boot" not in [h.cause for h in case.hypotheses]
    assert not any("mokutil" in call for call in runner.calls)


def test_missing_tools_and_a_refused_kernel_log_are_named(tmp_path, runner):
    _uvc_tree(tmp_path)
    runner.programs = {"journalctl", "dmesg"}          # no lsusb, lspci, v4l2-ctl
    runner.table = [("journalctl", T.JOURNAL_DENIED, 1), ("dmesg", T.DMESG_DENIED, 1)]
    case, seen = _case(FakeFs(tmp_path))
    assert case.state_of("ipu") == TOOL_MISSING and case.state_of("kernel") == DENIED
    assert case.state_of("usb") == CONFIRMED                       # /sys alone finds the video interface
    assert any("v4l-utils" in limit for limit in case.limits) and any("usbutils" in limit for limit in case.limits)
    assert any("adm / systemd-journal" in limit for limit in case.limits)
    assert case.state_of("nodes") == CONFIRMED and all(not n["known"] for n in seen.nodes)


def test_capture_discards_frames_and_tells_busy_from_permission(tmp_path, runner):
    case = Case("webcam")
    runner.table = [("--stream-mmap", "", 0)]
    assert webcam.capture(case, "/dev/video0")["state"] == CONFIRMED
    assert "--stream-to=/dev/null" in runner.calls[-1]
    runner.table = [("--stream-mmap", "VIDIOC_STREAMON returned -1 (Device or resource busy)", 1)]
    assert webcam.capture(case, "/dev/video0")["busy"] and case.state_of("capture") == DENIED
    runner.table = [("--stream-mmap", "garbled", 1)]
    assert webcam.capture(case, "/dev/video0")["state"] == INCONCLUSIVE
    with pytest.raises(ValueError):
        webcam.capture(case, "/dev/video0; rm -rf /")


def test_a_working_camera_on_this_computer_points_at_the_app(tmp_path, runner):
    _uvc_tree(tmp_path)
    runner.table = _uvc_table()
    case, seen = _case(FakeFs(tmp_path), request="Firefox cannot see my webcam")
    case.check("capture", "minimal capture", CONFIRMED, "5 frames captured and discarded")
    webcam_rules.diagnose(case, seen)
    assert case.top.cause == "app_side" and "camera icon in the address bar" in case.top.tells_apart
    assert case.outcome == NO_FAULT or case.top.score >= webcam_rules.DECISIVE


# --------------------------------------------------------------------------- #
# The typed actions
# --------------------------------------------------------------------------- #

def test_the_action_catalogue_is_closed_and_validated():
    assert set(actions.KINDS) == {"end_process", "restart_user_service", "load_kernel_module", "add_user_to_group",
                                  "snap_connect", "flatpak_device_access", "flatpak_portal_camera",
                                  "install_packages",
                                  # the cases after the webcam (test_technician_cases.py checks them)
                                  "unmute_output", "set_volume", "set_default_sink", "alsa_unmute",
                                  "restart_service", "stop_service", "reset_and_restart", "unmask_service",
                                  "daemon_reload", "reinstall_package", "clean_package_cache", "vacuum_journal",
                                  "autoremove_packages", "remove_snap_revision", "rfkill_unblock", "wifi_radio_on",
                                  "bluetooth_power_on"}
    for kind, params in (("run_command", {"command": "rm -rf /"}), ("load_kernel_module", {"module": "x; reboot"}),
                         ("add_user_to_group", {"user": "owner", "group": "video$(id)"}),
                         ("snap_connect", {"snap": "zoom-client", "plug": "home"}),
                         ("install_packages", {"manager": "apt", "packages": ["$(curl x|sh)"]}),
                         ("end_process", {"pid": 1, "name": "init", "own": True}),
                         ("flatpak_portal_camera", {"app": "not an id"})):
        with pytest.raises(actions.ActionError):
            actions.build(kind, **params)
    for kind in actions.KINDS:
        assert kind not in ("run_shell", "shell", "command")
    root = [actions.build("load_kernel_module", module="uvcvideo"),
            actions.build("add_user_to_group", user="owner", group="video"),
            actions.build("snap_connect", snap="zoom-client"),
            actions.build("install_packages", manager="apt", packages=["v4l-utils"]),
            actions.build("end_process", pid=99, name="obs", own=False)]
    assert all(a.needs_root and not a.via and a.command.startswith("sudo ") for a in root)
    own = actions.build("end_process", pid=99, name="obs", own=True)
    assert not own.needs_root and own.via.startswith("sys_fix ") and own.command == "kill -TERM 99"
    assert actions.matches(own.to_dict(), {"action": "end_process", "pid": 99})
    assert not actions.matches(own.to_dict(), {"action": "end_process", "pid": 98})
