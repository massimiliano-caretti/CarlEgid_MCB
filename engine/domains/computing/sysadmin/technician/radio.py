"""
The Wi-Fi and Bluetooth cases ("the Wi-Fi does not work", "no Wi-Fi networks", "Bluetooth does not turn on"),
part 1: the observations, offline by construction (no scan, no connection, no lookup: nmcli and bluetoothctl only in
their read forms). Every fact becomes a check whose CONFIRMED state is the healthy one.

  hardware   the wireless devices on the bus: lspci -nnk's network controllers, USB Bluetooth interfaces (class e0),
             USB Wi-Fi dongles lsusb names; the driver each one has
  adapter    the Wi-Fi interfaces (/sys/class/net/*/wireless, phy80211) and the Bluetooth adapters
             (/sys/class/bluetooth/hci*), with their driver
  rfkill     /sys/class/rfkill: each radio's soft (software) and hard (switch, Fn key, BIOS) block; may this user
             write /dev/rfkill (an unblock without administrator rights)
  kernel     this boot's kernel lines: firmware not loaded (iwlwifi, ath, rtw, mt76, brcm, Bluetooth hci), module
             signatures
  manager    Wi-Fi: NetworkManager running, its Wi-Fi radio, the Wi-Fi device's state (connected / disconnected /
             unavailable / unmanaged); systemd-networkd; Bluetooth: the bluetooth service, the adapter powered

The rules are in radio_rules.py.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from engine.domains.computing.sysadmin.technician import common, probes
from engine.domains.computing.sysadmin.technician.evidence import (
    ABSENT, CONFIRMED, INCONCLUSIVE, TOOL_MISSING, Case)

WIRELESS_PCI = re.compile(r"^Network controller\b|wireless|wi-?fi|802\.11|wlan", re.I)
WIFI_USB = re.compile(r"wireless|wi-?fi|802\.11|wlan|\bwlan\b|rtl8\d{2}[0-9a-z]*u|mt76\d{2}u?", re.I)
KERNEL_GREP = ("iwlwifi|ath[0-9]|rtw|rtl8|mt7|brcm|wl_|b43|bluetooth|hci[0-9]|btusb|btintel|btrtl|rfkill|firmware|"
               "module verification|key was rejected|unsigned module")
KERNEL_LINES = {
    "wifi_firmware": re.compile(r"(?:iwlwifi|ath\d+k?|rtw\d*|rtl8\w+|mt7\w+|brcmf\w*|b43).*(?:firmware|fw).*(?:fail|"
                                r"error|not found|missing|no suitable)|Direct firmware load for (?:iwlwifi|ath|rtw|rtl|"
                                r"mediatek/mt7|brcm/brcmfmac|b43)\S* failed", re.I),
    "bt_firmware": re.compile(r"Bluetooth: hci\d+: .*(?:firmware|fw).*(?:fail|error|not found|missing)|Direct "
                              r"firmware load for (?:intel/ibt|rtl_bt|brcm/BCM|qca/|mediatek/BT)\S* failed", re.I),
    "signature": re.compile(r"module verification failed|Key was rejected by service|Loading of unsigned module",
                            re.I),
}
WIFI_FIRMWARE = ("linux-firmware", "firmware-iwlwifi", "firmware-realtek", "firmware-atheros", "firmware-brcm80211",
                 "firmware-misc-nonfree")
BT_FIRMWARE = ("linux-firmware", "firmware-iwlwifi", "firmware-realtek", "firmware-atheros", "firmware-brcm80211")
BROADCOM_STA = ("bcmwl-kernel-source", "broadcom-sta-dkms")


@dataclass
class Observations:
    radio: str = "wifi"                                     # wifi | bluetooth
    devices: list[dict] = field(default_factory=list)       # on the bus: name, driver, modules, bus
    adapters: list[dict] = field(default_factory=list)      # interfaces / hci: name, driver, state
    rfkill: list[dict] = field(default_factory=list)        # this radio's entries: name, soft, hard
    rfkill_writable: bool = False
    loaded: dict[str, bool] = field(default_factory=dict)
    kernel: dict[str, list[str]] = field(default_factory=dict)
    nm: str = ""                                            # NetworkManager: active / inactive / "" (unknown)
    nm_tool: bool = True
    nm_general: dict[str, str] = field(default_factory=dict)
    wifi_devices: list[dict] = field(default_factory=list)  # nmcli device status rows of type wifi
    networkd: str = ""
    wpa: str = ""
    bt_service: str = ""
    bt_show: dict[str, str] = field(default_factory=dict)
    bt_tool: bool = True

    @property
    def soft_blocked(self) -> bool:
        return any(item["soft"] for item in self.rfkill)

    @property
    def hard_blocked(self) -> bool:
        return any(item["hard"] for item in self.rfkill)


# --------------------------------------------------------------------------- #
# Parsers (pure: tested on recorded outputs)
# --------------------------------------------------------------------------- #

def parse_nmcli_general(text: str) -> dict[str, str]:
    """`nmcli -t -f RUNNING,STATE,WIFI-HW,WIFI general`: running, state, wifi_hw, wifi."""
    fields = re.split(r"(?<!\\):", text.strip().splitlines()[0]) if text.strip() else []
    return dict(zip(("running", "state", "wifi_hw", "wifi"), fields)) if len(fields) >= 4 else {}


def parse_bluetoothctl_show(text: str) -> dict[str, str]:
    """`bluetoothctl show`: Powered, PowerState, the controller line ("" values when there is no controller)."""
    values: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("Controller "):
            values["controller"] = "yes"
        key, sep, value = stripped.partition(": ")
        if sep and key in ("Powered", "PowerState", "Discoverable", "Pairable"):
            values[key] = value.strip()
        if "No default controller available" in stripped:
            values["controller"] = "no"
    return values


# --------------------------------------------------------------------------- #
# Collection
# --------------------------------------------------------------------------- #

def collect(case: Case, fs: probes.Fs, request: str = "", arguments: dict | None = None,
            earlier: dict | None = None) -> Observations:
    """Every read-only probe of the Wi-Fi / Bluetooth case (nothing scans, connects or changes)."""
    from concurrent.futures import ThreadPoolExecutor

    seen = Observations(radio="bluetooth" if case.kind == "bluetooth" else "wifi")
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="technician-kernel-log") as pool:
        kernel_log = pool.submit(common.kernel_log, KERNEL_GREP)
        _hardware(case, fs, seen)
        _adapters(case, fs, seen)
        _rfkill(case, fs, seen)
        if seen.radio == "wifi":
            _network_manager(case, seen)
        else:
            _bluetooth(case, seen)
        seen.kernel = common.kernel_check(case, *kernel_log.result(), KERNEL_LINES)
    return seen


def _hardware(case: Case, fs: probes.Fs, seen: Observations) -> None:
    if seen.radio == "wifi":
        rows = common.pci_devices(case, WIRELESS_PCI, "devices", "wireless hardware on the PCI bus")
        seen.devices = [{**row, "bus": "pci"} for row in rows if "ethernet" not in row["class"].lower()]
        lsusb = probes.run(["lsusb"], timeout=10)
        for line in lsusb.stdout.splitlines() if lsusb.ok else []:
            name = line.split("ID ", 1)[-1]
            if WIFI_USB.search(name) and "bluetooth" not in name.lower():
                seen.devices.append({"name": name, "driver": "", "modules": [], "bus": "usb", "usb_listed": True})
    else:
        seen.devices = [{**row, "bus": "usb", "modules": ["btusb"]} for row in common.usb_interfaces(fs, ("e0",))]
        case.check("devices", "Bluetooth hardware on the USB bus", CONFIRMED if seen.devices else ABSENT,
                   "; ".join(f"{d['name']} [{d['id']}] driver {d['driver'] or 'NONE'}" for d in seen.devices)
                   or "no USB Bluetooth interface (class e0)", "/sys/bus/usb/devices/*/bInterfaceClass")
    seen.loaded = {name: fs.exists(f"/sys/module/{name.replace('-', '_')}") for device in seen.devices
                   for name in device.get("modules", [])[:3]}


def _adapters(case: Case, fs: probes.Fs, seen: Observations) -> None:
    if seen.radio == "wifi":
        for name in fs.listdir("/sys/class/net"):
            base = f"/sys/class/net/{name}"
            if fs.exists(f"{base}/wireless") or fs.exists(f"{base}/phy80211"):
                seen.adapters.append({"name": name, "driver": fs.link_name(f"{base}/device/driver"),
                                      "state": fs.read(f"{base}/operstate")})
        what = "Wi-Fi adapter present (a wireless interface)"
        source = "/sys/class/net/*/wireless"
    else:
        for name in fs.listdir("/sys/class/bluetooth"):
            if re.fullmatch(r"hci\d+", name):
                seen.adapters.append({"name": name, "driver": fs.link_name(f"/sys/class/bluetooth/{name}/device/"
                                                                           "driver"), "state": ""})
        what = "Bluetooth adapter present (hci)"
        source = "/sys/class/bluetooth"
    case.check("adapter", what, CONFIRMED if seen.adapters else ABSENT,
               "; ".join(f"{a['name']} driver {a['driver'] or '?'}" + (f" {a['state']}" if a["state"] else "")
                         for a in seen.adapters) or "none", source)


def _rfkill(case: Case, fs: probes.Fs, seen: Observations) -> None:
    wanted = ("wlan",) if seen.radio == "wifi" else ("bluetooth",)
    for name in fs.listdir("/sys/class/rfkill"):
        base = f"/sys/class/rfkill/{name}"
        if fs.read(f"{base}/type") in wanted:
            seen.rfkill.append({"id": name, "name": fs.read(f"{base}/name"), "soft": fs.read(f"{base}/soft") == "1",
                                "hard": fs.read(f"{base}/hard") == "1"})
    node = fs.node("/dev/rfkill")
    seen.rfkill_writable = bool(node.get("access"))
    if not seen.rfkill:
        return
    blocked = [f"{item['name']}: " + ", ".join(kind for kind in ("soft", "hard") if item[kind]) + " blocked"
               for item in seen.rfkill if item["soft"] or item["hard"]]
    case.check("rfkill", f"{seen.radio} radio not blocked (rfkill)", ABSENT if blocked else CONFIRMED,
               "; ".join(blocked) or ", ".join(item["name"] for item in seen.rfkill) + " unblocked",
               "/sys/class/rfkill/*/{type,soft,hard}")


def _network_manager(case: Case, seen: Observations) -> None:
    from engine.domains.computing.sysadmin.network import parse_nmcli_devices

    seen.nm, result = common.systemctl_state("NetworkManager")
    if seen.nm != "active" and common.unit_loaded("NetworkManager") is False:
        seen.nm = "not-installed"
    seen.networkd, _ = common.systemctl_state("systemd-networkd")
    general = probes.run(["nmcli", "-t", "-f", "RUNNING,STATE,WIFI-HW,WIFI", "general"], timeout=5)
    seen.nm_tool = not general.missing
    if seen.nm:
        case.check("networkmanager", "NetworkManager running", CONFIRMED if seen.nm == "active" else ABSENT,
                   f"NetworkManager {seen.nm}; systemd-networkd {seen.networkd or '?'}", result.display)
    if general.ok:
        seen.nm_general = parse_nmcli_general(general.stdout)
        wifi = seen.nm_general.get("wifi", "")
        case.check("nm_wifi", "NetworkManager's Wi-Fi radio enabled", CONFIRMED if wifi == "enabled" else ABSENT,
                   f"WIFI {wifi or '?'}, WIFI-HW {seen.nm_general.get('wifi_hw', '?')}", general.display)
        devices = probes.run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"], timeout=5)
        seen.wifi_devices = [row for row in parse_nmcli_devices(devices.stdout) if row["type"] == "wifi"]
        if seen.wifi_devices:
            first = seen.wifi_devices[0]
            case.check("wifi_device", "the Wi-Fi device is managed and connected",
                       CONFIRMED if first["state"] == "connected" else ABSENT,
                       "; ".join(f"{row['device']} {row['state']}" for row in seen.wifi_devices), devices.display)
    elif general.missing:
        case.limit("nmcli is not installed (package network-manager): NetworkManager's view was not read")
    if any(row["state"].startswith("unavailable") for row in seen.wifi_devices):
        seen.wpa, _ = common.systemctl_state("wpa_supplicant")


def _bluetooth(case: Case, seen: Observations) -> None:
    seen.bt_service, result = common.systemctl_state("bluetooth")
    if seen.bt_service != "active" and common.unit_loaded("bluetooth") is False:
        seen.bt_service = "not-installed"
    if seen.bt_service:
        case.check("bluetooth_service", "bluetooth service running", CONFIRMED if seen.bt_service == "active" else
                   ABSENT, f"bluetooth {seen.bt_service}", result.display)
    if seen.bt_service != "active" or not seen.adapters:
        return
    show = probes.run(["bluetoothctl", "show"], timeout=5)
    seen.bt_tool = not show.missing
    if show.missing:
        case.check("powered", "Bluetooth adapter powered on", TOOL_MISSING, "bluetoothctl (package bluez)",
                   show.display)
        return
    seen.bt_show = parse_bluetoothctl_show(show.stdout)
    powered = seen.bt_show.get("Powered", "")
    state = CONFIRMED if powered == "yes" else ABSENT if powered == "no" else INCONCLUSIVE
    case.check("powered", "Bluetooth adapter powered on", state,
               f"Powered {powered or '?'}, PowerState {seen.bt_show.get('PowerState', '?')}"
               if seen.bt_show else (show.problem() or "no answer from bluetoothd"), show.display)
