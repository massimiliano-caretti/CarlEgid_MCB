"""
I217 M1 i: ToolRegistry([]) is an EMPTY registry (None = the default catalogue), and with agent.domain_agents off the
domain agents are not even imported when the services are built (registry.install returns first).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from engine.tools.framework.registry import ToolRegistry, default_tools

ROOT = Path(__file__).resolve().parents[4]


def test_an_empty_list_is_an_empty_registry():
    assert ToolRegistry([]).all() == []
    assert len(ToolRegistry().all()) == len(default_tools()) > 100


CHILD = """
import sys
from types import SimpleNamespace
from engine.domains.framework import registry
settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=False, domain_agents_disabled=[]))
registry.install(SimpleNamespace(settings=settings, tool_selector=None, permissions=None, tools=None))
print(sum(name.startswith("engine.domains.") and name.endswith(".agent") for name in sys.modules))
"""


def test_domain_agents_off_imports_no_agent():
    done = subprocess.run([sys.executable, "-c", CHILD], cwd=ROOT, capture_output=True, text=True, check=True)
    assert done.stdout.strip().splitlines()[-1] == "0"
