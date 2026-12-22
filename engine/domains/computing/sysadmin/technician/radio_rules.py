"""
The Wi-Fi and Bluetooth cases, part 2: the rules. From the observations (radio.py) to the likely causes, each with
its evidence, the check that tells it apart and, when there is one, the typed fix.

  virtual_machine   a VM has no radio of its own (the host's Wi-Fi reaches it as Ethernet)
  adapter_missing   no wireless device on the bus at all (disabled in the BIOS, a switch that removes it, none fitted)
  driver_missing    the device is on the bus but no driver is bound / no interface appeared (a module not loaded,
                    Broadcom's out-of-tree driver)
  firmware          the kernel could not load the adapter's firmware: the package of this release
  secure_boot       an out-of-tree wireless module refused by the module signature check (only with that evidence)
  rfkill_hard       the radio is switched off in hardware (a switch, an Fn key, the BIOS): no command turns it on
  rfkill_soft       the radio is switched off in software: rfkill unblock (the owner's command; root only when
                    /dev/rfkill is closed to this user)
  nm_down           Wi-Fi: NetworkManager is not running (restart: the owner's command, root)
  nm_radio_off      Wi-Fi: NetworkManager's Wi-Fi switch is off while no rfkill block exists
  unmanaged         Wi-Fi: NetworkManager does not manage the device (netplan / a configuration says so)
  unavailable       Wi-Fi: the device is unavailable (wpa_supplicant not running, or the driver not ready)
  not_connected     Wi-Fi: the adapter works but no network is connected (choosing one is the owner's)
  service_down      Bluetooth: the bluetooth service is not running (restart: root), or BlueZ is not installed
  powered_off       Bluetooth: the adapter is powered off (bluetoothctl power on: the owner's command)
"""

from __future__ import annotations

from engine.domains.computing.sysadmin.technician import actions, common
from engine.domains.computing.sysadmin.technician.evidence import CONFIRMED, DIAGNOSED, Case, Hypothesis
from engine.domains.computing.sysadmin.technician.radio import BROADCOM_STA, BT_FIRMWARE, WIFI_FIRMWARE, Observations

FAILED_CHECK = {"virtual_machine": "adapter", "adapter_missing": "adapter", "driver_missing": "adapter",
                "firmware": "adapter", "secure_boot": "", "rfkill_hard": "rfkill", "rfkill_soft": "rfkill",
                "nm_down": "networkmanager", "nm_radio_off": "nm_wifi", "unmanaged": "wifi_device",
                "unavailable": "wifi_device", "not_connected": "wifi_device", "service_down": "bluetooth_service",
                "powered_off": "powered"}
NO_FAULT = {"wifi": "the Wi-Fi adapter works and is connected: a problem beyond it (gateway, DNS, the Internet) is "
                    "sys_network's",
            "bluetooth": "the Bluetooth adapter is on and its service runs: pair or connect the device from the "
                         "Bluetooth settings (bluetoothctl devices lists the known ones)"}
UNDECIDED = "no cause stands out: the checks are above; say what the system shows (no networks, no adapter, an error)"


def diagnose(case: Case, seen: Observations) -> None:
    case.hypotheses = [item for item in (rule(case, seen) for rule in RULES) if item is not None]
    common.finish(case, FAILED_CHECK, NO_FAULT[seen.radio], UNDECIDED)
    if case.top is None and case.state_of("adapter") != CONFIRMED:
        case.outcome, case.next_step = DIAGNOSED, UNDECIDED


def verify(case: Case, earlier: dict) -> None:
    common.verify(case, earlier)


def _label(seen: Observations) -> str:
    return "Wi-Fi" if seen.radio == "wifi" else "Bluetooth"


def _virtual(host: dict) -> bool:
    return host.get("virtualization") not in ("", "none", None)


# --------------------------------------------------------------------------- #
# The rules (each returns a Hypothesis or None)
# --------------------------------------------------------------------------- #

def _virtual_machine(case: Case, seen: Observations) -> Hypothesis | None:
    if seen.adapters or seen.devices or not _virtual(case.target):
        return None
    return Hypothesis("virtual_machine", f"this is a virtual machine ({case.target['virtualization']}): it has no "
                      f"{_label(seen)} adapter of its own", 80, [f"systemd-detect-virt: "
                                                                  f"{case.target['virtualization']}",
                                                                  f"no {_label(seen)} device on its buses"],
                      tells_apart="the host's network reaches the VM as Ethernet; a USB adapter can be passed "
                      "through to it in the VM's settings")


def _adapter_missing(case: Case, seen: Observations) -> Hypothesis | None:
    if seen.adapters or seen.devices or _virtual(case.target):
        return None
    return Hypothesis("adapter_missing", f"no {_label(seen)} hardware is seen at all", 65,
                      [f"no {_label(seen)} adapter, no wireless device on the PCI / USB buses"],
                      tells_apart="the BIOS setting of the wireless card, an airplane / wireless switch that removes "
                      "the device, a USB adapter plugged in: then lspci / lsusb list it")


def _driver_missing(case: Case, seen: Observations) -> Hypothesis | None:
    if seen.adapters or not seen.devices:
        return None
    unbound = [d for d in seen.devices if not d.get("driver")]
    if not unbound:
        return None
    evidence = [f"{d['name']}: no driver bound ({d['bus']})" for d in unbound]
    action = None
    for device in unbound:
        for module in device.get("modules", []):
            if not seen.loaded.get(module, True):
                try:
                    action = actions.build("load_kernel_module", module=module.replace("-", "_")).to_dict()
                except actions.ActionError:
                    continue
                evidence.append(f"module {module} offered for it is NOT loaded")
                break
        if action:
            break
    against = []
    if action is None and any("broadcom" in d["name"].lower() for d in unbound) and seen.radio == "wifi":
        action = common.install_action(case.target, BROADCOM_STA)
        evidence.append("a Broadcom chip: its driver (wl) is outside the kernel, packaged as "
                        + " / ".join(BROADCOM_STA))
        if action is None:
            against.append("no Broadcom driver package of this release in the local apt index")
    return Hypothesis("driver_missing", f"the {_label(seen)} device is on the bus but has no working driver",
                      85 if action else 70, evidence, against,
                      tells_apart="after it, `lspci -nnk` shows 'Kernel driver in use' and an interface appears",
                      action=action)


def _firmware(case: Case, seen: Observations) -> Hypothesis | None:
    lines = seen.kernel.get("wifi_firmware" if seen.radio == "wifi" else "bt_firmware", [])
    if not lines:
        return None
    action = common.install_action(case.target, WIFI_FIRMWARE if seen.radio == "wifi" else BT_FIRMWARE)
    against = [] if action else ["no firmware package of this release found in the local apt index"]
    return Hypothesis("firmware", f"the {_label(seen)} adapter's firmware was not loaded", 85 if not seen.adapters
                      else 55, [f"kernel: {line}" for line in lines[:3]], against,
                      tells_apart="after installing the firmware and a reboot, the kernel log loads it and the "
                      "adapter appears", action=action)


def _secure_boot(case: Case, seen: Observations) -> Hypothesis | None:
    lines = seen.kernel.get("signature", [])
    if not lines or seen.adapters:
        return None
    return Hypothesis("secure_boot", "an out-of-tree wireless module is refused by Secure Boot's module signature "
                      "check", 60, [f"kernel: {line}" for line in lines[:3]],
                      tells_apart="`mokutil --sb-state` and the DKMS key enrolled (mokutil --list-enrolled); the "
                      "owner enrols it at the next boot (MOK manager)")


def _rfkill_hard(case: Case, seen: Observations) -> Hypothesis | None:
    if not seen.hard_blocked:
        return None
    return Hypothesis("rfkill_hard", f"the {_label(seen)} radio is switched off in hardware", 90,
                      [f"rfkill {item['name']}: hard blocked" for item in seen.rfkill if item["hard"]],
                      tells_apart="the laptop's wireless switch, its Fn + radio key (airplane mode) or the BIOS "
                      "setting turns it on; no command can")


def _rfkill_soft(case: Case, seen: Observations) -> Hypothesis | None:
    if not seen.soft_blocked or seen.hard_blocked:
        return None
    radio = "wifi" if seen.radio == "wifi" else "bluetooth"
    return Hypothesis("rfkill_soft", f"the {_label(seen)} radio is switched off in software (airplane mode or the "
                      "system menu)", 85, [f"rfkill {item['name']}: soft blocked" for item in seen.rfkill
                                           if item["soft"]],
                      tells_apart="the system menu's Wi-Fi / Bluetooth / airplane switch does the same",
                      action=actions.build("rfkill_unblock", radio=radio,
                                           needs_root=not seen.rfkill_writable).to_dict())


def _nm_down(case: Case, seen: Observations) -> Hypothesis | None:
    if seen.radio != "wifi" or seen.nm in ("", "active", "not-installed") or not seen.adapters:
        return None
    against = [f"systemd-networkd is {seen.networkd}: this machine may manage its network without NetworkManager"] \
        if seen.networkd == "active" else []
    return Hypothesis("nm_down", "NetworkManager is not running: nothing manages the Wi-Fi", 50 if against else 80,
                      [f"systemctl is-active NetworkManager: {seen.nm}"], against,
                      tells_apart="`systemctl status NetworkManager` says active and the Wi-Fi networks appear",
                      action=actions.build("restart_service", name="NetworkManager", scope="system").to_dict())


def _nm_radio_off(case: Case, seen: Observations) -> Hypothesis | None:
    if seen.radio != "wifi" or seen.nm_general.get("wifi") != "disabled" or seen.soft_blocked or seen.hard_blocked:
        return None
    return Hypothesis("nm_radio_off", "NetworkManager's Wi-Fi switch is off", 80,
                      [f"nmcli general: WIFI {seen.nm_general.get('wifi')}"],
                      tells_apart="the system menu's Wi-Fi switch does the same",
                      action=actions.build("wifi_radio_on").to_dict())


def _device_state(case: Case, seen: Observations) -> Hypothesis | None:
    if seen.radio != "wifi" or not seen.wifi_devices or seen.soft_blocked or seen.hard_blocked:
        return None
    if seen.nm_general.get("wifi") == "disabled":
        return None
    row = seen.wifi_devices[0]
    state = row["state"]
    if state.startswith("unmanaged"):
        return Hypothesis("unmanaged", f"NetworkManager does not manage {row['device']}", 70,
                          [f"nmcli device status: {row['device']} unmanaged"],
                          tells_apart="netplan's renderer (/etc/netplan/*.yaml: renderer NetworkManager) or "
                          "unmanaged-devices in /etc/NetworkManager/conf.d: read them with sys_config")
    if state.startswith("unavailable"):
        action = None
        if seen.wpa and seen.wpa != "active":
            action = actions.build("restart_service", name="wpa_supplicant", scope="system").to_dict()
        return Hypothesis("unavailable", f"{row['device']} is unavailable to NetworkManager", 70 if action else 55,
                          [f"nmcli device status: {row['device']} unavailable"]
                          + ([f"wpa_supplicant {seen.wpa}"] if seen.wpa else []),
                          tells_apart="wpa_supplicant active and the device 'disconnected' (ready) in nmcli",
                          action=action)
    if state.startswith("disconnected"):
        return Hypothesis("not_connected", f"the Wi-Fi adapter works but {row['device']} is not connected to a "
                          "network", 45, [f"nmcli device status: {row['device']} disconnected"],
                          tells_apart="choose the network and its password in the system menu (nmcli device wifi "
                          "list shows the ones in range); a wrong password shows in the journal of NetworkManager")
    return None


def _service_down(case: Case, seen: Observations) -> Hypothesis | None:
    if seen.radio != "bluetooth" or seen.bt_service in ("", "active") or not seen.adapters:
        return None
    if seen.bt_service == "not-installed":
        action = common.install_action(case.target, ("bluez",))
        return Hypothesis("service_down", "BlueZ (the bluetooth service) is not installed", 80,
                          ["systemctl: no bluetooth.service"], [] if action else
                          ["bluez is not in this release's local apt index"],
                          tells_apart="`systemctl status bluetooth` exists and is active after the install",
                          action=action)
    action = actions.build("restart_service", name="bluetooth", scope="system").to_dict()
    return Hypothesis("service_down", "the bluetooth service is not running", 80,
                      [f"systemctl is-active bluetooth: {seen.bt_service}"],
                      tells_apart="`systemctl status bluetooth` says active; bluetoothctl show answers",
                      action=action)


def _powered_off(case: Case, seen: Observations) -> Hypothesis | None:
    if seen.radio != "bluetooth" or seen.bt_show.get("Powered") != "no" or seen.soft_blocked or seen.hard_blocked:
        return None
    return Hypothesis("powered_off", "the Bluetooth adapter is powered off", 80,
                      [f"bluetoothctl show: Powered no, PowerState {seen.bt_show.get('PowerState', '?')}"],
                      tells_apart="the system menu's Bluetooth switch does the same",
                      action=actions.build("bluetooth_power_on").to_dict())


RULES = (_virtual_machine, _adapter_missing, _driver_missing, _firmware, _secure_boot, _rfkill_hard, _rfkill_soft,
         _nm_down, _nm_radio_off, _device_state, _service_down, _powered_off)
