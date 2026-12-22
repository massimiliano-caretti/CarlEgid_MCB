"""
The technician's cases after the webcam, end to end through the tools that already exist (DI26 extensions: no new
tool; the schemas are the same with the switch on or off), all recorded: commands.run replaced, recorded /sys and /proc trees, no model.

  - the switch off: sys_disks / sys_services / sys_network / sys_overview answer as before (no case), and no tool
    schema changes with the switch;
  - the sound through sys_hardware, the disk space through sys_disks, Wi-Fi through sys_network: the case's checks,
    the ranked causes, the typed fix, the offline kit's package names (nothing downloaded);
  - a failed user service through sys_services: restart_service (scope user) proposed, refused by sys_fix without the
    explicit confirmation, run after it; the next check is "resolved and verified" (the unit runs again);
  - a disk cleanup that needs root while the case is open: only the case's own proposed fix runs, after the
    confirmation (the space it frees first) and through the system's own dialog (pkexec); any other root fix, or
    no graphical session for the dialog, is the owner's sudo command, never run;
  - the narrower uses of the tools (sys_disks folders, sys_network with a target) are not cases;
  - sys_overview names the tool of the request's case; a case of another kind in the same chat is not verified.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.domains.computing.sysadmin import commands, elevation, fixes
from engine.domains.computing.sysadmin.technician import disk, host, probes, routing, store
from tests.support.samples import technician_cases_samples as S
from tests.support.samples import technician_samples as T
from tests.unit.domains.computing.sysadmin.test_sysadmin_engine import FakeRunner
from tests.unit.domains.computing.sysadmin.test_technician_audio import _table as audio_table
from tests.unit.domains.computing.sysadmin.test_technician_disk import CHILDREN, SIZES, SNAPS
from tests.unit.domains.computing.sysadmin.test_technician_disk import _table as disk_table
from tests.unit.domains.computing.sysadmin.test_technician_flow import Dialogs
from tests.unit.domains.computing.sysadmin.test_technician_radio import _table as radio_table
from tests.unit.agents.chat.test_workflow_examples import MODEL

USER_UNIT = "syncthing.service"


@pytest.fixture()
def machine(services, tmp_path, monkeypatch):
    """A recorded Ubuntu 24.04 machine, the switch on; each test fills the runner's table and the tree."""
    runner = FakeRunner([])
    monkeypatch.setattr(commands, "run", runner.run)
    monkeypatch.setattr(commands, "which", runner.which)
    root = tmp_path / "root"
    root.mkdir()
    state = SimpleNamespace(runner=runner, root=root, fs=S.case_fs(root))
    monkeypatch.setattr(probes, "Fs", lambda: state.fs)
    monkeypatch.setattr(host, "_read", lambda path: {"/etc/os-release": T.OS_RELEASE_NOBLE,
                                                     "/proc/sys/kernel/random/boot_id": "boot-1"}.get(path, ""))
    monkeypatch.setattr("engine.domains.computing.sysadmin.main_tools.os_name", lambda: "linux")
    monkeypatch.setattr(fixes, "_wait_until", lambda check, seconds=6.0: check())
    monkeypatch.setattr(elevation, "is_admin", lambda os_name: False)
    monkeypatch.setattr(disk, "folder_size", lambda fs, path, seconds=2.0: SIZES.get(path))
    monkeypatch.setattr(disk, "biggest", lambda fs, path, seconds: (CHILDREN.get(path, []), True, []))
    monkeypatch.setattr(disk, "file_size", lambda fs, path: SNAPS.get(path))
    services.settings.sysadmin.technician = True
    return state


def _context(services, dialogs, request, conversation_id=None):
    from engine.tools.framework.base import ToolContext

    conversation_id = conversation_id or services.conversations.create_conversation(model=MODEL)["id"]
    return ToolContext(conversation_id=conversation_id, model_name=MODEL, services=services, emit=dialogs,
                       interactive=True, restricted=False, computer_access=True,
                       delegation=SimpleNamespace(request_text=request))


def _tool(name):
    from engine.domains.computing.sysadmin import main_tools, tools

    return next(getattr(module, cls) for module in (tools, main_tools) for cls in dir(module)
                if getattr(getattr(module, cls), "name", None) == name and isinstance(getattr(module, cls), type))


def _call(name, arguments, context):
    return asyncio.run(_tool(name)().run(arguments, context))


def _service_table(running=False):
    unit = S.show(name=USER_UNIT, program="/usr/bin/syncthing", unit_type="simple",
                  **({"active": "active", "sub": "running", "result": "success", "status": "0"} if running else {}))
    return [("systemctl show syncthing", "Id=syncthing\nLoadState=not-found\nActiveState=inactive\n", 0),
            ("systemctl --user show syncthing", unit, 0), ("systemctl --user restart", "", 0),
            ("systemctl --user list-units", "" if running else f"{USER_UNIT} loaded failed failed Syncthing\n", 0),
            ("systemctl list-units", "", 0),
            ("journalctl --user -u syncthing", "syncthing: exiting with an unexpected error\n", 0),
            ("journalctl", "", 0), ("ss -H -tulpn", "", 0), ("dpkg -S", "syncthing: /usr/lib/systemd/user/x\n", 0)]


# --------------------------------------------------------------------------- #
# Switch off
# --------------------------------------------------------------------------- #

def test_switch_off_tools_answer_as_before_and_schemas_do_not_change(services, machine):
    names = ("sys_disks", "sys_services", "sys_network", "sys_overview", "sys_hardware", "sys_fix")
    on = [json.dumps(_tool(name)().schema()) for name in names]
    services.settings.sysadmin.technician = False
    machine.runner.table = disk_table()
    for name, request in (("sys_disks", "il disco è pieno"), ("sys_services", "il servizio nginx non parte"),
                          ("sys_hardware", "non sento nessun suono"), ("sys_overview", "il disco è pieno")):
        dialogs = Dialogs(services)
        result = _call(name, {}, _context(services, dialogs, request))
        assert "technician" not in result.output and dialogs.events == []
    assert not any("journalctl --disk-usage" in call or "pactl" in call for call in machine.runner.calls)
    assert [json.dumps(_tool(name)().schema()) for name in names] == on


# --------------------------------------------------------------------------- #
# The cases through their tools
# --------------------------------------------------------------------------- #

def test_sound_through_sys_hardware(services, machine):
    machine.runner.table = audio_table(sinks=S.pactl_sinks(analog_muted=True))
    S.sound_tree(machine.root, S.ASOUND_CARDS)
    dialogs = Dialogs(services)
    result = _call("sys_hardware", {}, _context(services, dialogs, "non sento nessun suono dalle casse del pc"))
    assert "[technician case: audio on Ubuntu 24.04.1 LTS" in result.output and "OUTCOME: DIAGNOSED" in result.output
    assert "system_volume" in result.output and "unmute" in result.output
    assert "Offline kit for this case (" in result.output and "--profile audio --profile firmware" in result.output
    assert dialogs.asked(destructive=False) == []                  # no capture, no consent: nothing plays
    statuses = [e.data.get("text", "") for e in dialogs.events if e.type == "status"]
    assert any("checking the sound" in text for text in statuses)


def test_disk_space_through_sys_disks_root_only_for_its_own_fix_and_through_the_system_dialog(services, machine,
                                                                                               monkeypatch):
    machine.runner.table = disk_table() + [("pkexec", "", 0)]
    (machine.root / "var/log").mkdir(parents=True)
    monkeypatch.setenv("DISPLAY", ":0")
    dialogs = Dialogs(services, destructive="confirm_destructive")
    context = _context(services, dialogs, "il disco è pieno, aiutami a liberare spazio")
    result = _call("sys_disks", {}, context)
    assert "[technician case: disk" in result.output and "OUTCOME: DIAGNOSED" in result.output
    assert 'call sys_fix {"action": "vacuum_journal", "size": "500M"}' in result.output
    assert "never deleted" in result.output and "--profile disk" in result.output

    # a root fix that is not the open case's proposed action: the owner's command, never run, no dialog
    other = _call("sys_fix", {"action": "clean_package_cache", "manager": "apt"}, context)
    assert other.output.startswith("NOT RUN") and "sudo apt-get clean" in other.output
    assert "never by CarlEgid while a technician case is open" in other.output
    assert not any(call.startswith("pkexec") for call in machine.runner.calls) and not dialogs.asked(True)

    # the case's own fix: the confirmation first (the space it frees on top), then the system's own dialog
    fixed = _call("sys_fix", {"action": "vacuum_journal", "size": "500M"}, context)
    (card,) = dialogs.asked(True)
    assert "frees about 3.4 GB: the oldest archived journal files" in json.dumps(card.data, ensure_ascii=False)
    assert "pkexec /usr/bin/journalctl --vacuum-size=500M" in machine.runner.calls
    assert "Administrator rights: pkexec (polkit administrator dialog)" in fixed.output
    assert "Technician: this was the disk case's fix" in fixed.output
    kept = store.load(services.settings.paths.data_dir, context.conversation_id)
    assert kept["applied"]["action"] == "vacuum_journal" and kept["applied"]["undo"].startswith("not reversible")
    plain = _call("sys_disks", {"mode": "folders", "path": str(machine.root)},
                  _context(services, Dialogs(services), "il disco è pieno"))
    assert "technician case" not in plain.output


def test_without_the_system_dialog_the_cases_root_fix_is_the_owners_command(services, machine, monkeypatch):
    machine.runner.table = disk_table() + [("pkexec", "", 0)]
    (machine.root / "var/log").mkdir(parents=True)
    for name in ("DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(name, raising=False)
    dialogs = Dialogs(services, destructive="confirm_destructive")
    context = _context(services, dialogs, "il disco è pieno, aiutami a liberare spazio")
    _call("sys_disks", {}, context)
    result = _call("sys_fix", {"action": "vacuum_journal", "size": "500M"}, context)
    assert result.output.startswith("NOT RUN") and "sudo journalctl --vacuum-size=500M" in result.output
    assert "no graphical session for its dialog" in result.output and "frees about 3.4 GB" in result.output
    assert not any(call.startswith(("pkexec", "journalctl --vacuum")) for call in machine.runner.calls)


def test_wifi_through_sys_network(services, machine):
    machine.runner.table = radio_table()
    S.radio_tree(machine.root, wifi_soft="1")
    result = _call("sys_network", {}, _context(services, Dialogs(services), "il wifi non funziona"))
    assert "[technician case: wifi" in result.output and "rfkill unblock wifi" in result.output
    assert "--profile network --profile firmware" in result.output
    assert not routing.takes("sys_network", {"target": "example.org"}) and not routing.takes("sys_network",
                                                                                             {"port": 80})
    assert routing.takes("sys_disks", {"mode": "free_space"}) and not routing.takes("sys_disks", {"mode": "folders"})


def test_user_service_restarted_after_confirmation_and_verified(services, machine):
    machine.runner.table = _service_table()
    for path in ("usr/bin/syncthing",):
        (machine.root / path).parent.mkdir(parents=True, exist_ok=True)
        (machine.root / path).write_text("")
    dialogs = Dialogs(services)
    context = _context(services, dialogs, "il servizio syncthing continua a crashare")
    first = _call("sys_services", {}, context)
    assert "[technician case: service" in first.output and "OUTCOME: DIAGNOSED" in first.output
    call = {"action": "restart_service", "name": USER_UNIT, "scope": "user"}
    assert f"call sys_fix {json.dumps(call)}" in first.output
    refused = _call("sys_fix", call, context)
    assert not refused.ok and not any("--user restart" in line for line in machine.runner.calls)
    dialogs.destructive = "confirm_destructive"
    fixed = _call("sys_fix", call, context)
    assert any(line == f"systemctl --user restart {USER_UNIT}" for line in machine.runner.calls), fixed.output
    kept = store.load(services.settings.paths.data_dir, context.conversation_id)
    assert kept["cause"] == "exit_failure" and kept["applied"]["action"] == "restart_service"

    machine.runner.table = _service_table(running=True)
    again = _call("sys_services", {}, context)
    assert "OUTCOME: RESOLVED AND VERIFIED" in again.output
    assert "fix run earlier in this chat: restart_service" in again.output


def test_overview_hint_and_a_case_of_another_kind(services, machine):
    machine.runner.table = disk_table()
    overview = _call("sys_overview", {}, _context(services, Dialogs(services), "il disco è pieno"))
    assert "[technician: this request is a disk case: call sys_disks" in overview.output
    unrelated = _call("sys_overview", {}, _context(services, Dialogs(services), "tell me about rome"))
    assert "[technician:" not in unrelated.output

    machine.runner.table = audio_table(sinks=S.pactl_sinks(analog_muted=True))
    S.sound_tree(machine.root, S.ASOUND_CARDS)
    context = _context(services, Dialogs(services), "non sento nessun suono dalle casse del pc")
    store.save(services.settings.paths.data_dir, context.conversation_id,
               {"kind": "webcam", "cause": "busy", "failed_check": "capture", "applied": {"action": "end_process",
                                                                                         "outcome": "ok"}})
    result = _call("sys_hardware", {}, context)
    assert "OUTCOME: DIAGNOSED" in result.output and "fix run earlier" not in result.output
    assert store.load(services.settings.paths.data_dir, context.conversation_id)["kind"] == "audio"


# --------------------------------------------------------------------------- #
# Routing: the symptoms are cases, the questions and other subjects are not
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, tool, kind", [
    ("non sento nessun suono dalle casse del pc", "sys_hardware", "audio"),
    ("the sound comes out of the speakers instead of the headphones", "sys_hardware", "audio"),
    ("only Dummy Output in the sound settings", "", "audio"),
    ("il disco è pieno", "sys_disks", "disk"), ("No space left on device when I save", "", "disk"),
    ("what is taking all the disk space?", "sys_disks", "disk"), ("/home is full", "", "disk"),
    ("il servizio nginx non parte", "sys_services", "service"),
    ("Failed to start myapp.service", "sys_services", "service"),
    ("il wifi non funziona", "sys_network", "wifi"), ("the wifi shows no networks", "", "wifi"),
    ("il bluetooth non si accende", "", "bluetooth"),
    ("my bluetooth headphones don't work", "sys_hardware", "audio"),
    ("my bluetooth headphones don't work", "sys_network", "bluetooth"),
    ("il video generato non ha audio", "", ""), ("how does PipeWire work?", "", ""),
    ("what is wifi?", "", ""), ("the web service failed to respond", "", ""),
    ("come funziona una webcam UVC? spiegamelo in breve", "", ""), ("tell me about the history of rome", "", ""),
    ("the disk space chart is full of colours", "", ""),
])
def test_routing_of_the_new_cases(text, tool, kind):
    assert routing.case_for(text, "", tool) == kind
