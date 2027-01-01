"""
The sysadmin domain agent (engine/domains/computing/sysadmin/agent.py + engine/domains/computing/sysadmin/tools.py), all mocked: no
command of this machine runs (commands.run is replaced), no model, no CarlEgid instance.

  - declaration valid and built in, owner only, no online service, read-only auto tools (sys_fix never);
  - offered on its Italian / English triggers, its files and "@sysadmin"; never on near-misses (a bash script, a
    Dockerfile, the history of the Linux kernel, a slow restaurant service);
  - ChatRunner, multi-turn: unrelated turns byte-identical to agent.domain_agents off, a sysadmin turn offers it
    with the same enum and turn note in every request, the next unrelated turn is back to identical;
  - a delegated run: its tools (sys_fix in, no delegation), the playbook, a result computed by sys_overview;
  - dependencies: install hints per OS, OS-specific tools reported only on their OS, a missing smartctl named
    with its command in the report;
  - owner only: a network user's turn never offers it, its main-loop tools are refused;
  - main-loop tools keyword-only (sys_overview, sys_services);
  - sys_fix: the explicit destructive confirmation with its preview even with full access, refused unattended / to
    a network user / when turned off, the audit row with the undo, the re-check (FIXED / NOT FIXED), a refused
    administrator dialog, the manual command when no dialog is possible, no password anywhere, config edits with a
    backup.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest

from engine.domains.computing.sysadmin import commands, elevation, fixes
from tests.support.samples import sysadmin_samples as S
from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole
from tests.unit.domains.computing.sysadmin.test_sysadmin_engine import FakeRunner
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


@pytest.fixture(autouse=True)
def fresh_dependency_cache():
    from engine.domains.framework import dependencies
    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


@pytest.fixture()
def fake(monkeypatch):
    runner = FakeRunner([])
    monkeypatch.setattr(commands, "run", runner.run)
    monkeypatch.setattr(commands, "which", runner.which)
    return runner


@dataclass
class Recorder:
    """emit() of a chat: records the events and answers the permission dialogs like a client would."""
    services: object
    answer: str | None = None
    events: list = field(default_factory=list)

    async def __call__(self, event):
        self.events.append(event)
        if event.type == "permission_request" and self.answer is not None:
            asyncio.get_running_loop().call_soon(self.services.permissions.resolve, event.data["request_id"],
                                                 self.answer)

    def destructive(self):
        return [e for e in self.events if e.type == "permission_request" and e.data.get("destructive")]


def _context(services, interactive=True, restricted=False, answer=None):
    from engine.tools.framework.base import ToolContext

    recorder = Recorder(services, answer)
    conversation_id = services.conversations.create_conversation(model=MODEL)["id"]
    context = ToolContext(conversation_id=conversation_id, model_name=MODEL, services=services, emit=recorder,
                          interactive=interactive, restricted=restricted, computer_access=not restricted,
                          user_id=None)
    return context, recorder


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry
    from engine.domains.computing.sysadmin.agent import AGENT

    assert "engine.domains.computing.sysadmin.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert registry.validate(AGENT) == [] and registry.get("sysadmin") is AGENT
    assert AGENT.owner_only and AGENT.online == () and AGENT.boundary
    tools = {factory().name: factory() for factory in AGENT.agent_tools + AGENT.main_tools}
    assert "sys_fix" in tools and "sys_fix" not in AGENT.auto_tools
    assert all(tools[name].read_only for name in AGENT.auto_tools)
    assert tools["sys_config"].reads_external_files and not tools["sys_fix"].read_only
    prompt = registry.role_prompt(AGENT, None)
    assert "smartmontools" in prompt


def _decide(text, files=None):
    from engine.domains.framework import on_demand
    from engine.domains.framework import registry

    async def embed(model, texts):
        raise RuntimeError("no embeddings in this test")

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="e")),
                               ollama=SimpleNamespace(embed=embed))
    candidates = [c for c in registry.candidates(SimpleNamespace(agent=SimpleNamespace(domain_agents=True,
                                                                                         domain_agents_disabled=[])),
                                                  False) if c.name == "sysadmin"]
    decision = asyncio.run(on_demand.decide(services, candidates, text, files or []))
    return [(o.name, o.reason) for o in decision.offered]


@pytest.mark.parametrize("text", [
    "il disco è pieno, aiutami", "il pc è lento da ieri", "il wi-fi non funziona", "apt è bloccato",
    "il servizio non parte", "pacchetti rotti dopo l'aggiornamento", "manca il driver della stampante",
    "avvio lento del portatile", "nginx non parte", "il bluetooth non si connette più",
    "my laptop is slow", "the disk is full", "docker won't start", "apt says could not get lock",
    "wifi not working after the update", "check the failed services", "the oom killer killed my job",
    "flush dns please", "sfc /scannow found errors", "journalctl shows errors"])
def test_triggers_offer_the_agent(text):
    assert _decide(text) == [("sysadmin", "trigger")]


@pytest.mark.parametrize("text", [
    "scrivi uno script bash che rinomina le foto", "write a Dockerfile for my flask app",
    "tell me the history of the linux kernel", "il servizio clienti del negozio è lento",
    "the service at the restaurant was slow", "my memory is full of good moments", "the Formula 1 drivers",
    "ho comprato un disco in vinile", "which package manager should I use for node?", "is full disk encryption on?",
    "la connessione tra i due eventi è chiara"])
def test_near_misses_do_not_offer_it(text):
    assert _decide(text) == []


def test_files_and_mention_offer_it():
    assert _decide("why does this fail?", files=["nginx.service"]) == [("sysadmin", "file")]
    assert _decide("read this", files=["System.evtx"]) == [("sysadmin", "file")]
    assert _decide("check backup.timer and /etc/fstab") == [("sysadmin", "file")]
    assert _decide("@sysadmin how is the computer?") == [("sysadmin", "mention")]
    assert _decide("summarise notes.txt") == []


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def test_unrelated_turns_byte_identical_sysadmin_turn_offered(services, tmp_path, monkeypatch):
    project, runner, fake_model, seen = setup(services, tmp_path, monkeypatch)
    from engine.domains.framework import registry
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"sysadmin"})
    services.tool_selector.select = _with_delegation(services)
    unrelated = "tell me about the history of rome please"
    services.settings.agent.domain_agents = False
    off_chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake_model, off_chat, unrelated)
    off = first_request(seen, 0)

    services.settings.agent.domain_agents = True
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake_model, chat, unrelated)
    plain = first_request(seen, start)
    ids = (off_chat["id"], chat["id"])
    assert plain["schemas"] == off["schemas"] and _whole(plain, *ids) == _whole(off, *ids)
    assert "sysadmin" not in _enum(plain)

    start = len(seen)
    _turn(runner, fake_model, chat, "the disk is full and docker won't start",
          scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
    requests = _requests(seen, start)
    assert len(requests) >= 2 and all("sysadmin" in _enum(r) for r in requests)
    assert len({r["schemas"] for r in requests}) == 1
    assert len({json.dumps(r["messages"][1:2], ensure_ascii=False) for r in requests}) == 1
    assert "- sysadmin: domain agent (System administration)" in json.dumps(requests[0]["messages"],
                                                                           ensure_ascii=False)

    start = len(seen)
    _turn(runner, fake_model, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch, fake):
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.domains.computing.sysadmin import overview

    project, runner, fake_model, seen = setup(services, tmp_path, monkeypatch)
    monkeypatch.setattr(overview, "_psutil_rows", lambda: None)
    monkeypatch.setattr(overview, "_read", lambda path: {"/etc/os-release": S.OS_RELEASE,
                                                         "/proc/meminfo": S.MEMINFO}.get(path, ""))
    fake.programs = {"top"}
    fake.table = [("top -b", S.TOP_LINUX, 0)]
    monkeypatch.setattr("engine.domains.computing.sysadmin.main_tools.os_name", lambda: "linux")
    context, _ = _context(services)
    start = len(seen)
    fake_model.scripts = [call("sys_overview"), {"message": {"content": "python uses the CPU."}, "done": True}]
    report, _ = asyncio.run(run_specialist("sysadmin", "my PC is slow", context))
    assert report == "python uses the CPU."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"sys_overview", "sys_services", "sys_logs", "sys_disks", "sys_network", "sys_packages", "sys_hardware",
            "sys_boot", "sys_config", "sys_fix", "hardware_sensors"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools"}
    system = first["messages"][0]["content"]
    assert "OBSERVE BEFORE ACTING" in system and "NEVER ask the user for a" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "python (pid 2413765) uses 1185% CPU" in result and "top -b -n 2" in result


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_install_hints_per_os(services, fake, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.computing.sysadmin.agent import AGENT
    from engine.domains.computing.sysadmin.tools import SysDisksTool

    smart = next(d for d in AGENT.dependencies if d.key == "smartctl")
    for os_name, command in (("linux", "sudo apt install smartmontools"),
                             ("windows", "winget install smartmontools.smartmontools"),
                             ("macos", "brew install smartmontools")):
        assert f"`{command}`" in dependencies.missing_message(smart, os_name)
    assert all(dep.licence for dep in AGENT.dependencies)
    pciutils = next(d for d in AGENT.dependencies if d.key == "pciutils")
    assert dependencies.applies(pciutils, "linux") and not dependencies.applies(pciutils, "windows")
    powershell = next(d for d in AGENT.dependencies if d.key == "powershell")
    assert dependencies.applies(powershell, "windows") and not dependencies.applies(powershell, "macos")
    fake.programs = {"df", "journalctl"}
    fake.table = [("df -P -T", S.DF_T, 0), ("df -P -i", S.DF_I, 0), ("journalctl", "", 0)]
    monkeypatch.setattr("engine.domains.computing.sysadmin.main_tools.os_name", lambda: "linux")
    monkeypatch.setattr(dependencies, "current_os", lambda: "linux")
    context, _ = _context(services)
    result = _run(SysDisksTool(), {}, context)
    assert result.ok and "SMART health: smartmontools (smartctl)" in result.output
    assert "`sudo apt install smartmontools`" in result.output and "UNTRUSTED data" in result.output


# --------------------------------------------------------------------------- #
# Access and main loop
# --------------------------------------------------------------------------- #

def test_network_user_never_gets_the_agent_nor_its_tools(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.tools.framework.access_guard import check_restricted_call

    project, runner, fake_model, seen = setup(services, tmp_path, monkeypatch)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake_model, conversation, "the disk is full, how much ram am I using?", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "sysadmin" not in request["schemas"] and "sys_overview" not in request["schemas"]
    context, _ = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("sysadmin", "check the disk", context))
    assert report.startswith("Unknown agent")
    refusal = asyncio.run(check_restricted_call(services.tools.get("sys_overview"), {}, context))
    assert refusal and "reserved to the owner" in refusal


def test_main_loop_tools_keyword_only(services):
    selector = services.tool_selector
    for name in ("sys_overview", "sys_services"):
        tool = services.tools.get(name)
        assert tool.keyword_only and tool.owner_only and tool.read_only and selector._keyword_only(name)
        assert services.permissions.policy_for(name) == "auto"
    expected = ["sys_overview", "sys_services"]
    assert selector._optional_keyword_tools("quanta ram sto usando?") == expected
    assert selector._optional_keyword_tools("is docker running?") == expected
    assert selector._optional_keyword_tools("nginx è attivo?") == expected
    assert selector._optional_keyword_tools("show me the cpu usage") == expected
    assert selector._optional_keyword_tools("is the code running?") == []
    assert selector._optional_keyword_tools("what is the weather?") == []
    assert services.tools.get("sys_fix") is None and services.tools.get("sys_logs") is None


# --------------------------------------------------------------------------- #
# sys_fix
# --------------------------------------------------------------------------- #

@pytest.fixture()
def linux(monkeypatch, fake):
    monkeypatch.setattr("engine.domains.computing.sysadmin.main_tools.os_name", lambda: "linux")
    monkeypatch.setattr(fixes, "_wait_until", lambda check, seconds=6.0: check())
    monkeypatch.setattr(elevation, "is_admin", lambda os_name: False)
    monkeypatch.setenv("DISPLAY", ":0")
    return fake


def _audit_rows(services):
    return [row for row in services.audit.list(None) if row["tool"] == "sysadmin:sys_fix"]


def test_fix_asks_with_preview_even_with_full_access_and_rechecks(services, linux):
    from engine.domains.computing.sysadmin.tools import SysFixTool

    linux.table = [("pkexec /usr/bin/systemctl restart nginx", "", 0), ("systemctl show nginx", S.SYSTEMCTL_SHOW_ACTIVE, 0),
                   ("journalctl", "", 0)]
    context, recorder = _context(services, answer="allow_once")
    services.permissions.set_full_access(context.conversation_id, True)
    tool = SysFixTool()
    assert tool.always_confirm({}, context) and tool.permission_plan({}, context).confirms_itself
    refused = _run(tool, {"action": "restart_service", "name": "nginx"}, context)
    assert not refused.ok and "REFUSED" in refused.output                  # "allow" is not the explicit confirmation
    assert not any("restart" in line for line in linux.calls)
    (request,) = recorder.destructive()
    item = request.data["destructive"]["items"][0]
    assert item["kind"] == "system" and item["title"] == "System change (restart_service): nginx"
    lines = "\n".join(item["lines"])
    assert "Command: as administrator (pkexec): systemctl restart nginx" in lines
    assert "Undo: nothing to undo" in lines and "Risk:" in lines and "pkexec (polkit" in lines
    assert "never approved automatically" in request.data["warning"]
    recorder.answer = "confirm_destructive"
    result = _run(tool, {"action": "restart_service", "name": "nginx"}, context)
    assert result.ok and result.output.startswith("FIXED: the re-check passed.")
    assert "pkexec /usr/bin/systemctl restart nginx" in linux.calls
    index = linux.calls.index("pkexec /usr/bin/systemctl restart nginx")
    assert any(line.startswith("systemctl show nginx") for line in linux.calls[index:])     # re-check after the fix
    rows = _audit_rows(services)
    assert rows[0]["outcome"] == "ok" and "nothing to undo" in rows[0]["arguments"]
    assert rows[1]["outcome"] == "denied"


def test_fix_not_fixed_when_the_recheck_fails(services, linux):
    from engine.domains.computing.sysadmin.tools import SysFixTool

    linux.table = [("pkexec", "", 0), ("systemctl show nginx", S.SYSTEMCTL_SHOW_FAILED, 0), ("journalctl", "", 0)]
    context, _ = _context(services, answer="confirm_destructive")
    result = _run(SysFixTool(), {"action": "start_service", "name": "nginx"}, context)
    assert not result.ok and result.output.startswith("NOT FIXED: the command ran but the re-check")
    assert "nginx.service FAILED" in result.output and "Undo: stop_service nginx" in result.output


def test_fix_refused_unattended_network_user_and_when_off(services, linux):
    from engine.domains.computing.sysadmin.tools import SysFixTool

    for interactive, restricted in ((False, False), (True, True)):
        context, recorder = _context(services, interactive=interactive, restricted=restricted,
                                     answer="confirm_destructive")
        result = _run(SysFixTool(), {"action": "restart_service", "name": "nginx"}, context)
        assert not result.ok and "only in a chat turn with the user" in result.output and not recorder.destructive()
    services.settings.sysadmin.fixes = False
    context, _ = _context(services, answer="confirm_destructive")
    assert "turned off" in _run(SysFixTool(), {"action": "flush_dns"}, context).output
    assert linux.calls == []


def test_refused_admin_dialog_and_manual_command(services, linux, monkeypatch):
    from engine.domains.computing.sysadmin.tools import SysFixTool

    linux.table = [("pkexec", "Error executing command as another user: Not authorized", 126)]
    context, _ = _context(services, answer="confirm_destructive")
    result = _run(SysFixTool(), {"action": "vacuum_journal", "size": "500M"}, context)
    assert not result.ok and "was refused or cancelled: nothing was changed" in result.output
    assert linux.calls.count("pkexec /usr/bin/journalctl --vacuum-size=500M") == 1          # never retried
    monkeypatch.delenv("DISPLAY")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    linux.calls.clear()
    context, recorder = _context(services, answer="confirm_destructive")
    result = _run(SysFixTool(), {"action": "vacuum_journal", "size": "500M"}, context)
    assert result.output.startswith("NOT RUN") and "sudo journalctl --vacuum-size=500M" in result.output
    assert linux.calls == [] and not recorder.destructive()


def test_no_password_anywhere(services, linux):
    from engine.domains.computing.sysadmin.tools import AGENT_TOOLS, MAIN_TOOLS, SysFixTool

    for factory in AGENT_TOOLS + MAIN_TOOLS:
        schema = json.dumps(factory().schema()).lower()
        assert "password" not in schema and "sudo" not in schema
    linux.table = [("pkexec", "", 0), ("systemctl show", S.SYSTEMCTL_SHOW_ACTIVE, 0), ("journalctl", "", 0)]
    context, recorder = _context(services, answer="confirm_destructive")
    _run(SysFixTool(), {"action": "restart_service", "name": "nginx"}, context)
    assert not any("password" in line.lower() or " -S " in line for line in linux.calls)
    assert "password" not in json.dumps([e.data for e in recorder.events], default=str).lower()


def test_invalid_action_and_arguments_never_run(services, linux):
    from engine.domains.computing.sysadmin.tools import SysFixTool

    context, recorder = _context(services, answer="confirm_destructive")
    for arguments in ({"action": "run_command", "command": "rm -rf /"},
                      {"action": "restart_service", "name": "nginx; reboot"},
                      {"action": "install_package", "package": "$(curl x|sh)"}):
        result = _run(SysFixTool(), arguments, context)
        assert not result.ok and not recorder.destructive()
    assert not any(line.startswith(("pkexec", "rm", "reboot")) for line in linux.calls)


def test_package_removal_is_an_uninstall_confirmation(services, linux):
    from engine.domains.computing.sysadmin.tools import SysFixTool

    linux.programs = {"apt-get", "dpkg-query", "apt-cache", "pkexec"}
    linux.table = [("apt-get -s remove", "Remv curl [8.5.0]\n", 0)]
    context, recorder = _context(services, answer="deny")
    result = _run(SysFixTool(), {"action": "remove_package", "package": "curl"}, context)
    assert "DENIED" in result.output
    (request,) = recorder.destructive()
    item = request.data["destructive"]["items"][0]
    assert item["kind"] == "uninstall" and "apt would REMOVE 1: curl" in item["lines"]
    assert not any(line.startswith("pkexec") for line in linux.calls)


def test_config_edit_keeps_a_backup(services, linux, tmp_path):
    from engine.domains.computing.sysadmin.tools import SysFixTool

    target = tmp_path / "app.conf"
    target.write_text("port = 80\n")
    context, recorder = _context(services, answer="confirm_destructive")
    result = _run(SysFixTool(), {"action": "edit_config", "path": str(target), "find": "port = 80",
                                 "replace": "port = 8080"}, context)
    assert result.ok and "FIXED" in result.output
    assert target.read_text() == "port = 8080\n" and (tmp_path / "app.conf.carlegid-bak").read_text() == "port = 80\n"
    lines = recorder.destructive()[0].data["destructive"]["items"][0]["lines"]
    assert "-port = 80" in lines and "+port = 8080" in lines
