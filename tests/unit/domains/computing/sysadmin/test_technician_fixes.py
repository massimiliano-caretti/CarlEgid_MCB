"""
The technician's fixes that sys_fix runs (DI26, the owner's OK of 2026-12-22: new action values of sys_fix), all on
recorded outputs and recorded /sys trees (commands.run replaced: nothing of this machine is changed or even started).

  - each new action (audio_output, alsa_unmute, rfkill_unblock, radio_on, reset_service, unmask_service,
    daemon_reload): its exact argv, its undo, whether it needs root, the name checked against what the probes find
    now (an unknown sink, an absent switch, a radio not blocked, a hardware block, a unit not masked... is refused
    before anything runs) and the re-check, which passes only when the probe that showed the problem passes;
  - the disk cleanups show the space they free first; a snap revision in use is never removed;
  - every technician kind that names a sys_fix call names one sys_fix plans with the arguments it gives;
  - sys_fix: the new actions refused with the switch off and outside an interactive chat, never run without the
    owner's explicit confirmation; a whole Wi-Fi case: rfkill_unblock confirmed, run, its undo kept, and the next
    check "resolved and verified".
"""

from __future__ import annotations

import pytest

from engine.domains.computing.sysadmin import commands, fixes
from engine.domains.computing.sysadmin.technician import actions, probes, store
from tests.support.samples import technician_cases_samples as S
from tests.unit.domains.computing.sysadmin.test_sysadmin_engine import FakeRunner
from tests.unit.domains.computing.sysadmin.test_technician_audio import _table as audio_table
from tests.unit.domains.computing.sysadmin.test_technician_cases_flow import _call, _context, machine  # noqa: F401
from tests.unit.domains.computing.sysadmin.test_technician_flow import Dialogs
from tests.unit.domains.computing.sysadmin.test_technician_radio import _table as radio_table


@pytest.fixture()
def runner(monkeypatch, tmp_path):
    fake = FakeRunner([])
    monkeypatch.setattr(commands, "run", fake.run)
    monkeypatch.setattr(commands, "which", fake.which)
    monkeypatch.setattr(fixes, "_wait_until", lambda check, seconds=6.0: check())
    fake.root = tmp_path / "root"
    fake.root.mkdir()
    fake.closed = False
    views = {False: S.case_fs(fake.root), True: S.case_fs(fake.root, closed=("/dev/rfkill",))}   # before the patch
    monkeypatch.setattr(probes, "Fs", lambda: views[fake.closed])
    return fake


def _plan(action, **args):
    return fixes.plan("linux", action, {"action": action, **args})


def _refused(action, why, **args):
    with pytest.raises(fixes.FixError, match=why):
        _plan(action, **args)


def _changes(runner):
    """The commands that would change something (none may run while a plan is built or re-checked)."""
    return [line for line in runner.calls if probes.refusal(line.split()) != ""]


# --------------------------------------------------------------------------- #
# Sound
# --------------------------------------------------------------------------- #

def test_audio_output_with_pactl(runner):
    runner.table = audio_table(info=S.pactl_info(S.HDMI))
    plan = _plan("audio_output", name=S.ANALOG)
    assert plan.steps == [["pactl", "set-default-sink", S.ANALOG]] and not plan.admin
    assert plan.undo == f"pactl set-default-sink {S.HDMI}"
    assert plan.changes == ("the sound goes to Built-in Audio Analog Stereo instead of GA104 High Definition Audio "
                            "Controller Digital Stereo (HDMI)")
    assert not plan.recheck()[0]                                       # still HDMI
    runner.table = audio_table(info=S.pactl_info(S.ANALOG))
    passed, report = plan.recheck()
    assert passed and "default output now: Built-in Audio Analog Stereo" in report.render()
    _refused("audio_output", "already the default", name=S.ANALOG)
    _refused("audio_output", "not one of the outputs", name="alsa_output.usb-headset")
    _refused("audio_output", "name: the output", name="-x; rm -rf /")
    assert _changes(runner) == []


def test_audio_output_with_wpctl_takes_the_node_id(runner):
    runner.table = [row for row in audio_table() if not row[0].startswith("pactl")] + [
        ("wpctl status", S.WPCTL_STATUS, 0), ("wpctl get-volume", S.WPCTL_VOLUME_MUTED, 0),
        ("wpctl inspect", S.WPCTL_INSPECT, 0)]
    plan = _plan("audio_output", name="62")
    assert plan.steps == [["wpctl", "set-default", "62"]] and plan.undo == "wpctl set-default 65"
    _refused("audio_output", "not one of the outputs", name=S.HDMI)


def test_alsa_unmute_on_the_default_outputs_card(runner):
    runner.table = audio_table(amixer=S.AMIXER_SPEAKER_OFF)
    plan = _plan("alsa_unmute", name="Speaker")
    assert plan.steps == [["amixer", "-c", "1", "-q", "sset", "Speaker", "unmute"]] and not plan.admin
    assert plan.undo == "amixer -c 1 -q sset Speaker mute" and plan.target == "card 1 Speaker"
    assert not plan.recheck()[0]
    _refused("alsa_unmute", "already on", name="Master")
    _refused("alsa_unmute", "has no playback switch", name="Bass")
    runner.table = audio_table(amixer=S.AMIXER_ON)
    assert plan.recheck()[0]
    assert _changes(runner) == []


# --------------------------------------------------------------------------- #
# Wi-Fi and Bluetooth
# --------------------------------------------------------------------------- #

def test_rfkill_unblock_needs_root_only_when_rfkill_is_closed(runner):
    S.radio_tree(runner.root, wifi_soft="1")
    plan = _plan("rfkill_unblock", name="wifi")
    assert plan.steps == [["rfkill", "unblock", "wifi"]] and not plan.admin and plan.undo == "rfkill block wifi"
    assert not plan.recheck()[0]
    runner.closed = True
    rooted = _plan("rfkill_unblock", name="wlan")
    assert rooted.admin and rooted.undo == "sudo rfkill block wifi"
    _refused("rfkill_unblock", "not blocked in software", name="bluetooth")
    _refused("rfkill_unblock", "wifi or bluetooth", name="eth0")
    (runner.root / "sys/class/rfkill/rfkill0/soft").write_text("0\n")
    assert plan.recheck()[0]


def test_rfkill_hard_block_is_never_a_command(runner):
    S.radio_tree(runner.root, wifi_soft="1", wifi_hard="1")
    _refused("rfkill_unblock", "switched off in hardware", name="wifi")


def test_radio_on_wifi_and_bluetooth(runner):
    S.radio_tree(runner.root)
    runner.table = radio_table(general=S.NMCLI_GENERAL_RADIO_OFF, bt_show=S.bluetoothctl_show(powered="no"))
    wifi = _plan("radio_on", name="wifi")
    assert wifi.steps == [["nmcli", "radio", "wifi", "on"]] and wifi.undo == "nmcli radio wifi off"
    bluetooth = _plan("radio_on", name="bluetooth")
    assert bluetooth.steps == [["bluetoothctl", "power", "on"]] and not bluetooth.admin
    assert bluetooth.undo == "bluetoothctl power off"
    assert not wifi.recheck()[0] and not bluetooth.recheck()[0]
    runner.table = radio_table()
    assert wifi.recheck()[0] and bluetooth.recheck()[0]
    _refused("radio_on", "not disabled", name="wifi")
    _refused("radio_on", "already powered", name="bluetooth")
    runner.table = radio_table(bt_show=S.BLUETOOTHCTL_NO_CONTROLLER)
    _refused("radio_on", "no Bluetooth adapter answers", name="bluetooth")
    assert _changes(runner) == []


def test_radio_on_waits_for_the_rfkill_unblock(runner):
    S.radio_tree(runner.root, bt_soft="1")
    runner.table = radio_table(bt_show=S.bluetoothctl_show(powered="no"))
    _refused("radio_on", "rfkill_unblock bluetooth first", name="bluetooth")


# --------------------------------------------------------------------------- #
# systemd units
# --------------------------------------------------------------------------- #

def _unit(runner, user=False, **show):
    scope = "systemctl --user show" if user else "systemctl show"
    runner.table = [(scope, S.show(**show), 0)]


def test_reset_service_system_needs_root_and_user_does_not(runner):
    _unit(runner, result="start-limit-hit")
    plan = _plan("reset_service", name="nginx.service")
    assert plan.steps == [["systemctl", "reset-failed", "nginx.service"], ["systemctl", "restart", "nginx.service"]]
    assert plan.admin and plan.undo.startswith("nothing to undo")
    assert not plan.recheck()[0]
    _unit(runner, active="active", sub="running", result="success")
    assert plan.recheck()[0]
    _refused("reset_service", "nothing to reset", name="nginx.service")
    _unit(runner, user=True, name="syncthing.service")
    user = _plan("reset_service", name="syncthing.service", scope="user")
    assert not user.admin and user.steps[0] == ["systemctl", "--user", "reset-failed", "syncthing.service"]
    _refused("reset_service", "scope: system or user", name="nginx.service", scope="root")
    runner.table = [("systemctl show", S.NOT_FOUND_SHOW, 0)]
    _refused("reset_service", "there is no unit", name="webapp.service")
    assert _changes(runner) == []


def test_unmask_service_and_its_undo(runner):
    _unit(runner, load="masked", active="inactive", sub="dead", result="success")
    plan = _plan("unmask_service", name="nginx.service")
    assert plan.steps == [["systemctl", "unmask", "nginx.service"]] and plan.admin
    assert plan.undo == "sudo systemctl mask nginx.service" and "on purpose" in plan.risk
    _unit(runner, active="inactive", sub="dead", result="success")
    assert plan.recheck()[0]
    _refused("unmask_service", "is not masked", name="nginx.service")


def test_daemon_reload_only_when_the_unit_needs_it(runner):
    _unit(runner, reload="yes")
    plan = _plan("daemon_reload", name="nginx.service")
    assert plan.steps == [["systemctl", "daemon-reload"]] and plan.admin and plan.target == "systemd (system)"
    assert not plan.recheck()[0]
    _unit(runner, reload="no")
    assert plan.recheck()[0]
    _refused("daemon_reload", "does not need a daemon-reload", name="nginx.service")
    _refused("daemon_reload", "name: the unit")


def test_the_technicians_fixes_are_linux_only():
    with pytest.raises(fixes.FixError, match="Linux technician"):
        fixes.plan("windows", "radio_on", {"name": "wifi"})


# --------------------------------------------------------------------------- #
# The disk cleanups: the space first; never the snap revision in use
# --------------------------------------------------------------------------- #

def test_review_puts_the_space_freed_first(runner, monkeypatch):
    from engine.domains.computing.sysadmin.technician import disk, fix_plans

    runner.table = [("journalctl --disk-usage", S.JOURNAL_DISK_USAGE, 0), ("apt-get -s autoremove",
                                                                           S.APT_AUTOREMOVE, 0),
                    ("dpkg-query -W", S.AUTOREMOVE_SIZES, 0), ("snap list --all", S.SNAP_LIST_ALL, 0)]
    monkeypatch.setattr(disk, "folder_size", lambda fs, path, seconds=2.0: 2 * S.GIB if "apt" in path else None)
    monkeypatch.setattr(disk, "file_size", lambda fs, path: 300 * 1024 ** 2 if "firefox_4173" in path else None)
    plan = fixes.Plan("vacuum_journal", "500M", [], True, "the oldest journal files are deleted", "", "", None)
    assert fix_plans.review("linux", plan, {}).changes.startswith("frees about 3.4 GB: the oldest")
    plan = fixes.Plan("clean_package_cache", "apt", [], True, "apt's files are deleted", "", "", None)
    assert fix_plans.review("linux", plan, {}).changes.startswith("frees about 2.0 GB: ")
    plan = fixes.Plan("autoremove_packages", "apt", [], True, "unused packages go", "", "", None)
    assert fix_plans.review("linux", plan, {}).changes.startswith("frees about 134.2 MB: ")
    plan = fixes.Plan("remove_package", "firefox rev 4173", [], True, "x", "", "", None)
    assert fix_plans.review("linux", plan, {"package": "firefox", "revision": "4173"}).changes.startswith(
        "frees about 300.0 MB: ")
    with pytest.raises(fixes.FixError, match="never removed this way"):
        fix_plans.review("linux", plan, {"package": "firefox", "revision": "4259"})
    other = fixes.Plan("flush_dns", "DNS cache", [], False, "forgotten", "", "", None)
    assert fix_plans.review("linux", other, {}).changes == "forgotten"


# --------------------------------------------------------------------------- #
# The technician's kinds and the sys_fix calls they name
# --------------------------------------------------------------------------- #

def test_every_proposed_sys_fix_call_is_a_sys_fix_action_with_its_arguments():
    from engine.domains.computing.sysadmin.tool_schemas import FIX_OPERATIONS

    built = [actions.build("set_default_sink", sink=S.ANALOG, previous=S.HDMI),
             actions.build("alsa_unmute", card=1, control="Speaker"),
             actions.build("rfkill_unblock", radio="wlan", needs_root=True), actions.build("wifi_radio_on"),
             actions.build("bluetooth_power_on"), actions.build("restart_service", name="bluetooth"),
             actions.build("reset_and_restart", name="nginx.service"),
             actions.build("unmask_service", name="nginx.service", scope="user"),
             actions.build("daemon_reload", name="nginx.service"), actions.build("clean_package_cache"),
             actions.build("vacuum_journal", size="500M"), actions.build("autoremove_packages", packages=["x"]),
             actions.build("remove_snap_revision", snap="firefox", revision="4173")]
    for action in built:
        call = action.via_args
        assert call["action"] in fixes.ACTIONS and action.via == f"sys_fix {actions._json(call)}", action.kind
        assert set(call) - {"action"} <= set(FIX_OPERATIONS[call["action"]].args["properties"]), action.kind
        assert action.kind in actions.ROOT_BY_OWNER or not action.needs_root, action.kind
    assert built[2].via_args == {"action": "rfkill_unblock", "name": "wifi"}
    # the root kinds the owner did not allow stay the owner's commands
    for kind, params in (("load_kernel_module", {"module": "btusb"}), ("add_user_to_group", {"user": "owner",
                                                                                           "group": "audio"}),
                         ("stop_service", {"name": "apache2"}), ("reinstall_package", {"package": "nginx"})):
        action = actions.build(kind, **params)
        assert action.needs_root and action.via == "" and kind not in actions.ROOT_BY_OWNER


# --------------------------------------------------------------------------- #
# sys_fix
# --------------------------------------------------------------------------- #

def test_switch_off_and_unattended_runs_refuse_the_new_actions(services, machine):
    S.radio_tree(machine.root, wifi_soft="1")
    dialogs = Dialogs(services, destructive="confirm_destructive")
    services.settings.sysadmin.technician = False
    off = _call("sys_fix", {"action": "rfkill_unblock", "name": "wifi"}, _context(services, dialogs, "wifi"))
    assert not off.ok and "sysadmin.technician" in off.output
    services.settings.sysadmin.technician = True
    from engine.tools.framework.base import ToolContext
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    unattended = ToolContext(conversation_id="c-unattended", model_name=MODEL, services=services, emit=dialogs,
                             interactive=False, restricted=False, computer_access=True)
    refused = _call("sys_fix", {"action": "rfkill_unblock", "name": "wifi"}, unattended)
    assert not refused.ok and "REFUSED" in refused.output
    assert not any("rfkill" in call for call in machine.runner.calls) and not dialogs.asked(True)


def test_wifi_case_unblocked_after_confirmation_with_its_undo_and_verified(services, machine, monkeypatch):
    machine.runner.table = radio_table()
    S.radio_tree(machine.root, wifi_soft="1")
    real_run = machine.runner.run

    def run(argv, timeout=20.0, input=None, shown=""):
        if list(argv)[:3] == ["rfkill", "unblock", "wifi"]:      # the recorded radio switch follows the command
            (machine.root / "sys/class/rfkill/rfkill0/soft").write_text("0\n")
        return real_run(argv, timeout, input, shown)

    monkeypatch.setattr(commands, "run", run)
    machine.runner.table += [("rfkill unblock", "", 0)]
    dialogs = Dialogs(services)
    context = _context(services, dialogs, "il wifi non funziona")
    first = _call("sys_network", {}, context)
    call = {"action": "rfkill_unblock", "name": "wifi"}
    assert "OUTCOME: DIAGNOSED" in first.output and f"call sys_fix {actions._json(call)}" in first.output
    refused = _call("sys_fix", call, context)                     # not the explicit confirmation: nothing runs
    assert not refused.ok and not any(line.startswith("rfkill") for line in machine.runner.calls)
    dialogs.destructive = "confirm_destructive"
    fixed = _call("sys_fix", call, context)
    assert fixed.ok and fixed.output.startswith("FIXED") and "rfkill unblock wifi" in machine.runner.calls
    assert "Undo: rfkill block wifi" in fixed.output and "Technician: this was the wifi case's fix" in fixed.output
    kept = store.load(services.settings.paths.data_dir, context.conversation_id)
    assert kept["applied"] == {**kept["applied"], "action": "rfkill_unblock", "outcome": "ok",
                               "undo": "rfkill block wifi"}
    again = _call("sys_network", {}, context)
    assert "OUTCOME: RESOLVED AND VERIFIED" in again.output and "fix run earlier in this chat: rfkill_unblock" in \
        again.output
    rows = [row for row in services.audit.list(None) if row["tool"] == "sysadmin:sys_fix"]
    assert any("rfkill block wifi" in row["arguments"] for row in rows)
