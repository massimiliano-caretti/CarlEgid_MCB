"""
The Linux technician end to end through the tools that already exist (DI26: no new tool), all
recorded: commands.run replaced, a recorded /sys tree, no model, no camera.

  - the switch off: sys_hardware answers as before, no case, no dialog; the tool schemas are the same either way;
  - the webcam held by another program: sys_hardware runs the case (progress in the chat, the minimal capture only
    after the owner's consent in the permission dialog), proposes end_process through sys_fix; sys_fix refuses the
    fix without the explicit confirmation (nothing killed), runs it after it; the next check verifies: "resolved and
    verified" only when the first failing check and the capture pass;
  - root is never run while a case is open for a fix that is not the case's own allowed proposal: sys_fix returns
    the owner's sudo command (no pkexec, no dialog), and without an open case it behaves as before;
  - resumed after a reboot: the verification runs, the fix is never run again;
  - unattended or network user: no consent asked, no capture, the limit said;
  - ChatRunner, multi-turn: with the switch on, an unrelated turn is byte-identical to the switch off and the
    owner's natural request ("Sono su Ubuntu e la webcam è collegata, ma l'app non la vede") offers sysadmin in every
    request of its turn; an informative question about webcams does not.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest

from engine.domains.computing.sysadmin import commands, elevation, fixes
from engine.domains.computing.sysadmin.technician import host, probes, store
from tests.support.samples import technician_samples as T
from tests.unit.domains.computing.sysadmin.test_sysadmin_engine import FakeRunner
from tests.unit.domains.computing.sysadmin.test_technician_webcam import FakeFs, _uvc_table, _uvc_tree
from tests.unit.agents.chat.test_workflow_examples import MODEL

REQUEST = "Sono su Ubuntu e la webcam è collegata, ma l'app non la vede"


@dataclass
class Dialogs:
    """emit() of a chat: records the events; answers plain dialogs and destructive confirmations separately."""
    services: object
    plain: str | None = "allow_once"
    destructive: str | None = "allow_once"            # not the explicit confirmation: refused
    events: list = field(default_factory=list)

    async def __call__(self, event):
        self.events.append(event)
        if event.type != "permission_request":
            return
        answer = self.destructive if event.data.get("destructive") else self.plain
        if answer is not None:
            asyncio.get_running_loop().call_soon(self.services.permissions.resolve, event.data["request_id"], answer)

    def asked(self, destructive: bool) -> list:
        return [e for e in self.events if e.type == "permission_request" and bool(e.data.get("destructive"))
                == destructive]


@pytest.fixture()
def machine(services, tmp_path, monkeypatch):
    """A Linux machine with a UVC webcam held by cheese (pid 4242), the switch on."""
    runner = FakeRunner(_uvc_table() + [("--stream-mmap", "VIDIOC_STREAMON: Device or resource busy", 1),
                                        ("kill -TERM 4242", "", 0)])
    monkeypatch.setattr(commands, "run", runner.run)
    monkeypatch.setattr(commands, "which", runner.which)
    root = tmp_path / "root"
    _uvc_tree(root)
    state = SimpleNamespace(runner=runner, boot="boot-1",
                            fs=FakeFs(root, holders=[probes.Holder(4242, "cheese", "/dev/video0", own=True)]))
    monkeypatch.setattr(probes, "Fs", lambda: state.fs)
    monkeypatch.setattr(host, "_read", lambda path: {"/etc/os-release": T.OS_RELEASE_NOBLE,
                                                     "/proc/sys/kernel/random/boot_id": state.boot}.get(path, ""))
    monkeypatch.setattr("engine.domains.computing.sysadmin.main_tools.os_name", lambda: "linux")
    monkeypatch.setattr(fixes, "_wait_until", lambda check, seconds=6.0: check())
    monkeypatch.setattr(fixes, "_process_info", lambda os_name, pid: ("cheese", False))
    monkeypatch.setattr(elevation, "is_admin", lambda os_name: False)
    monkeypatch.setattr("engine.core.platform.os_support.pid_alive", lambda pid: False)
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    services.settings.sysadmin.technician = True
    return state


def _context(services, dialogs, interactive=True, restricted=False, conversation_id=None):
    from engine.tools.framework.base import ToolContext

    conversation_id = conversation_id or services.conversations.create_conversation(model=MODEL)["id"]
    return ToolContext(conversation_id=conversation_id, model_name=MODEL, services=services, emit=dialogs,
                       interactive=interactive, restricted=restricted, computer_access=not restricted,
                       delegation=SimpleNamespace(request_text=REQUEST))


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def _hardware(context):
    from engine.domains.computing.sysadmin.tools import SysHardwareTool

    return _run(SysHardwareTool(), {}, context)


def _fix(context, arguments):
    from engine.domains.computing.sysadmin.tools import SysFixTool

    return _run(SysFixTool(), arguments, context)


# --------------------------------------------------------------------------- #
# Switch off
# --------------------------------------------------------------------------- #

def test_switch_off_is_the_old_sys_hardware_and_the_schemas_do_not_change(services, machine):
    from engine.domains.computing.sysadmin.tools import SysFixTool, SysHardwareTool

    on = (json.dumps(SysHardwareTool().schema()), json.dumps(SysFixTool().schema()))
    services.settings.sysadmin.technician = False
    dialogs = Dialogs(services)
    result = _hardware(_context(services, dialogs))
    assert "[sys_hardware on Linux]" in result.output and "technician case" not in result.output
    assert dialogs.events == [] and not any("--stream-mmap" in call for call in machine.runner.calls)
    assert (json.dumps(SysHardwareTool().schema()), json.dumps(SysFixTool().schema())) == on


# --------------------------------------------------------------------------- #
# The webcam case end to end
# --------------------------------------------------------------------------- #

def test_busy_webcam_diagnosed_fixed_after_confirmation_and_verified(services, machine):
    dialogs = Dialogs(services)
    context = _context(services, dialogs)
    first = _hardware(context)
    assert first.ok and "[technician case: webcam on Ubuntu 24.04.1 LTS" in first.output
    assert "OUTCOME: DIAGNOSED" in first.output and "1. another program is using the camera (score 95/100)" in \
        first.output
    assert 'call sys_fix {"action": "end_process", "pid": 4242}' in first.output
    (consent,) = dialogs.asked(destructive=False)                  # the capture's consent, the existing dialog
    assert consent.data["tool"] == "sys_hardware" and consent.data["arguments"] == {"capture": "/dev/video0"}
    assert "nothing is saved" in consent.data["summary"] and "/dev/null" in consent.data["warning"]
    statuses = [e.data.get("text", "") for e in dialogs.events if e.type == "status"]
    assert len(statuses) >= 3 and any("ranking the likely causes" in text for text in statuses)
    assert "--stream-to=/dev/null" in " ".join(machine.runner.calls)

    # the fix: never without the explicit confirmation
    refused = _fix(context, {"action": "end_process", "pid": 4242})
    assert not refused.ok and "REFUSED" in refused.output
    assert not any(call.startswith("kill") for call in machine.runner.calls)
    dialogs.destructive = "confirm_destructive"
    fixed = _fix(context, {"action": "end_process", "pid": 4242})
    assert fixed.ok and fixed.output.startswith("FIXED") and "kill -TERM 4242" in machine.runner.calls
    kept = store.load(services.settings.paths.data_dir, context.conversation_id)
    assert kept["cause"] == "busy" and kept["applied"]["outcome"] == "ok" and kept["consent"] is True

    # the verification: the same checks and the capture again, no new consent dialog
    machine.fs._holders = []
    machine.runner.table = _uvc_table() + [("--stream-mmap", "", 0)]
    asked = len(dialogs.asked(destructive=False))
    again = _hardware(context)
    assert "OUTCOME: RESOLVED AND VERIFIED" in again.output
    assert "fix run earlier in this chat: end_process (ok)" in again.output
    assert "minimal capture: confirmed" in again.output and len(dialogs.asked(destructive=False)) == asked
    rows = [row for row in services.audit.list(None) if row["tool"] == "sysadmin:technician"]
    assert len(rows) == 2 and all(set(json.loads(row["arguments"])) == {"case", "cause", "machine"} for row in rows)
    assert [row["summary"] for row in rows][::-1] == ["diagnosed", "resolved and verified"]


def test_root_is_never_run_while_a_case_is_open(services, machine):
    machine.runner.table += [("pkexec", "", 0)]
    dialogs = Dialogs(services, destructive="confirm_destructive")
    context = _context(services, dialogs)
    _hardware(context)                                              # opens the case (busy)
    result = _fix(context, {"action": "vacuum_journal", "size": "500M"})
    assert result.output.startswith("NOT RUN") and "sudo journalctl --vacuum-size=500M" in result.output
    assert "never by CarlEgid while a technician case is open" in result.output
    assert not any(call.startswith("pkexec") for call in machine.runner.calls) and not dialogs.asked(True)
    other = _context(services, dialogs)                             # a chat without a case: as before
    _fix(other, {"action": "vacuum_journal", "size": "500M"})
    assert any(call.startswith("pkexec") for call in machine.runner.calls) and dialogs.asked(True)


def test_resumed_after_a_reboot_verifies_and_never_reruns_the_fix(services, machine):
    dialogs = Dialogs(services, destructive="confirm_destructive")
    context = _context(services, dialogs)
    _hardware(context)
    _fix(context, {"action": "end_process", "pid": 4242})
    kills = sum(call.startswith("kill") for call in machine.runner.calls)
    machine.boot, machine.fs._holders = "boot-2", []
    machine.runner.table = _uvc_table() + [("--stream-mmap", "", 0)]
    later = _context(services, dialogs, conversation_id=context.conversation_id)
    result = _hardware(later)
    assert "the computer was restarted since the fix was proposed" in result.output
    assert "OUTCOME: RESOLVED AND VERIFIED" in result.output
    assert sum(call.startswith("kill") for call in machine.runner.calls) == kills


def test_unattended_and_network_users_get_no_capture(services, machine):
    for interactive, restricted in ((False, False), (True, True)):
        dialogs = Dialogs(services)
        result = _hardware(_context(services, dialogs, interactive=interactive, restricted=restricted))
        assert "not run: it opens the camera, which needs the owner's consent" in result.output
        assert "the capture test was not run (no consent)" in result.output and dialogs.asked(False) == []
    assert not any("--stream-mmap" in call for call in machine.runner.calls)
    refused = _fix(_context(services, Dialogs(services, destructive="confirm_destructive"), interactive=False),
                   {"action": "end_process", "pid": 4242})
    assert not refused.ok and not any(call.startswith("kill") for call in machine.runner.calls)


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn: routing with the switch on
# --------------------------------------------------------------------------- #

def test_chat_routing_switch_on_is_identical_for_unrelated_turns(services, tmp_path, monkeypatch):
    from engine.domains.framework import registry
    from tests.unit.agents.chat.test_agents_turns import first_request, setup
    from tests.unit.domains.computing.sysadmin.test_sysadmin_agent import _with_delegation
    from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole

    project, runner, fake_model, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"sysadmin"})
    services.tool_selector.select = _with_delegation(services)
    unrelated = "tell me about the history of rome please"
    services.settings.sysadmin.technician = False
    off_chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake_model, off_chat, unrelated)
    off = first_request(seen, 0)
    _turn(runner, fake_model, off_chat, REQUEST)
    assert "sysadmin" not in _enum(first_request(seen, len(seen) - 1))

    services.settings.sysadmin.technician = True
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake_model, chat, unrelated)
    plain = first_request(seen, start)
    ids = (off_chat["id"], chat["id"])
    assert plain["schemas"] == off["schemas"] and _whole(plain, *ids) == _whole(off, *ids)

    start = len(seen)
    _turn(runner, fake_model, chat, REQUEST)
    requests = _requests(seen, start)
    assert requests and all("sysadmin" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
    start = len(seen)                                   # an informative question (a new chat: no follow-up)
    _turn(runner, fake_model, services.conversations.create_conversation(model=MODEL),
          "come funziona una webcam UVC? spiegamelo in breve")
    assert "sysadmin" not in _enum(first_request(seen, start))
