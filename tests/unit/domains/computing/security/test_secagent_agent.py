"""
The "security" domain agent in the framework (engine/domains/computing/security/agent.py, engine/domains/computing/security/tools.py):

  - the declaration is valid and built in; offered on its Italian / English triggers, its file formats and
    "@security"; near-miss sentences with everyday words are not offered;
  - ChatRunner, multi-turn: an unrelated turn is byte-identical to agent.domain_agents off; a matching turn offers it
    with the same enum and turn note in every request; the next unrelated turn is back to identical;
  - network users: never offered, never run, the main-loop sec_audit refused;
  - sec_audit is keyword-only and "auto"; scans and program runs always ask (always_confirm), never "auto";
  - a delegated run: its own tools (delegate_task only for its sysadmin helper), the playbook, a computed result;
  - dependencies: the install command per OS, the best tool per OS, "not installed" without running anything;
  - online services with consent: no contact before the OK, refused in an unattended turn; for the password check
    nothing beyond the 5-character prefix leaves; the database download then offline matching;
  - the home network scan refuses public addresses before anything runs; nothing overwrites a file.
"""

from __future__ import annotations

import asyncio
import json
import zipfile
from types import SimpleNamespace

import httpx
import pytest

from engine.domains.computing.security.probe import Output
from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary, this_turn
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole
from tests.unit.domains.computing.security.test_secagent_engine import ENTRIES, NMAP_XML, FakeProbe, make_db
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


@pytest.fixture(autouse=True)
def fresh_dependencies():
    from engine.domains.framework import dependencies
    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


def _agent():
    from engine.domains.framework import registry
    return registry.get("security")


def _context(services, conversation_id=None, interactive=True, restricted=False, events=None, user_id=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        if events is not None:
            events.append(event)

    if conversation_id is None:
        conversation_id = services.conversations.create_conversation(model=MODEL)["id"]
    return ToolContext(conversation_id=conversation_id, model_name=MODEL, services=services, emit=emit,
                       interactive=interactive, restricted=restricted, user_id=user_id)


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def _grant(services, context, service):
    from engine.domains.framework import online
    online.store_of(services).grant(context.user_id, context.conversation_id, service, online.SCOPE_CHAT)


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry
    from engine.agents.delegation.helpers import helper_problems

    assert "engine.domains.computing.security.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    agent = _agent()
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    assert helper_problems(registry.all_agents()) == []
    tools = {factory().name: factory() for factory in agent.agent_tools + agent.main_tools}
    assert set(agent.auto_tools) <= set(tools) and all(tools[name].read_only or name == "sec_vulns"
                                                       for name in agent.auto_tools)
    assert not set(agent.auto_tools) & {"sec_malware", "sec_hardening", "sec_netscan", "sec_password", "sec_vulndb"}
    assert all(tool.owner_only for tool in tools.values())
    assert all(service.consent for service in agent.online) and {s.key for s in agent.online} == {"osv", "hibp"}
    assert len(agent.description) < 140 and agent.boundary
    assert len(agent.tools) + len(agent.agent_tools) <= 20


def test_sysadmin_helper_declared_and_skipped_when_off():
    """security.md declares sysadmin as its helper; a run gets it only while the sysadmin agent is on."""
    from engine.agents.delegation.helpers import helpers_for
    from engine.domains.computing.security.agent import AGENT

    assert AGENT.can_call == ("sysadmin",) and "sysadmin" in AGENT.boundary

    def context(disabled):
        settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=disabled,
                                                         nested_delegation=True))
        return SimpleNamespace(services=SimpleNamespace(settings=settings), restricted=False, user_id=None,
                               delegation_depth=0, agent_label="")

    assert helpers_for(AGENT, context([])) == ["sysadmin"]
    assert helpers_for(AGENT, context(["sysadmin"])) == []


def _decide(text, files=None):
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "security"]

    async def broken(model, texts):
        raise RuntimeError("no embedding model: only the deterministic matches")

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=broken))
    return asyncio.run(decide(services, candidates, text, files=files))


@pytest.mark.parametrize("text", [
    "fai un controllo di sicurezza del mio computer", "quali porte in ascolto ci sono?", "il firewall è attivo?",
    "fai una scansione antivirus della cartella Download", "ci sono porte aperte sul mio pc?",
    "controlla le vulnerabilità note del progetto", "credo che mi hanno hackerato", "ho un virus nel computer",
    "run a security audit of this laptop", "which open ports are exposed?", "scan my home network",
    "was my password leaked? check have i been pwned", "is full disk encryption on?", "harden ssh on my server",
    "check CVE-2024-3094 on this machine", "is LUKS enabled on my disk?"])
def test_offered_on_triggers(text):
    assert [(o.name, o.reason) for o in _decide(text).offered] == [("security", "trigger")]


def test_every_declared_trigger_offers_it():
    for trigger in _agent().triggers:
        if trigger.startswith("re:"):
            continue
        decision = _decide(f"una domanda / a question: {trigger} today?")
        assert [o.name for o in decision.offered] == ["security"], trigger


def test_offered_on_files_and_mention():
    assert _decide("what is in this file?", files=["sshd_config"]).offered[0].reason == "file"
    assert _decide("read home_nmap.xml please").offered[0].reason == "file"
    assert _decide("open it", files=["results.sarif"]).offered[0].reason == "file"
    assert _decide("open it", files=["lynis-report.dat"]).offered[0].reason == "file"
    assert _decide("@security hello").offered[0].reason == "mention"


@pytest.mark.parametrize("text", [
    "la sicurezza sul lavoro è importante", "the security guard was at the door", "il virus dell'influenza gira",
    "giornata porte aperte all'università", "ho dimenticato la password del wifi", "the flu virus spread quickly",
    "my phone password is too long", "the vulnerability of the elderly in winter", "la porta di casa è aperta",
    "fai lo scan di questo documento", "encryption of the message in a spy novel", "ho installato un nuovo router",
    "a cve in the climbing wall", "the luks of the dress", "metti in sicurezza la scala"])
def test_near_misses_not_offered(text):
    assert _decide(text).offered == []


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def test_unrelated_turns_byte_identical_relevant_turns_offered(services, tmp_path, monkeypatch):
    from engine.domains.framework import registry

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"security"})
    services.tool_selector.select = _with_delegation(services)
    unrelated = "tell me about the history of rome please"
    services.settings.agent.domain_agents = False
    off_chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, off_chat, unrelated)
    off = first_request(seen, 0)

    services.settings.agent.domain_agents = True
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    plain = first_request(seen, start)
    ids = (off_chat["id"], chat["id"])
    assert plain["schemas"] == off["schemas"] and _whole(plain, *ids) == _whole(off, *ids)
    assert "security" not in _enum(plain)

    for message, reason in (("fai un controllo di sicurezza del mio computer", "trigger"),
                            ("read home_nmap.xml and tell me", "file"),
                            ("@security is my laptop ok?", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("security" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        notes = [[m["content"] for m in r["messages"] if "## Agents available" in str(m.get("content"))]
                 for r in requests]
        assert all(n for n in notes) and len({n[-1] for n in notes}) == 1 and message in notes[0][-1]
        assert "- security: domain agent (Security): defensive security" in notes[0][-1]
        run = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run["id"]) if e.get("type") == "on_demand_agents")
        assert decision["offered"][0]["name"] == "security" and decision["offered"][0]["reason"] == reason

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)
    assert "Agents available for this request" not in json.dumps(this_turn(after["messages"], unrelated))


def test_network_user_never_gets_the_agent_nor_its_main_tool(services, tmp_path, monkeypatch):
    from engine.domains.framework import registry
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.tools.framework.access_guard import check_restricted_call

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "il mio firewall è attivo? fai un controllo di sicurezza del computer",
          user_id="lan-user", restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "domain agent (Security" not in json.dumps(request["messages"]) and '"security"' not in request["schemas"]
    assert "sec_audit" not in request["schemas"]
    registry.install(services)
    tool = services.tools.get("sec_audit")
    assert tool.keyword_only and tool.owner_only
    network = _context(services, "c", restricted=True)
    assert "reserved to the owner" in asyncio.run(check_restricted_call(tool, {}, network))
    report, _ = asyncio.run(run_specialist("security", "audit", _context(services, restricted=True)))
    assert report.startswith("Unknown agent")


def test_main_loop_tool_keyword_only_and_policies(services):
    from engine.domains.framework import registry

    registry.install(services)
    selector = services.tool_selector
    assert selector._keyword_only("sec_audit")
    for text in ("il firewall è attivo?", "is my firewall on", "il mio disco è cifrato?", "bitlocker è attivo",
                 "disk encryption status"):
        assert "sec_audit" in selector._optional_keyword_tools(text.lower()), text
    for text in ("what is the weather?", "a fire wall in the garden", "il disco di Vasco", "encryption in Python"):
        assert "sec_audit" not in selector._optional_keyword_tools(text.lower())
    assert services.permissions.policy_for("sec_audit") == "auto"
    assert services.permissions.policy_for("sec_read") == "auto"
    for name in ("sec_malware", "sec_hardening", "sec_netscan", "sec_password", "sec_vulndb"):
        assert services.permissions.policy_for(name) != "auto", name


def test_scans_and_runs_always_confirmed(services):
    from engine.domains.computing.security.tools import SecHardeningTool, SecMalwareTool, SecNetScanTool, SecPasswordTool

    context = _context(services)
    assert SecNetScanTool().always_confirm({"action": "scan", "target": "192.168.1.0/24"}, context)
    assert not SecNetScanTool().always_confirm({"action": "networks"}, context)
    assert SecMalwareTool().always_confirm({"action": "scan", "path": "/tmp"}, context)
    assert not SecMalwareTool().always_confirm({"action": "status"}, context)
    assert SecHardeningTool().always_confirm({"action": "lynis"}, context)
    password = SecPasswordTool()
    assert password.redact_arguments({"password": "hunter2"}, context) == {"password": "••••••"}
    assert password.remote_destination({}, context).startswith("Have I Been Pwned")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.domains.computing.security import main_tools as sec_main

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    monkeypatch.setattr(sec_main, "PROBE_FACTORY", lambda: FakeProbe(
        "linux", files={"/etc/ufw/ufw.conf": "ENABLED=no\n"}))
    context = _context(services)
    start = len(seen)
    fake.scripts = [call("sec_audit", checks=["firewall"]),
                    {"message": {"content": "Your firewall is off."}, "done": True}]
    report, _ = asyncio.run(run_specialist("security", "is my firewall on?", context))
    assert report == "Your firewall is off."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"sec_audit", "sec_read", "sec_vulns", "sec_vulndb", "sec_malware", "sec_hardening", "sec_netscan",
            "sec_password", "generate_sbom"} <= tools
    assert not tools & {"delegate_parallel", "find_tools"}
    # the sysadmin agent is built in: its only helper (nested delegation, depth 1) applies the fixes
    from engine.domains.computing.security.agent import AGENT as SECURITY
    assert SECURITY.can_call == ("sysadmin",) and "delegate_task" in tools
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Security" agent' in system and "## Method (Security)" in system
    assert "No offensive action" in system and "Have I Been Pwned" in system and "Nmap" in system
    assert "Your scope: defensive security" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "No active firewall (ufw is installed but disabled)" in result and "sudo ufw enable" in result


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_missing_messages_per_os_and_best_tool_per_os():
    from engine.domains.framework import dependencies

    for dep in _agent().dependencies:
        for os_name in dep.oses or ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            command = dependencies.install_command(dep, os_name)
            assert command and f"`{command}`" in text and "Do not install it yourself" in text and dep.licence in text
    deps = {d.key: d for d in _agent().dependencies}
    assert dependencies.install_command(deps["nmap"], "windows") == "winget install Insecure.Nmap"
    assert dependencies.install_command(deps["clamav"], "macos") == "brew install clamav"
    assert dependencies.applies(deps["defender"], "windows") and not dependencies.applies(deps["defender"], "linux")
    assert not dependencies.applies(deps["clamav"], "windows") and not dependencies.applies(deps["rkhunter"], "macos")


def test_programs_missing_say_not_installed_and_run_nothing(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.computing.security import main_tools as sec_main
    from engine.domains.computing.security.tools import SecHardeningTool, SecMalwareTool, SecNetScanTool

    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    probe = FakeProbe("linux")
    monkeypatch.setattr(sec_main, "PROBE_FACTORY", lambda: probe)
    context = _context(services)
    out = _run(SecNetScanTool(), {"action": "scan", "target": "192.168.1.0/24"}, context)
    assert not out.ok and "Nmap is not installed" in out.output and "sudo apt install nmap" in out.output
    out = _run(SecMalwareTool(), {"action": "scan", "path": str(context.workspace)}, context)
    assert not out.ok and "ClamAV is not installed" in out.output
    out = _run(SecHardeningTool(), {"action": "lynis"}, context)
    assert not out.ok and "Lynis is not installed" in out.output
    assert probe.ran == []


# --------------------------------------------------------------------------- #
# Home network scan
# --------------------------------------------------------------------------- #

def test_public_target_refused_before_anything_runs(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.computing.security import main_tools as sec_main
    from engine.domains.computing.security.tools import SecNetScanTool

    probe = FakeProbe("linux")
    monkeypatch.setattr(sec_main, "PROBE_FACTORY", lambda: probe)
    monkeypatch.setattr(dependencies, "_program", lambda target: "/usr/bin/nmap")
    for target in ("8.8.8.8", "scanme.nmap.org", "1.2.3.0/24", "10.0.0.0/8"):
        out = _run(SecNetScanTool(), {"action": "scan", "target": target}, _context(services))
        assert not out.ok and out.output.startswith("ERROR: Scan refused") and "Nothing was sent" in out.output
    assert probe.ran == []


def test_home_scan_runs_fixed_profile_and_saves_xml(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.computing.security import main_tools as sec_main
    from engine.domains.computing.security.tools import SecNetScanTool

    probe = FakeProbe("linux", {"/usr/bin/nmap -sT -sV": NMAP_XML,
                                "ip -o -4 addr show": "2: wlo1 inet 192.168.1.108/24 brd 192.168.1.255",
                                "ip neigh": "192.168.1.1 dev wlo1 lladdr aa:bb:cc:dd:ee:ff REACHABLE"})
    monkeypatch.setattr(sec_main, "PROBE_FACTORY", lambda: probe)
    monkeypatch.setattr(dependencies, "_program", lambda target: "/usr/bin/nmap")
    context = _context(services)
    networks = json.loads(_run(SecNetScanTool(), {"action": "networks"}, context).output)
    assert networks["networks"] == ["192.168.1.0/24"] and networks["known_devices"][0]["address"] == "192.168.1.1"
    first = _run(SecNetScanTool(), {"action": "scan", "target": "192.168.1.0/24", "profile": "services"}, context)
    second = _run(SecNetScanTool(), {"action": "scan", "target": "192.168.1.0/24", "profile": "services"}, context)
    assert first.ok and probe.ran[-1][:4] == ["/usr/bin/nmap", "-sT", "-sV", "--version-light"]
    data = json.loads(first.output)
    assert data["program"] == "nmap" and data["summary"]["warning"] == 2 and data["hosts"][0]["vendor"] == "TP-Link"
    assert first.files[0] != second.files[0] and first.files[0].parent == context.workspace / "outputs"


# --------------------------------------------------------------------------- #
# Online services with consent
# --------------------------------------------------------------------------- #

def test_password_check_sends_only_the_prefix_after_consent(services, monkeypatch):
    from engine.domains.computing.security.agent import HIBP
    from engine.domains.computing.security import tools as sec_tools
    from engine.domains.computing.security.tools import SecPasswordTool

    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, text="1E4C9B93F3F0682250B6CF8331B7EE68FD8:42\r\nABC:0\r\n")

    monkeypatch.setattr(sec_tools, "TRANSPORT", httpx.MockTransport(handler))
    unattended = _context(services, interactive=False)
    out = _run(SecPasswordTool(), {"password": "password"}, unattended)
    assert not out.ok and "has not allowed it yet" in out.output and seen == []          # no contact before the OK
    context = _context(services)
    _grant(services, context, HIBP)
    out = _run(SecPasswordTool(), {"password": "password"}, context)
    assert out.ok and json.loads(out.output)["times_seen"] == 42 and json.loads(out.output)["exposed"]
    request = seen[0]
    assert str(request.url) == "https://api.pwnedpasswords.com/range/5BAA6"
    assert request.content == b"" and request.headers["Add-Padding"] == "true"
    sent = str(request.url) + json.dumps(dict(request.headers))
    assert "1E4C9B93" not in sent and "password" not in sent.lower().replace("pwnedpasswords", "")
    assert "1E4C9B93" not in out.output and "5BAA6" not in out.output and '"password"' not in out.output
    out = _run(SecPasswordTool(), {"sha1": "0" * 40}, context)
    assert json.loads(out.output)["exposed"] is False and str(seen[-1].url).endswith("/range/00000")


def test_password_dialog_shown_in_interactive_turn(services, monkeypatch):
    from engine.domains.computing.security import tools as sec_tools
    from engine.domains.computing.security.tools import SecPasswordTool

    seen = []
    monkeypatch.setattr(sec_tools, "TRANSPORT", httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200)))
    events = []
    context = _context(services, events=events)

    async def scenario():
        task = asyncio.create_task(SecPasswordTool().run({"password": "x"}, context))
        for _ in range(200):
            await asyncio.sleep(0)
            asked = [e for e in events if e.type == "permission_request"]
            if asked:
                assert seen == []                                                   # asked BEFORE any contact
                assert "online:hibp" in json.dumps(asked[0].data)
                services.permissions.resolve(asked[0].data["request_id"], "deny")
                break
        return await task

    out = asyncio.run(scenario())
    assert not out.ok and "did not allow" in out.output and seen == []


def test_database_download_with_consent_then_offline_scan(services, tmp_path, monkeypatch):
    from engine.domains.computing.security.agent import OSV
    from engine.domains.computing.security import tools as sec_tools
    from engine.domains.computing.security.tools import SecVulnDbTool, SecVulnsTool

    services.settings.security_agent.osv_dir = str(tmp_path / "osv")
    archive = tmp_path / "pypi.zip"
    make_db(tmp_path / "src", "PyPI", [e for e in ENTRIES if e["affected"][0]["package"]["ecosystem"] == "PyPI"])
    archive.write_bytes((tmp_path / "src" / "osv-scanner" / "PyPI" / "all.zip").read_bytes())
    hits = []

    def handler(request):
        hits.append(str(request.url))
        return httpx.Response(200, content=archive.read_bytes())

    monkeypatch.setattr(sec_tools, "TRANSPORT", httpx.MockTransport(handler))
    out = _run(SecVulnDbTool(), {"ecosystems": ["PyPI"]}, _context(services, interactive=False))
    assert not out.ok and hits == []
    context = _context(services)
    _grant(services, context, OSV)
    out = _run(SecVulnDbTool(), {"ecosystems": ["PyPI"]}, context)
    assert out.ok and hits == ["https://osv-vulnerabilities.storage.googleapis.com/PyPI/all.zip"]
    assert zipfile.is_zipfile(tmp_path / "osv" / "osv-scanner" / "PyPI" / "all.zip")

    monkeypatch.setattr(sec_tools, "TRANSPORT", httpx.MockTransport(lambda r: pytest.fail("network used")))
    project = tmp_path / "proj"
    project.mkdir()
    (project / "requirements.txt").write_text("requests==2.28.1\nflask==2.3.0\n")
    status = json.loads(_run(SecVulnsTool(), {"action": "status"}, context).output)
    assert status["ecosystems"][0]["ecosystem"] == "PyPI"
    out = _run(SecVulnsTool(), {"action": "scan", "target": "project", "path": str(project), "sarif": True}, context)
    data = json.loads(out.output)
    assert data["program"] == "built-in OSV matcher" and data["findings"][0]["title"].startswith(
        "requests 2.28.1: GHSA-aaaa (high)") and data["findings"][0]["fix"] == "update requests to 2.31.0 or later"
    assert out.files[0].suffix == ".sarif" and json.loads(out.files[0].read_text())["version"] == "2.1.0"
    (project / "package-lock.json").write_text(json.dumps({"lockfileVersion": 3, "packages": {
        "node_modules/lodash": {"version": "4.17.20"}}}))
    data = json.loads(_run(SecVulnsTool(), {"action": "scan", "target": "project", "path": str(project)},
                           context).output)
    assert "npm" in data["missing_databases"] and "sec_vulndb download" in data["hint"]


def test_download_rejects_a_non_zip(services, tmp_path, monkeypatch):
    from engine.domains.computing.security.agent import OSV
    from engine.domains.computing.security import tools as sec_tools
    from engine.domains.computing.security.tools import SecVulnDbTool

    services.settings.security_agent.osv_dir = str(tmp_path / "osv")
    monkeypatch.setattr(sec_tools, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(200, text="<html>")))
    context = _context(services)
    _grant(services, context, OSV)
    data = json.loads(_run(SecVulnDbTool(), {"ecosystems": ["npm"]}, context).output)
    assert "npm" in data["failed"] and not (tmp_path / "osv" / "osv-scanner" / "npm" / "all.zip").exists()


# --------------------------------------------------------------------------- #
# Audit, files, malware through the tools
# --------------------------------------------------------------------------- #

def test_audit_tool_reports_findings_with_fix_and_source(services, monkeypatch):
    from engine.domains.computing.security import main_tools as sec_main
    from engine.domains.computing.security.tools import SecAuditTool

    monkeypatch.setattr(sec_main, "PROBE_FACTORY", lambda: FakeProbe(
        "macos", {"fdesetup status": "FileVault is Off.\n"}))
    data = json.loads(_run(SecAuditTool(), {"checks": ["encryption", "bogus"]}, _context(services)).output)
    assert data["os"] == "macos" and data["checks"] == ["encryption"]
    finding = data["findings"][0]
    assert finding["status"] == "risk" and finding["source"].startswith("fdesetup") and finding["fix"]
    assert "Fixes are NOT applied" in data["note"]


def test_read_tool_and_protected_paths(services, tmp_path):
    from engine.domains.computing.security.tools import SecReadTool

    context = _context(services)
    report = tmp_path / "home_nmap.xml"
    report.write_text(NMAP_XML)
    data = json.loads(_run(SecReadTool(), {"path": str(report)}, context).output)
    assert data["format"] == "nmap_xml" and data["summary"]["warning"] == 2
    assert SecReadTool.reads_external_files
    hidden = tmp_path / ".ssh"
    hidden.mkdir()
    (hidden / "id_rsa").write_text("secret")
    out = _run(SecReadTool(), {"path": str(hidden / "id_rsa")}, context)
    assert not out.ok and "protected" in out.output


def test_malware_scan_reports_and_removes_nothing(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.computing.security import main_tools as sec_main, tools as sec_tools
    from engine.domains.computing.security.tools import SecMalwareTool

    folder = tmp_path / "downloads"
    folder.mkdir()
    sample = folder / "eicar.com"
    sample.write_text("X5O!P%@AP")
    probe = FakeProbe("linux", {"/usr/bin/clamscan --recursive": Output(1, f"{sample}: Eicar-Signature FOUND\n"
                                                                          "Infected files: 1\n")})
    monkeypatch.setattr(sec_main, "PROBE_FACTORY", lambda: probe)
    monkeypatch.setattr(dependencies, "_program", lambda target: "/usr/bin/clamscan")
    data = json.loads(_run(SecMalwareTool(), {"action": "scan", "path": str(folder)}, _context(services)).output)
    assert data["program"] == "ClamAV clamscan" and data["findings"][0]["status"] == "risk"
    assert "--remove" not in " ".join(probe.ran[-1]) and sample.exists()
    windows = FakeProbe("windows", {"C:/Defender/MpCmdRun.exe": "Scanning x found no threats."})
    monkeypatch.setattr(sec_main, "PROBE_FACTORY", lambda: windows)
    monkeypatch.setattr(sec_tools.scanners, "find_mpcmdrun", lambda: "C:/Defender/MpCmdRun.exe")
    data = json.loads(_run(SecMalwareTool(), {"action": "scan", "path": str(folder)}, _context(services)).output)
    assert data["program"].startswith("Microsoft Defender") and data["findings"][0]["status"] == "ok"
    assert windows.ran[-1][-1] == "-DisableRemediation"
