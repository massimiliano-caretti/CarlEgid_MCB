"""
The domain agents' lazy tools packages (I217 M2 g, engine/domains/framework/lazy_exports.py):

  - every name of every tools package still resolves, and `from <package> import name` gives the defining module's
    object (a patch of that module is seen through the package; a patch of the package works and is undone);
  - importing a package imports none of its tools; a manifest's main tool loads its own module, never the agent's
    catalog of all its tools nor its agent.py (a fresh process for each main tool); the agents whose tools are one
    tools.py keep their main tools in main_tools.py (I217 M2 g), which never loads that tools.py, and every name
    of a tools.py still resolves (the moved ones re-exported, the patchable ones read from main_tools.py);
  - the registered tools of a full engine (names, schemas, classes, keyword-only / owner-only, the agents' keywords,
    the default "auto" policies, the default tool set) are identical whether the tools load lazily or every tools
    package, every tools.py and the agent.py of the agents with computed fields are loaded first, as before (two
    fresh processes; the agent.py of those agents is no longer imported by the lazy start).
"""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from engine.domains.framework import manifests
from engine.domains.framework.agent_files import ToolReference

ROOT = Path(__file__).resolve().parents[4]
PACKAGES = sorted(str(path.parent.relative_to(ROOT)).replace("/", ".")
                  for path in (ROOT / "engine" / "domains").glob("*/*/tools/__init__.py"))
MAIN_TOOLS = sorted({reference.spec for agent in manifests.declared() for reference in agent.main_tools
                     if isinstance(reference, ToolReference)})
TOOL_MODULES = sorted(str(path.relative_to(ROOT).with_suffix("")).replace("/", ".")
                      for path in (ROOT / "engine" / "domains").glob("*/*/tools.py"))
# The agents whose agent.py computes data fields (recorded in their file): imported at offering before I217 M2 g
COMPUTED_AGENTS = ("engine.domains.everyday.health.agent", "engine.domains.humanities.social_science.agent")


def test_the_packages_are_found():
    assert len(PACKAGES) >= 20 and "engine.domains.arts.music.tools" in PACKAGES
    assert any(spec.startswith("engine.domains.arts.music.tools.") for spec in MAIN_TOOLS)
    assert len(TOOL_MODULES) >= 15 and "engine.domains.computing.security.tools" in TOOL_MODULES
    assert all(isinstance(reference, ToolReference) for agent in manifests.declared() for reference in agent.main_tools)


@pytest.mark.parametrize("module_name", TOOL_MODULES)
def test_every_name_of_a_tools_module_resolves(module_name):
    module = importlib.import_module(module_name)
    for name in dir(module):
        getattr(module, name)                              # AttributeError / ImportError: a broken re-export


def test_a_patchable_name_of_a_tools_module_is_read_from_main_tools(monkeypatch):
    from engine.domains.computing.security import main_tools, tools

    assert tools.PROBE_FACTORY is main_tools.PROBE_FACTORY and tools.SecAuditTool is main_tools.SecAuditTool
    monkeypatch.setattr(main_tools, "PROBE_FACTORY", "patched")
    assert tools.PROBE_FACTORY == "patched"
    assert "PROBE_FACTORY" not in vars(tools)                # one place to patch, for sec_audit and the agent's tools


@pytest.mark.parametrize("package", PACKAGES)
def test_every_name_of_a_package_resolves(package):
    module = importlib.import_module(package)
    names = [name for name in dir(module) if not name.startswith("__")]
    assert names
    for name in names:
        getattr(module, name)                              # AttributeError / ImportError: a broken re-export
    with pytest.raises(AttributeError):
        module.no_such_name_anywhere


def test_a_package_name_is_read_from_its_module(monkeypatch):
    from engine.domains.arts.music import tools
    from engine.domains.arts.music.tools import common, theory

    assert tools.MusicTheoryTool is theory.MusicTheoryTool and tools.common is common
    monkeypatch.setattr(common, "music_settings", "patched")
    from engine.domains.arts.music.tools import music_settings
    assert music_settings == "patched" and tools.music_settings == "patched"
    monkeypatch.undo()
    assert tools.music_settings is common.music_settings != "patched"
    monkeypatch.setattr("engine.domains.arts.music.tools.MusicTheoryTool", "patched")
    assert tools.MusicTheoryTool == "patched"
    monkeypatch.undo()
    assert tools.MusicTheoryTool is theory.MusicTheoryTool


CHILD_IMPORT = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
package = sys.argv[2]
import importlib
importlib.import_module(package)
print(json.dumps(sorted(m for m in sys.modules if m.startswith(package + "."))))
"""


def test_importing_a_package_imports_none_of_its_tools():
    for package in ("engine.domains.arts.music.tools", "engine.domains.everyday.cameras.tools"):
        done = subprocess.run([sys.executable, "-c", CHILD_IMPORT, str(ROOT), package], cwd=ROOT,
                              capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stderr[-2000:]
        assert json.loads(done.stdout.strip().splitlines()[-1]) == []


CHILD_MAIN = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from engine.domains.framework.agent_files import ToolReference
loaded = {}
for spec in sys.argv[2:]:
    before = set(sys.modules)
    ToolReference(spec)()                                  # the tool created as install() creates it
    loaded[spec] = sorted(set(sys.modules) - before)
print(json.dumps(loaded))
"""


def test_a_main_tool_loads_its_own_module_not_its_agents_other_tools():
    lazy = [spec for spec in MAIN_TOOLS if spec.split(":")[0].rpartition(".")[0] in PACKAGES]
    split = [spec for spec in MAIN_TOOLS if spec.split(":")[0].endswith(".main_tools")]
    assert len(lazy) >= 15 and len(split) >= 18
    assert not [spec for spec in MAIN_TOOLS if spec.split(":")[0] in TOOL_MODULES]     # none left in a tools.py
    for spec in lazy + split:                               # one fresh process each: nothing loaded by another
        done = subprocess.run([sys.executable, "-c", CHILD_MAIN, str(ROOT), spec], cwd=ROOT, capture_output=True,
                              text=True, timeout=120)
        assert done.returncode == 0, done.stderr[-2000:]
        loaded = json.loads(done.stdout.strip().splitlines()[-1])[spec]
        package = spec.split(":")[0].rpartition(".")[0]
        assert f"{package}.catalog" not in loaded, spec     # the catalog imports every tool of the agent
        assert f"{package}.tools" not in loaded, spec       # main_tools.py: not the agent's tools.py
        assert not [m for m in loaded if m.startswith("engine.domains.") and m.endswith(".agent")], spec


CHILD_REGISTRY = r"""
import importlib, json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from tests.support import network_guard
network_guard.install()
import tests.conftest as setup
folder = Path(sys.argv[2]); folder.mkdir(parents=True, exist_ok=True)
config = setup.write_isolated_config(folder)
config.write_text(config.read_text(encoding="utf-8") + "\nfeatures:\n  profile: full\n", encoding="utf-8")
os.environ["CARLEGID_CONFIG"] = str(config)
if sys.argv[3] == "eager":          # every tools package, tools.py and computing agent.py loaded, as before I217 M2 g
    for package in sys.argv[4:]:
        module = importlib.import_module(package)
        for name in dir(module):
            getattr(module, name)
from engine.core import settings as settings_module
settings_module.get_settings.cache_clear()
settings = settings_module.get_settings()
settings.ensure_directories()
from engine.app.container import build_services
services = build_services(settings)
from engine.tools.framework.registry import default_tools
tools = {t.name: {"schema": t.schema(), "class": f"{type(t).__module__}:{type(t).__qualname__}",
                  "keyword_only": t.keyword_only, "owner_only": t.owner_only, "ops": repr(t.ops())}
         for t in services.tools.all()}
loaded = sorted(m for m in sys.argv[4:] if m.endswith(".agent") and m in sys.modules)
print(json.dumps({"tools": tools, "agents_loaded": loaded,
                  "keywords": [list(e) for e in getattr(services.tool_selector, "_added_keyword_tools", [])],
                  "policies": dict(sorted(services.permissions._policies.items())),
                  "default_tools": [t.name for t in default_tools()]}, sort_keys=True, default=repr))
"""


def test_the_registered_tools_are_identical_lazy_or_eager(tmp_path):
    results = {}
    for mode in ("lazy", "eager"):
        done = subprocess.run([sys.executable, "-c", CHILD_REGISTRY, str(ROOT), str(tmp_path / mode), mode, *PACKAGES,
                               *TOOL_MODULES, *COMPUTED_AGENTS], cwd=ROOT, capture_output=True, text=True, timeout=300)
        assert done.returncode == 0, done.stderr[-3000:]
        results[mode] = json.loads(done.stdout.strip().splitlines()[-1])
    assert len(results["lazy"]["tools"]) > 100 and results["lazy"]["keywords"]
    assert results["lazy"]["agents_loaded"] == [] and results["eager"]["agents_loaded"] == list(COMPUTED_AGENTS)
    for key in ("tools", "keywords", "policies", "default_tools"):
        assert results["lazy"][key] == results["eager"][key], key
