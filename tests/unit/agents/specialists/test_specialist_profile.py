"""
A built-in specialist the profile left without its tools (L5 2026-11-11, minimal profile: the coder had no run_python /
run_shell, wrote a script it could not run, 8 minutes on a standard deviation): not listed, not offered by name, and
refused at once with what to use instead; the main agent's missing code runner names the math tool.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.delegation.outcome import ERROR
from engine.agents.loop.tools import _compute_hint
from engine.agents.specialists import specialists
from engine.agents.specialists.specialist_runner import available_agents, run_specialist_outcome
from engine.tools.orchestration.agent_list import specialist_lines


class Registry:
    def __init__(self, names):
        self.names = set(names)

    def get(self, name):
        return SimpleNamespace(name=name, read_only=True, group="") if name in self.names else None


MINIMAL = {"list_directory", "read_file", "write_file", "web_search", "fetch_webpage", "deep_research", "view_webpage",
           "download_file", "look_at_image_url", "show_to_user", "locate_me", "math", "update_working_memory"}


def _services(names):
    return SimpleNamespace(tools=Registry(names), settings=SimpleNamespace(features=SimpleNamespace(profile="minimal"),
                                                                           agent=None))


def test_a_specialist_missing_half_its_tools_is_not_usable():
    coder = specialists.SPECIALISTS["coder"]
    assert not specialists.usable(coder, Registry(MINIMAL))
    assert specialists.usable(specialists.SPECIALISTS["researcher"], Registry(MINIMAL))   # only run_python missing
    assert specialists.usable(coder, Registry(coder.tool_names))
    assert specialists.usable(coder, None)                       # no registry known: nothing is ruled out


def test_it_is_neither_listed_nor_named_and_its_run_is_refused(monkeypatch):
    services = _services(MINIMAL)
    context = SimpleNamespace(services=services, restricted=False, user_id=None)
    monkeypatch.setattr("engine.agents.specialists.specialist_runner._usable_domain_agents", lambda context: [])
    assert "coder" not in available_agents(context).split(", ") and "researcher" in available_agents(context)
    assert not any('agent="coder"' in line for line in specialist_lines(services))
    refused = specialists.unequipped("coder", services.tools, "minimal", lambda: available_agents(context))
    assert "minimal" in refused and "run_python" in refused and "math" in refused
    assert specialists.unequipped("researcher", services.tools, "minimal", lambda: "") == ""
    monkeypatch.setattr("engine.agents.specialists.specialist_runner.budget_refusal", lambda context, agent: "")
    outcome = asyncio.run(run_specialist_outcome("coder", "deviazione standard di 2, 4, 4", context))
    assert outcome.status == ERROR and outcome.report.startswith("ERROR: the coder agent cannot work")


def test_a_missing_code_runner_names_the_math_tool():
    loop = SimpleNamespace(_services=_services(MINIMAL), _tools={"find_tools": None})
    assert 'find_tools "math"' in _compute_hint(loop, "run_python", None)
    loop._tools["math"] = None
    hint = _compute_hint(loop, "run_shell", None)
    assert "math tool" in hint and "find_tools" not in hint
    assert _compute_hint(loop, "edit_file", None) == ""                   # not a code runner
    assert _compute_hint(loop, "run_python", object()) == ""              # installed, only not offered this turn
