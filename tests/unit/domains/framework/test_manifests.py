"""
The domain agents' manifests (I217 M2 f, engine/domains/framework/manifests.py):

  - every built-in manifest equals its agent: the same data fields, playbook and main tools (the references resolve
    to the agent's own classes), so offering an agent from its file changes nothing a turn sees;
  - offering the agents, the "@" menu, the names and the main-loop tools import no agent.py (a fresh process);
    get(name) imports only that agent's; the full registry still imports them all;
  - an owner-only agent opened to network users is checked with its agent.py's rule even from its manifest;
  - a file's main_tools are "module:Class" references, never given twice; `computed` names without values mean no
    manifest, a `computed` mapping records the values for the manifest (I217 M2 g: analyst and health) and
    refresh_computed() rewrites it from agent.py.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from dataclasses import fields
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.domains.framework import manifests, registry
from engine.domains.framework.agent_files import (CODE_FIELDS, AgentSpecError, ToolReference, load_agent,
                                                   read_manifest)

ROOT = Path(__file__).resolve().parents[4]
RECORDED = {"analyst", "health"}           # their agent.py computes data fields, recorded in the file (I217 M2 g)


def _settings():
    return SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]), features=None)


@pytest.mark.parametrize("module", registry.BUILTIN_MODULES)
def test_every_manifest_equals_its_agent(module):
    agent = registry.builtin_agent(module)
    path = manifests.agent_file(module)
    assert agent is not None and path is not None and path.stem == agent.name
    manifest = read_manifest(path)
    assert manifest is not None, "a `computed` list without values: record them (agent_files.refresh_computed)"
    for field in fields(agent):
        if field.name not in CODE_FIELDS:
            assert getattr(manifest, field.name) == getattr(agent, field.name), (
                agent.name, field.name, f"refresh_computed({module!r})" if agent.name in RECORDED else "")
    assert all(isinstance(ref, ToolReference) for ref in manifest.main_tools)
    assert tuple(ref.resolve() for ref in manifest.main_tools) == agent.main_tools
    assert [ref.name for ref in manifest.main_tools] == [factory.name for factory in agent.main_tools]


def test_the_manifests_list_every_agent_in_the_registrys_order():
    names = [agent.name for agent in manifests.declared()]
    assert names == sorted(names) == sorted(agent.name for agent in registry.all_agents() if agent.name in names)
    assert len(names) == len(registry.BUILTIN_MODULES)
    assert manifests.module_of("music") == "engine.domains.arts.music.agent" and manifests.module_of("nobody") is None


CHILD = r"""
import json, sys
from types import SimpleNamespace
sys.path.insert(0, sys.argv[1])
from engine.domains.framework import registry

settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]), features=None)


def agent_modules():
    return sorted(n for n in sys.modules if n.startswith("engine.domains.") and n.endswith(".agent"))


class Tools:
    def __init__(self):
        self.names = []

    def register(self, tool):
        self.names.append((tool.name, tool.keyword_only, tool.owner_only))


class Selector:
    def __init__(self):
        self.keywords = []

    def add_keyword_tools(self, pattern, names):
        self.keywords.append([pattern, list(names)])


class Permissions:
    def __init__(self):
        self.auto = []

    def set_default_policy(self, name, policy):
        self.auto.append(name)


services = SimpleNamespace(settings=settings, tools=Tools(), tool_selector=Selector(), permissions=Permissions())
offered = [c.name for c in registry.candidates(settings, False, None)]
menu = [e["name"] for e in registry.menu_entries(settings, False, None)]
names = sorted(registry.domain_names())
registry.install(services)
after_offering = agent_modules()
music = registry.get("music")
after_get = agent_modules()
print(json.dumps({"offered": offered, "menu": menu, "names": names, "after_offering": after_offering,
                  "after_get": after_get, "music_tools": len(music.agent_tools), "tools": services.tools.names,
                  "keywords": services.tool_selector.keywords, "auto": services.permissions.auto}))
"""


def _full_install():
    tools, keywords, auto = [], [], []
    services = SimpleNamespace(
        settings=_settings(), tools=SimpleNamespace(register=lambda t: tools.append([t.name, t.keyword_only,
                                                                                     t.owner_only])),
        tool_selector=SimpleNamespace(add_keyword_tools=lambda pattern, names: keywords.append([pattern, list(names)])),
        permissions=SimpleNamespace(set_default_policy=lambda name, policy: auto.append(name)))
    registry.all_agents()
    registry.install(services)
    return tools, keywords, auto


def test_offering_and_the_main_tools_import_no_agent_py():
    done = subprocess.run([sys.executable, "-c", CHILD, str(ROOT)], cwd=ROOT, capture_output=True, text=True,
                          timeout=300)
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["after_offering"] == []                       # no agent.py (I217 M2 g: nor analyst's, health's)
    assert result["after_get"] == ["engine.domains.arts.music.agent"]
    assert result["music_tools"] > 0
    full = _settings()
    assert result["offered"] == [c.name for c in registry.candidates(full, False, None)]
    assert result["menu"] == [e["name"] for e in registry.menu_entries(full, False, None)]
    assert result["names"] == sorted(registry.domain_names())
    tools, keywords, auto = _full_install()                     # the same tools, flags, keywords and auto policies
    assert [list(t) for t in result["tools"]] == tools and result["keywords"] == keywords and result["auto"] == auto


def test_an_agent_opened_to_network_users_keeps_its_rule_from_the_manifest(monkeypatch):
    agent = registry.builtin_agent("engine.domains.everyday.homeassistant.agent")
    assert agent.network_access is not None and agent.owner_only
    manifest = next(item for item in manifests.declared() if item.name == agent.name)
    assert manifest.network_access is None and manifests.is_manifest(manifest)
    calls = []
    monkeypatch.setattr(registry, "_loaded", False)
    monkeypatch.setitem(registry._imported, "engine.domains.everyday.homeassistant.agent",
                        __import__("dataclasses").replace(agent, network_access=lambda s, u: calls.append(u) or True))
    assert registry.opened_to(manifest, _settings(), "guest") is True and calls == ["guest"]
    assert registry.opened_to(manifest, _settings(), None) is False


GOOD = textwrap.dedent("""\
    ---
    name: tidepool
    label: Tide pool
    description: reads tide tables and plans rock-pool visits
    triggers:
      - tide table
    main_keywords: \\btide\\b
    main_tools:
      - engine.tools.web.weather:WeatherTool
    ---
    Compute the tides with the tool.
    """)


def _write(tmp_path, text):
    path = tmp_path / "tidepool.md"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_file_names_its_main_tools_by_reference(tmp_path):
    from engine.tools.web.weather import WeatherTool

    path = _write(tmp_path, GOOD)
    assert load_agent(path).main_tools == (WeatherTool,)
    manifest = read_manifest(path)
    assert manifest.main_tools == (ToolReference("engine.tools.web.weather:WeatherTool"),)
    assert manifest.main_tools[0].name == WeatherTool.name and isinstance(manifest.main_tools[0](), WeatherTool)
    with pytest.raises(AgentSpecError) as caught:
        load_agent(path, main_tools=(WeatherTool,))
    assert caught.value.field == "main_tools"
    for wrong in ("  - not a reference\n", "  - engine.tools.web.weather:NoSuchTool\n"):
        bad = _write(tmp_path, GOOD.replace("  - engine.tools.web.weather:WeatherTool\n", wrong))
        with pytest.raises(AgentSpecError) as caught:
            load_agent(bad)
        assert caught.value.field == "main_tools"


def test_computed_fields_mean_no_manifest(tmp_path):
    path = _write(tmp_path, GOOD.replace("main_keywords: \\btide\\b\n", "computed:\n  - main_keywords\n"))
    assert read_manifest(path) is None
    assert load_agent(path, main_keywords=r"\btide\b").main_keywords == r"\btide\b"
    with pytest.raises(AgentSpecError) as caught:
        read_manifest(_write(tmp_path, GOOD.replace("main_keywords: \\btide\\b\n", "computed:\n  - weather\n")))
    assert caught.value.field == "computed"


def test_a_computed_mapping_records_the_values_for_the_manifest(tmp_path):
    recorded = GOOD.replace("main_keywords: \\btide\\b\n",
                            "computed:\n  main_keywords: \\btide\\b\n  playbook: |-\n    Assembled.\n\n    Two.\n")
    path = _write(tmp_path, recorded)
    manifest = read_manifest(path)
    assert manifest.main_keywords == r"\btide\b" and manifest.playbook == "Assembled.\n\nTwo."
    agent = load_agent(path, main_keywords=r"\bebb\b")          # agent.py computes its own: the record is not used
    assert agent.main_keywords == r"\bebb\b" and agent.playbook == "Compute the tides with the tool."
    for wrong in ("computed:\n  weather: x\n", "computed:\n  triggers: one\n", "computed:\n  playbook: [x]\n"):
        with pytest.raises(AgentSpecError) as caught:
            read_manifest(_write(tmp_path, GOOD.replace("main_keywords: \\btide\\b\n", wrong)))
        assert caught.value.field == "computed"


def test_refresh_computed_rewrites_the_record_from_agent_py(tmp_path, monkeypatch):
    from engine.domains.framework import agent_files

    module = "engine.domains.everyday.health.agent"
    real = manifests.agent_file(module)
    copy = tmp_path / real.name
    text = real.read_text(encoding="utf-8")
    stale = text.replace("\n  main_keywords: ", "\n  main_keywords: stale|", 1)
    assert stale != text
    copy.write_text(stale, encoding="utf-8")
    monkeypatch.setattr(manifests, "agent_file", lambda name: copy if name == module else real)
    assert read_manifest(copy).main_keywords != registry.builtin_agent(module).main_keywords
    assert agent_files.refresh_computed(module) == copy
    assert copy.read_text(encoding="utf-8") == text                  # only the record changed, back to the computed

