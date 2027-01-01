"""
The "electronics" domain agent (engine/domains/engineering/electronics/agent.py, tools in engine/domains/engineering/electronics/tools.py),
everything mocked (no model, no program, no board, no serial port, no network, nothing installed):

  - declaration valid and built in; offering on Italian / English triggers, the file formats (attached and written),
    "@electronics"; near-miss sentences (posta elettronica, the resistance movement, LED TVs, a board meeting, a
    serial killer, circuit training...) never offer it; turned off by agent.domain_agents_disabled; owner only;
  - ChatRunner multi-turn: an unrelated turn byte-identical to agent.domain_agents off, electronics turns offer it
    with the same enum and turn note in every request, the next unrelated turn identical again; network users never
    get it;
  - a delegated run: its tools (own tools, the moved Fritzing / KiCad tools, the reused fabrication tools; no
    delegation), the playbook's golden rule, an LED resistor computed by elx_compute reaching the model; the moved
    KiCad reading still works through the agent and the Fritzing / KiCad tools stay offered in the main loop;
  - dependencies: an install hint for every OS, the best tool per OS (simavr not on Windows), tools answering "not
    installed: ask the user" (arduino-cli, ngspice, kicad-cli, pyserial);
  - hardware: elx_upload always asks (even with full access), runs nothing when denied, refuses unattended turns,
    calls the user did not ask for and board_writes off; serial send asks, read does not; installs and index searches
    need the online OK first; the parts price lookup is off by default;
  - compile / simulate / enclosure / review on small files: errors parsed, new files only, the user's files untouched;
  - the main-loop tool keyword-only and owner-only.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


@pytest.fixture(autouse=True)
def fresh_dependency_cache():
    from engine.domains.framework import dependencies

    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


def _agent():
    from engine.domains.framework import registry

    return registry.get("electronics")


def _only_electronics(services):
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"electronics"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def _context(services, restricted=False, interactive=False, user_id=None):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation(model=MODEL)
    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          restricted=restricted, interactive=interactive, user_id=user_id)
    return context, events


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def _candidates(settings=None):
    from engine.domains.framework import registry

    settings = settings or SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    return [c for c in registry.candidates(settings, restricted=False) if c.name == "electronics"]


def _no_programs(monkeypatch):
    from engine.domains.framework import dependencies

    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    monkeypatch.setattr(dependencies, "_agent_env_program", lambda python, target: "")
    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset())
    monkeypatch.setattr(dependencies, "_engine_module", lambda name: False)


def _fake_programs(monkeypatch):
    """Every program "installed" at /opt/fake/<key>; the runners record the commands instead of running them."""
    from engine.domains.engineering.electronics import tools as electronics_tools

    monkeypatch.setattr(electronics_tools.common, "_program", lambda context, key, configured="": (f"/opt/fake/{key}", ""))
    sandboxed, host = [], []

    async def fake_sandboxed(context, command, readable, writable, timeout_s, label, network=False, require_isolation=""):
        sandboxed.append({"command": command, "network": network, "writable": writable})
        return SimpleNamespace(code=0, output="")

    async def fake_host(context, command, timeout_s):
        host.append(command)
        return 0, "ok"

    monkeypatch.setattr(electronics_tools.common, "_sandboxed", fake_sandboxed)
    monkeypatch.setattr(electronics_tools.common, "_host", fake_host)
    return sandboxed, host


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    agent = _agent()
    assert "engine.domains.engineering.electronics.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    names = {factory.name for factory in agent.agent_tools}
    assert {"elx_compute", "elx_board", "elx_build", "elx_packages", "elx_upload", "elx_serial", "elx_spice",
            "elx_review", "elx_datasheet", "elx_pcb", "elx_inspect", "elx_instrument", "elx_bench",
            "fab_model", "fab_compute"} == names
    assert all(factory().read_only for factory in agent.agent_tools if factory.name in agent.auto_tools)
    for unsafe in ("elx_upload", "elx_serial", "elx_instrument", "elx_packages", "elx_build", "elx_bench"):
        assert unsafe not in agent.auto_tools
    for moved in ("create_fritzing", "edit_fritzing", "create_kicad_schematic", "edit_kicad", "inspect_file",
                  "create_dxf", "create_3d_model"):
        assert moved in agent.tools
    assert len(agent.tools) + len(agent.agent_tools) <= registry.MAX_AGENT_TOOLS
    text = agent.playbook
    assert "GOLDEN RULE" in text and "MAINS" in text and "LiPo" in text and "only after the user's confirmation" in text


@pytest.mark.parametrize("message", [
    "che resistenza per il led rosso a 5 V?", "il mio arduino nano non risponde", "sketch per ESP32 con un DHT22",
    "come uso il monitor seriale?", "ho un cortocircuito sulla scheda?", "my breadboard circuit does not work",
    "which pull-up resistor for I2C?", "design a voltage divider for the ADC", "simulate it with ngspice",
    "review my KiCad schematic", "export the Gerber files for JLCPCB", "decode this capture from my logic analyzer",
    "programmare un raspberry pi pico in micropython", "il codice colori delle resistenze", "set the PWM frequency",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["electronics"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "scrivi una mail di posta elettronica", "the resistance movement in world war two", "la resistenza partigiana",
    "compro una TV LED nuova", "the board meeting is tomorrow", "a documentary about a serial killer",
    "circuit training workout for beginners", "sketch a portrait of my cat", "il consiglio di amministrazione",
    "che tempo fa domani a Roma?", "unlock the bootloader of my Android phone", "Led Zeppelin's best album",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    vectors = {}

    async def embed(model, texts):                       # orthogonal vectors: no similarity offer
        return [vectors.setdefault(t, [1.0 if i == len(vectors) % 8 else 0.0 for i in range(8)]) for t in texts]

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=embed))
    assert asyncio.run(decide(services, _candidates(), message, files=[])).names == [], message


def test_file_formats_mention_and_switches():
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    for message, files in (("what is this?", ["blink.ino"]), ("check this please", ["main.kicad_sch"]),
                            ("read my platformio.ini", []), ("open capture.vcd", []), ("inspect firmware.uf2", []),
                            ("look at robot.fzz", []), ("simulate filter.cir", [])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["electronics"] and decision.offered[0].reason == "file", message
    decision = asyncio.run(decide(fake_services(), _candidates(), "@electronics help me", files=[]))
    assert decision.offered[0].reason == "mention"
    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=["electronics"]))
    assert "electronics" not in [c.name for c in registry.candidates(settings, restricted=False)]
    settings.agent.domain_agents_disabled = []
    assert "electronics" not in [c.name for c in registry.candidates(settings, restricted=True)]      # owner only


def test_settings_defaults():
    from engine.core.settings import ElectronicsSettings, Settings

    electronics = ElectronicsSettings()
    assert electronics.board_writes and not electronics.parts_lookup and electronics.default_board == ""
    assert "electronics" in Settings.__dataclass_fields__
    text = (Path(__file__).resolve().parents[5] / "config" / "settings.yaml").read_text(encoding="utf-8")
    assert "\nelectronics:" in text and "parts_lookup: false" in text and "board_writes: true" in text


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_electronics_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_electronics(services)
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
    assert "electronics" not in _enum(plain)

    for message in ("che resistenza per il led rosso a 5 V?", "my ESP32 sketch does not compile",
                    "@electronics review the circuit"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("electronics" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        first = json.dumps(requests[0]["messages"], ensure_ascii=False)
        later = json.dumps(requests[-1]["messages"], ensure_ascii=False)
        assert "- electronics: domain agent (Practical Electronics): Practical electronics" in first
        assert "- electronics: domain agent (Practical Electronics)" in later

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_electronics(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "il mio arduino nano non risponde", user_id="lan-user", restricted=True,
          computer_access=False)
    request = first_request(seen, 0)
    assert "- electronics: domain agent" not in json.dumps(request["messages"])
    assert '"electronics"' not in request["schemas"]
    context, _events = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("electronics", "x", context))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# Delegated runs
# --------------------------------------------------------------------------- #

def _delegate(services, context, events, task, decision="allow_once"):
    from engine.agents.specialists.specialist_runner import run_specialist

    async def scenario():
        job = asyncio.create_task(run_specialist("electronics", task, context))
        while not job.done():
            await asyncio.sleep(0.01)
            for event in events:
                if event.type == "permission_request" and not event.data.get("_answered"):
                    event.data["_answered"] = True
                    services.permissions.resolve(event.data["request_id"], decision)
        return await job
    return asyncio.run(scenario())


def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    context, events = _context(services)
    start = len(seen)
    fake.scripts = [call("elx_compute", action="led_resistor", inputs={"supply": 5, "vf": 2, "current_ma": 20}),
                    {"message": {"content": "150 ohm."}, "done": True}]
    report, _ = _delegate(services, context, events, "LED resistor for 5 V")
    assert report == "150 ohm."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"elx_compute", "elx_build", "elx_upload", "elx_spice", "create_fritzing", "edit_kicad",
            "create_kicad_schematic", "inspect_file", "fab_model", "fab_compute"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools", "arena", "team_task"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Practical Electronics" agent' in system and "GOLDEN RULE" in system
    assert "Arduino package index" in system and "## Tools on this computer" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert '\\"resistor_ohm\\": 150' in result and "resistor_rating_w" in result


def test_moved_kicad_reading_works_through_the_agent_and_stays_in_the_main_loop(services, tmp_path, monkeypatch):
    from tests.support.samples import cad_samples

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    schematic = cad_samples.write(tmp_path / "blink.kicad_sch", cad_samples.blink_schematic())
    context, events = _context(services)
    start = len(seen)
    fake.scripts = [call("inspect_file", path=str(schematic)), {"message": {"content": "Read."}, "done": True}]
    report, _ = _delegate(services, context, events, "describe this schematic")
    assert report == "Read."
    result = json.dumps(seen[start + 1]["messages"], ensure_ascii=False)
    assert "R1" in result and "D1" in result
    selector = services.tool_selector
    assert "create_fritzing" in selector._essential_tools("make a fritzing sketch of the breadboard", False)
    assert "edit_kicad" in selector._essential_tools("edit my kicad schematic", False)


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_every_dependency_has_an_install_hint_per_os():
    from engine.domains.framework import dependencies

    for dep in _agent().dependencies:
        assert dep.licence
        for os_name in dep.oses or ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            assert "is not installed: ask the user" in text and "Do not install it yourself" in text
            assert dependencies.install_command(dep, os_name) or dep.url
    by_key = {dep.key: dep for dep in _agent().dependencies}
    assert "winget install ArduinoSA.CLI" in dependencies.missing_message(by_key["arduino_cli"], "windows")
    assert "brew install ngspice" in dependencies.missing_message(by_key["ngspice"], "macos")
    assert "sudo apt install sigrok-cli" in dependencies.missing_message(by_key["sigrok_cli"], "linux")
    assert not dependencies.applies(by_key["simavr"], "windows") and dependencies.applies(by_key["simulide"], "windows")


def test_tools_say_what_is_missing(services, tmp_path, monkeypatch):
    from engine.domains.engineering.electronics.tools import ElecBuildTool, ElecPcbTool, ElecSerialTool, ElecSpiceTool

    _no_programs(monkeypatch)
    context, _events = _context(services)
    sketch = tmp_path / "blink" / "blink.ino"
    sketch.parent.mkdir()
    sketch.write_text("void setup(){}\nvoid loop(){}\n")
    built = _run(ElecBuildTool(), {"action": "compile", "path": str(sketch), "board": "uno"}, context)
    assert not built.ok and "arduino-cli is not installed: ask the user" in built.output
    netlist = "rc\nV1 in 0 1\nR1 in out 1k\nC1 out 0 1u\n.op\n.end\n"
    simulated = _run(ElecSpiceTool(), {"action": "simulate", "netlist": netlist}, context)
    assert not simulated.ok and "ngspice is not installed" in simulated.output
    erc = _run(ElecPcbTool(), {"action": "erc", "path": str(sketch)}, context)
    assert not erc.ok and "kicad-cli) is not installed" in erc.output
    read = _run(ElecSerialTool(), {"action": "read", "port": "/dev/ttyUSB0", "baud": 9600}, context)
    assert not read.ok and "pyserial is not installed" in read.output


# --------------------------------------------------------------------------- #
# Hardware: confirmations and refusals
# --------------------------------------------------------------------------- #

def _blink(tmp_path) -> Path:
    sketch = tmp_path / "blink" / "blink.ino"
    sketch.parent.mkdir(exist_ok=True)
    sketch.write_text("void setup(){ pinMode(13, OUTPUT); }\nvoid loop(){ digitalWrite(13, HIGH); }\n")
    return sketch


def test_upload_always_asks_even_with_full_access_and_runs_nothing_when_denied(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    sandboxed, host = _fake_programs(monkeypatch)
    sketch = _blink(tmp_path)
    context, events = _context(services, interactive=True)
    services.permissions.set_full_access(context.conversation_id, True)
    fake.scripts = [call("elx_upload", action="upload", path=str(sketch), board="uno", port="/dev/ttyACM0",
                         user_asked=True), {"message": {"content": "Not uploaded."}, "done": True}]
    _delegate(services, context, events, "upload blink to my Uno", decision="deny")
    asked = [e for e in events if e.type == "permission_request"]
    assert len(asked) == 1 and asked[0].data["tool"] == "elx_upload"
    assert "WRITE TO A REAL BOARD" in asked[0].data["summary"] and host == [] and sandboxed == []

    context, events = _context(services, interactive=True)
    fake.scripts = [call("elx_upload", action="upload", path=str(sketch), board="uno", port="/dev/ttyACM0",
                         user_asked=True), {"message": {"content": "Uploaded."}, "done": True}]
    _delegate(services, context, events, "upload blink to my Uno", decision="allow_once")
    assert sandboxed[0]["command"][1] == "compile" and not sandboxed[0]["network"]
    assert host and host[0][:4] == ["/opt/fake/arduino_cli", "upload", "-p", "/dev/ttyACM0"]


def test_hardware_refusals(services, tmp_path, monkeypatch):
    from engine.domains.engineering.electronics.tools import ElecInstrumentTool, ElecUploadTool

    sandboxed, host = _fake_programs(monkeypatch)
    sketch = _blink(tmp_path)
    tool = ElecUploadTool()
    arguments = {"action": "upload", "path": str(sketch), "board": "uno", "port": "/dev/ttyACM0", "user_asked": True}
    unattended, _ = _context(services, interactive=False)
    assert tool.requires_confirmation({}, unattended) and tool.outward and not tool.read_only
    refused = _run(tool, arguments, unattended)
    assert not refused.ok and "user present" in refused.output
    present, _ = _context(services, interactive=True)
    not_asked = _run(tool, {**arguments, "user_asked": False}, present)
    assert not not_asked.ok and "explicitly asks" in not_asked.output
    services.settings.electronics.board_writes = False
    off = _run(tool, arguments, present)
    assert not off.ok and "turned off" in off.output
    scpi = _run(ElecInstrumentTool(), {"action": "scpi", "resource": "USB0::1", "commands": ["*IDN?"],
                                       "user_asked": True}, present)
    assert not scpi.ok and "turned off" in scpi.output
    assert host == [] and sandboxed == []
    burn = tool.permission_summary({"action": "bootloader", "port": "/dev/ttyUSB0", "programmer": "usbasp"})
    assert "BURN THE BOOTLOADER" in burn and "erases the program" in burn


def test_serial_send_and_read_ask_listing_does_not(services, monkeypatch):
    from engine.domains.engineering.electronics import serial_port
    from engine.domains.engineering.electronics.tools import ElecSerialTool

    tool = ElecSerialTool()
    context, _ = _context(services, interactive=True)
    assert tool.requires_confirmation({"action": "send"}, context)
    assert tool.requires_confirmation({"action": "read"}, context)           # opening the port resets many boards
    assert not tool.requires_confirmation({"action": "ports"}, context)
    sent = []
    monkeypatch.setattr(serial_port, "send", lambda *a, **k: sent.append(a) or {"sent": a[2]})
    monkeypatch.setattr("engine.domains.engineering.electronics.tools.common._require", lambda context, keys: "")
    unasked = _run(tool, {"action": "send", "port": "/dev/ttyUSB0", "text": "ON"}, context)
    assert not unasked.ok and sent == []
    monkeypatch.setattr(serial_port, "read", lambda port, baud, seconds, max_bytes: {
        "port": port, "baud": baud, "seconds": seconds, "bytes": 30, "text": "t: 20\nt: 21\nt: 23\n", "printable": 1})
    read = _run(tool, {"action": "read", "port": "/dev/ttyUSB0", "baud": 9600, "seconds": 2}, context)
    data = json.loads(read.output)
    assert read.ok and data["numbers"]["t"]["max"] == 23 and {f.suffix for f in read.files} == {".log", ".svg"}


def test_installs_and_searches_need_the_online_ok_first(services, tmp_path, monkeypatch):
    from engine.domains.engineering.electronics.tools import ElecPackagesTool

    sandboxed, host = _fake_programs(monkeypatch)
    tool = ElecPackagesTool()
    context, _ = _context(services, interactive=False)
    assert tool.requires_confirmation({"action": "install"}, context)
    assert not tool.requires_confirmation({"action": "list"}, context)
    search = _run(tool, {"action": "search", "what": "lib", "query": "DHT sensor"}, context)
    assert not search.ok and "has not allowed it yet" in search.output and sandboxed == []
    install = _run(tool, {"action": "install", "what": "core", "spec": "esp32:esp32@3.0.7", "user_asked": True},
                   context)
    assert not install.ok and "has not allowed it yet" in install.output and sandboxed == []
    not_asked = _run(tool, {"action": "install", "what": "core", "spec": "esp32:esp32"}, context)
    assert not not_asked.ok and "only when the user asks" in not_asked.output
    listed = _run(tool, {"action": "list", "what": "core"}, context)
    assert listed.ok and sandboxed[-1]["command"][1:3] == ["core", "list"] and not sandboxed[-1]["network"]


def test_parts_lookup_off_by_default_and_consent_before_contact(services, monkeypatch):
    from engine.domains.engineering.electronics.tools import ElecBenchTool

    searched = []

    class FakeSearch:
        async def run(self, arguments, context):
            searched.append(arguments)

    monkeypatch.setattr(services.tools, "get", lambda name: FakeSearch() if name == "web_search" else None)
    context, _ = _context(services, interactive=False)
    off = _run(ElecBenchTool(), {"action": "price_lookup", "part": "ESP32 DevKit"}, context)
    assert not off.ok and "electronics.parts_lookup: false" in off.output
    services.settings.electronics.parts_lookup = True
    refused = _run(ElecBenchTool(), {"action": "price_lookup", "part": "ESP32 DevKit"}, context)
    assert not refused.ok and "has not allowed it yet" in refused.output and searched == []


# --------------------------------------------------------------------------- #
# Work on small files: parsed results, new files only
# --------------------------------------------------------------------------- #

def test_compile_errors_parsed_and_loose_sketch_copied(services, tmp_path, monkeypatch):
    from engine.domains.engineering.electronics import tools as electronics_tools
    from engine.domains.engineering.electronics.tools import ElecBuildTool

    sandboxed, host = _fake_programs(monkeypatch)

    async def failing(context, command, readable, writable, timeout_s, label, network=False, require_isolation=""):
        sandboxed.append({"command": command})
        return SimpleNamespace(code=1, output="/x/my_code/my_code.ino:2:5: error: 'foo' was not declared in this "
                                              "scope\n")

    monkeypatch.setattr(electronics_tools.common, "_sandboxed", failing)
    loose = tmp_path / "my code.ino"
    original = "void setup(){ foo(); analogWrite(7, 1); }\nvoid loop(){}\n"
    loose.write_text(original)
    context, _ = _context(services)
    result = _run(ElecBuildTool(), {"action": "compile", "path": str(loose), "board": "uno"}, context)
    data = json.loads(result.output)
    assert not result.ok and data["errors"][0]["line"] == 2 and data["copied_to_outputs"]
    assert Path(data["sketch_folder"]).parent.name == "outputs" and loose.read_text() == original
    assert any("not a PWM pin" in f["text"] for f in data["pin_check"]["findings"])
    assert sandboxed[0]["command"][:4] == ["/opt/fake/arduino_cli", "compile", "--fqbn", "arduino:avr:uno"]


def test_spice_simulation_summary_and_charts(services, tmp_path, monkeypatch):
    from engine.domains.engineering.electronics import tools as electronics_tools
    from engine.domains.engineering.electronics.tools import ElecSpiceTool

    _fake_programs(monkeypatch)

    async def ngspice(context, command, readable, writable, timeout_s, label, network=False, require_isolation=""):
        raw = Path(command[command.index("-r") + 1])
        t = np.linspace(0, 2e-3, 201)
        header = ("Title: rc\nPlotname: Transient Analysis\nFlags: real\nNo. Variables: 2\nNo. Points: 201\n"
                  "Variables:\n\t0\ttime\ttime\n\t1\tv(out)\tvoltage\nBinary:\n").encode()
        raw.write_bytes(header + np.column_stack([t, 1 - np.exp(-t / 1e-3)]).astype("<f8").tobytes())
        return SimpleNamespace(code=0, output="")

    monkeypatch.setattr(electronics_tools.common, "_sandboxed", ngspice)
    context, _ = _context(services)
    netlist = "rc\nV1 in 0 1\nR1 in out 1k\nC1 out 0 1u\n.end\n"
    no_analysis = _run(ElecSpiceTool(), {"action": "simulate", "netlist": netlist}, context)
    assert not no_analysis.ok and "no analysis" in no_analysis.output
    result = _run(ElecSpiceTool(), {"action": "simulate", "netlist": netlist, "analysis": ".tran 10u 2m"}, context)
    data = json.loads(result.output)
    final = data["plots"][0]["vectors"]["v(out)"]["final"]
    assert result.ok and final == pytest.approx(1 - np.exp(-2), rel=1e-4)
    assert ".tran 10u 2m" in Path(data["netlist"]).read_text() and any(f.suffix == ".svg" for f in result.files)
    grounded = _run(ElecSpiceTool(), {"action": "simulate", "netlist": "x\nR1 a b 1k\nR2 b a 2k\n.op\n"}, context)
    assert not grounded.ok and "no ground" in grounded.output


def test_review_enclosure_and_inspect(services, tmp_path):
    from engine.domains.engineering.electronics.tools import ElecInspectTool, ElecPcbTool, ElecReviewTool
    from tests.support.samples import cad_samples

    context, _ = _context(services)
    schematic = cad_samples.write(tmp_path / "blink.kicad_sch", cad_samples.blink_schematic())
    review = json.loads(_run(ElecReviewTool(), {"path": str(schematic)}, context).output)
    assert review["kinds"]["resistor"] == ["R1"] and review["findings"] == []
    board = cad_samples.write(tmp_path / "board.kicad_pcb", cad_samples.board())
    before = board.read_text()
    enclosure = _run(ElecPcbTool(), {"action": "enclosure", "path": str(board), "height_above_mm": 12}, context)
    data = json.loads(enclosure.output)
    assert enclosure.ok and data["outer_mm"][:2] == [56.0, 36.0] and enclosure.files[0].suffix == ".stl"
    assert enclosure.files[0].parent.name == "outputs" and board.read_text() == before
    check = json.loads(_run(ElecPcbTool(), {"action": "fab_check", "path": str(board)}, context).output)
    assert check["ok"]
    hex_file = tmp_path / "fw.hex"
    hex_file.write_text(":0400000001020304F2\n:00000001FF\n")
    inspected = json.loads(_run(ElecInspectTool(), {"path": str(hex_file)}, context).output)
    assert inspected["valid"] and inspected["data_bytes"] == 4


def test_board_info_of_an_fqbn_without_pin_map_is_a_handled_result(services, tmp_path):
    """Audit 2026-10-14 #6: a compilable FQBN without a pin map is not a crash. info returns what is known
    (compilable, no pin map), check_sketch / port / simulate give a handled failure naming the boards with a map."""
    from engine.domains.engineering.electronics.tools import ElecBoardTool, ElecBuildTool

    context, _events = _context(services)
    fqbn = "esp32:esp32:esp32s3_custom"
    info = _run(ElecBoardTool(), {"action": "info", "board": fqbn}, context)
    data = json.loads(info.output)
    assert info.ok and data["fqbn"] == fqbn and data["compilable"] and not data["pin_map_available"]
    assert "uno" in data["boards_with_pin_map"]
    known = json.loads(_run(ElecBoardTool(), {"action": "info", "board": "uno"}, context).output)
    assert known["pin_map_available"] and known["fqbn"] == "arduino:avr:uno"
    sketch = tmp_path / "blink.ino"
    sketch.write_text("void setup() { pinMode(13, OUTPUT); }\nvoid loop() {}\n")
    for arguments in ({"action": "check_sketch", "path": str(sketch), "board": fqbn},
                      {"action": "port", "path": str(sketch), "board": "uno", "to_board": fqbn}):
        result = _run(ElecBoardTool(), arguments, context)
        assert not result.ok and "no pin map" in result.output and "uno" in result.output, arguments
    image = tmp_path / "fw.hex"
    image.write_text(":00000001FF\n")
    simulated = _run(ElecBuildTool(), {"action": "simulate", "path": str(image), "board": fqbn}, context)
    assert not simulated.ok and "no pin map" in simulated.output
    unknown = _run(ElecBoardTool(), {"action": "info", "board": "not_a_board"}, context)
    assert not unknown.ok and "unknown board" in unknown.output


# --------------------------------------------------------------------------- #
# Main-loop tool
# --------------------------------------------------------------------------- #

def test_main_loop_tool_keyword_only_and_owner_only(services):
    from engine.domains.framework import registry
    from engine.tools.framework.access_guard import check_restricted_call

    registry.install(services)
    tool = services.tools.get("elx_compute")
    assert tool is not None and tool.keyword_only and tool.owner_only
    assert services.tools.get("elx_upload") is None                    # agent-only tools stay out
    selector = services.tool_selector
    for text in ("che resistenza per il led blu?", "resistor color code of 4k7", "partitore di tensione 12 V a 3.3",
                 "cutoff frequency of an rc filter", "legge di ohm"):
        assert "elx_compute" in selector._optional_keyword_tools(text), text
    for text in ("che tempo fa?", "the color of the sky", "the code of conduct"):
        assert "elx_compute" not in selector._optional_keyword_tools(text), text
    assert services.permissions.policy_for("elx_compute") == "auto"
    assert services.permissions.policy_for("elx_upload") != "auto"
    context, _events = _context(services, restricted=True)
    refusal = asyncio.run(check_restricted_call(tool, {"action": "ohm"}, context))
    assert refusal and "reserved to the owner" in refusal
