"""
The Linux technician's Wi-Fi and Bluetooth cases (DI26 extensions, engine/domains/computing/sysadmin/technician/
radio*.py): recorded /sys trees (rfkill, net, bluetooth, USB) and recorded program outputs (commands.run replaced:
nothing scans, connects or switches a radio), the causes told apart, their typed fixes.

  - parsers: nmcli general (terse), bluetoothctl show (powered / no controller);
  - Wi-Fi: a soft block (rfkill unblock, without root when /dev/rfkill is open to the user, with sudo otherwise),
    a hard block (the switch / Fn key: no command), the device on the bus without a driver, the firmware not loaded
    (the packages of this release), a Broadcom chip (its out-of-tree driver), NetworkManager down (with networkd
    active: weaker), NetworkManager's Wi-Fi switch off, an unmanaged device, a disconnected adapter, a virtual
    machine, a healthy connected adapter (no fault);
  - Bluetooth: powered off (bluetoothctl power on), the service down (restart, root), BlueZ not installed, an rfkill
    block, the USB interface without btusb (load the module), the firmware;
  - the verification: "resolved and verified" only when the block is gone AND the radio check passes;
  - every program the cases ran passes the offline guard (read forms only).
"""

from __future__ import annotations

import shutil

import pytest

from engine.domains.computing.sysadmin import commands
from engine.domains.computing.sysadmin.technician import probes, radio, radio_rules
from engine.domains.computing.sysadmin.technician.evidence import (
    ABSENT, CONFIRMED, DIAGNOSED, NO_FAULT, NOT_RESOLVED, RESOLVED, Case)
from tests.support.samples import technician_cases_samples as S
from tests.unit.domains.computing.sysadmin.test_sysadmin_engine import FakeRunner

UBUNTU = {"label": "Ubuntu 24.04 amd64", "distro": "ubuntu", "like": ["debian"], "session": "wayland",
          "virtualization": "none"}


@pytest.fixture()
def runner(monkeypatch):
    fake = FakeRunner([])
    monkeypatch.setattr(commands, "run", fake.run)
    monkeypatch.setattr(commands, "which", fake.which)
    return fake


def _table(general=S.NMCLI_GENERAL, devices=S.NMCLI_DEVICES, nm="active", lspci=S.LSPCI_WIFI, journal="",
           bt="active", bt_show=None, bt_loaded="LoadState=loaded\n"):
    return [("lspci", lspci, 0), ("lsusb", "Bus 001 Device 004: ID 8087:0026 Intel Corp. AX201 Bluetooth\n", 0),
            ("systemctl is-active NetworkManager", nm + "\n", 0 if nm == "active" else 3),
            ("systemctl show NetworkManager", "LoadState=loaded\n", 0),
            ("systemctl is-active systemd-networkd", "inactive\n", 3),
            ("systemctl is-active wpa_supplicant", "inactive\n", 3),
            ("nmcli -t -f RUNNING", general, 0), ("nmcli -t -f DEVICE", devices, 0),
            ("systemctl is-active bluetooth", bt + "\n", 0 if bt == "active" else 3),
            ("systemctl show bluetooth", bt_loaded, 0),
            ("bluetoothctl show", bt_show if bt_show is not None else S.bluetoothctl_show(), 0),
            ("journalctl -k", journal, 0 if journal else 1), ("apt-cache policy", S.APT_POLICY_FIRMWARE, 0)]


def _run(root, kind="wifi", request="il wifi non funziona", target=None, earlier=None, tree=None, **fs):
    if tree is not False:                                                   # False: the test built the tree
        S.radio_tree(root, **(tree or {}))
    case = Case(kind, target={**UBUNTU, **(target or {})}, data={"request": request})
    seen = radio.collect(case, S.case_fs(root, **fs), request, {}, earlier or {})
    radio_rules.diagnose(case, seen)
    if earlier:
        radio_rules.verify(case, earlier)
    return case, seen


def _offline(runner):
    started = [line.split() for line in runner.calls]
    assert started and all(probes.refusal(argv) == "" for argv in started), started


# --------------------------------------------------------------------------- #
# Parsers
# --------------------------------------------------------------------------- #

def test_parsers_on_recorded_outputs():
    assert radio.parse_nmcli_general(S.NMCLI_GENERAL) == {"running": "running", "state": "connected",
                                                          "wifi_hw": "enabled", "wifi": "enabled"}
    assert radio.parse_nmcli_general(S.NMCLI_GENERAL_RADIO_OFF)["wifi"] == "disabled"
    assert radio.parse_nmcli_general("") == {}
    shown = radio.parse_bluetoothctl_show(S.bluetoothctl_show(powered="no", state="off"))
    assert shown["controller"] == "yes" and shown["Powered"] == "no" and shown["PowerState"] == "off"
    assert radio.parse_bluetoothctl_show(S.BLUETOOTHCTL_NO_CONTROLLER) == {"controller": "no"}


# --------------------------------------------------------------------------- #
# Wi-Fi
# --------------------------------------------------------------------------- #

def test_wifi_soft_block_is_unblocked_without_root_when_rfkill_is_open(tmp_path, runner):
    runner.table = _table(general="running:disconnected:enabled:enabled\n",
                          devices="wlp0s20f3:wifi:unavailable:\n")
    case, seen = _run(tmp_path, tree={"wifi_soft": "1"})
    assert case.state_of("rfkill") == ABSENT and seen.soft_blocked and not seen.hard_blocked
    top = case.top
    assert top.cause == "rfkill_soft" and top.score == 85 and case.data["failed_check"] == "rfkill"
    assert top.action["command"] == "rfkill unblock wifi" and top.action["undo"] == "rfkill block wifi"
    assert not top.action["needs_root"]
    assert "unavailable" not in {h.cause for h in case.hypotheses}        # the block explains the device's state
    _offline(runner)


def test_wifi_soft_block_needs_root_when_rfkill_is_closed(tmp_path, runner):
    runner.table = _table()
    case, _ = _run(tmp_path, tree={"wifi_soft": "1"}, closed=("/dev/rfkill",))
    assert case.top.action["command"] == "sudo rfkill unblock wifi" and case.top.action["needs_root"]


def test_wifi_hard_block_has_no_command(tmp_path, runner):
    runner.table = _table()
    case, _ = _run(tmp_path, tree={"wifi_soft": "1", "wifi_hard": "1"})
    assert case.top.cause == "rfkill_hard" and case.top.score == 90 and case.top.action is None
    assert "rfkill_soft" not in {h.cause for h in case.hypotheses}
    assert "no command can" in case.top.tells_apart


def test_wifi_device_without_driver_and_its_firmware(tmp_path, runner):
    runner.table = _table(lspci=S.LSPCI_WIFI_UNBOUND, journal=S.JOURNAL_IWLWIFI_FIRMWARE, devices="")
    case, seen = _run(tmp_path, tree={"wifi_interface": False})
    assert case.state_of("adapter") == ABSENT and seen.devices[0]["driver"] == ""
    causes = {h.cause: h for h in case.hypotheses}
    assert {"driver_missing", "firmware"} <= set(causes)
    firmware = causes["firmware"]
    assert firmware.score == 85 and firmware.action["params"]["packages"] == ["linux-firmware"]
    assert firmware.action["command"] == "sudo apt-get install linux-firmware"
    assert causes["driver_missing"].action["kind"] == "load_kernel_module"   # iwlwifi offered, not loaded
    assert causes["driver_missing"].action["params"]["module"] == "iwlwifi"


def test_broadcom_chip_gets_its_out_of_tree_driver(tmp_path, runner):
    runner.table = _table(lspci=S.LSPCI_BROADCOM, devices="") + [("apt-cache policy",
                                                                  "bcmwl-kernel-source:\n  Installed: (none)\n"
                                                                  "  Candidate: 6.30.223.271+bdcom-0ubuntu10\n", 0)]
    runner.table = [row for row in runner.table if row != ("apt-cache policy", S.APT_POLICY_FIRMWARE, 0)]
    (tmp_path / "sys/module/bcma").mkdir(parents=True)                       # bcma is loaded, yet binds nothing
    case, _ = _run(tmp_path, tree={"wifi_interface": False})
    top = case.top
    assert top.cause == "driver_missing" and top.action["params"]["packages"] == ["bcmwl-kernel-source"]
    assert any("Broadcom" in line for line in top.evidence)


def test_networkmanager_down_and_networkd(tmp_path, runner):
    runner.table = _table(nm="inactive", general="", devices="")
    case, _ = _run(tmp_path)
    top = case.top
    assert case.state_of("networkmanager") == ABSENT and top.cause == "nm_down" and top.score == 80
    assert top.action["command"] == "sudo systemctl restart NetworkManager"
    runner.table = [("systemctl is-active systemd-networkd", "active\n", 0)] + _table(nm="inactive", general="",
                                                                                      devices="")
    weaker, _ = _run(tmp_path / "networkd")
    assert weaker.top.cause == "nm_down" and weaker.top.score == 50 and weaker.top.against


def test_networkmanager_wifi_switch_off(tmp_path, runner):
    runner.table = _table(general=S.NMCLI_GENERAL_RADIO_OFF, devices="wlp0s20f3:wifi:unavailable:\n")
    case, _ = _run(tmp_path)
    assert case.state_of("nm_wifi") == ABSENT and case.top.cause == "nm_radio_off"
    assert case.top.action["command"] == "nmcli radio wifi on" and case.top.action["undo"] == \
        "nmcli radio wifi off"
    assert {h.cause for h in case.hypotheses} == {"nm_radio_off"}


def test_unmanaged_and_disconnected_devices(tmp_path, runner):
    runner.table = _table(devices="wlp0s20f3:wifi:unmanaged:\n")
    case, _ = _run(tmp_path)
    assert case.top.cause == "unmanaged" and case.top.action is None and "netplan" in case.top.tells_apart
    runner.table = _table(devices="wlp0s20f3:wifi:disconnected:\n", general="running:disconnected:enabled:enabled\n")
    case, _ = _run(tmp_path / "disconnected")
    assert case.top.cause == "not_connected" and case.top.action is None
    assert case.state_of("wifi_device") == ABSENT


def test_connected_wifi_is_no_fault_and_a_vm_has_no_radio(tmp_path, runner):
    runner.table = _table()
    case, _ = _run(tmp_path)
    assert case.outcome == NO_FAULT and case.hypotheses == [] and case.state_of("adapter") == CONFIRMED
    assert "sys_network" in case.next_step
    runner.table = _table(lspci="", devices="")
    vm, _ = _run(tmp_path / "vm", target={"virtualization": "kvm"}, tree={"wifi": False, "bluetooth": False})
    assert vm.top.cause == "virtual_machine" and vm.top.action is None
    bare, _ = _run(tmp_path / "bare", tree={"wifi": False, "bluetooth": False})
    assert bare.top.cause == "adapter_missing"


def test_wifi_unblocked_is_resolved_and_verified(tmp_path, runner):
    earlier = {"cause": "rfkill_soft", "failed_check": "rfkill"}
    runner.table = _table()
    case, _ = _run(tmp_path, earlier=earlier)
    assert case.outcome == RESOLVED and case.state_of("rfkill") == CONFIRMED
    runner.table = _table()
    still, _ = _run(tmp_path / "still", earlier=earlier, tree={"wifi_soft": "1"})
    assert still.outcome == NOT_RESOLVED


# --------------------------------------------------------------------------- #
# Bluetooth
# --------------------------------------------------------------------------- #

def test_bluetooth_powered_off(tmp_path, runner):
    runner.table = _table(bt_show=S.bluetoothctl_show(powered="no", state="off"))
    case, seen = _run(tmp_path, "bluetooth", "il bluetooth non si accende")
    assert seen.radio == "bluetooth" and case.state_of("powered") == ABSENT
    assert case.top.cause == "powered_off" and case.top.action["command"] == "bluetoothctl power on"
    assert case.top.action["undo"] == "bluetoothctl power off"
    _offline(runner)


def test_bluetooth_service_down_or_not_installed(tmp_path, runner):
    runner.table = _table(bt="inactive")
    case, _ = _run(tmp_path, "bluetooth", "bluetooth does not work")
    assert case.top.cause == "service_down" and case.top.action["command"] == "sudo systemctl restart bluetooth"
    runner.table = _table(bt="inactive", bt_loaded="LoadState=not-found\n") + [
        ("apt-cache policy", "bluez:\n  Installed: (none)\n  Candidate: 5.72-0ubuntu5\n", 0)]
    runner.table = [row for row in runner.table if row != ("apt-cache policy", S.APT_POLICY_FIRMWARE, 0)]
    missing, _ = _run(tmp_path / "no_bluez", "bluetooth", "bluetooth does not work")
    assert missing.top.cause == "service_down" and missing.top.action["command"] == "sudo apt-get install bluez"


def test_bluetooth_rfkill_block_and_unbound_usb_interface(tmp_path, runner):
    runner.table = _table()
    case, _ = _run(tmp_path, "bluetooth", "bluetooth off", tree={"bt_soft": "1"})
    assert case.top.cause == "rfkill_soft" and case.top.action["command"] == "rfkill unblock bluetooth"
    assert "powered_off" not in {h.cause for h in case.hypotheses}
    unbound = tmp_path / "unbound"
    S.radio_tree(unbound)
    (unbound / "sys/bus/usb/devices/1-10:1.0/driver").unlink()
    shutil.rmtree(unbound / "sys/class/bluetooth")
    case, seen = _run(unbound, "bluetooth", "no bluetooth adapter", tree=False)
    assert seen.devices and seen.devices[0]["driver"] == "" and case.state_of("adapter") == ABSENT
    assert case.top.cause == "driver_missing" and case.top.action["command"] == "sudo modprobe btusb"


def test_bluetooth_firmware_not_loaded(tmp_path, runner):
    runner.table = _table(journal=S.JOURNAL_BT_FIRMWARE)
    S.radio_tree(tmp_path)
    shutil.rmtree(tmp_path / "sys/class/bluetooth")
    case, _ = _run(tmp_path, "bluetooth", "bluetooth adapter missing", tree=False)
    assert case.top.cause == "firmware" and case.top.score == 85
    assert case.top.action["params"]["packages"] == ["linux-firmware"]
    assert case.outcome == DIAGNOSED
