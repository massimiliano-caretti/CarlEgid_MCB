"""
Context diet per agent: what one delegated run sends to the model.

  - catalogue style (engine/domains/framework/compute_catalogue.py) for mech_compute / elec_compute / phys_compute: one line per
    common operation, every operation still in the enum, operation="catalogue" gives the arguments of any operation
    (computed from the signature, so an operation never lacks its arguments);
  - the coder specialist below 25 tools, the documents specialist without places / deep research;
  - rarely used shared tools dropped per agent (the generic calculator where an own compute tool exists, music's
    voice list, summaries and web pages);
  - scripts/dev/agent_context_cost.py measures the role prompt + schemas of every agent.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

COMPUTE_TOOLS = [("engine.domains.engineering.mechanics.tools", "MechComputeTool", "planetary", 1200),
                 ("engine.domains.engineering.electrical.tools", "ElecComputeTool", "earth_rod", 1200),
                 ("engine.domains.science.physics.tools", "PhysComputeTool", "doppler_sound", 1200)]


def _tool(module, name):
    import importlib
    return getattr(importlib.import_module(module), name)()


@pytest.mark.parametrize("module,name,rare,limit", COMPUTE_TOOLS)
def test_catalogue_style_descriptions(module, name, rare, limit):
    import importlib

    tool = _tool(module, name)
    catalogue = importlib.import_module(module).CATALOGUE_OF
    enum = tool.input_schema["properties"]["operation"]["enum"]
    assert enum[0] == "catalogue" and rare in enum                          # every operation still callable
    assert len(tool.description) <= limit, len(tool.description)            # was 4.7k-8.6k characters
    assert "operation='catalogue'" in tool.description and rare not in tool.description
    for common in catalogue.common:             # named in the description; arguments in the catalogue (specs)
        assert common in tool.description and common in enum and common in catalogue.specs()


@pytest.mark.parametrize("module,name,rare,limit", COMPUTE_TOOLS)
def test_catalogue_operation_gives_the_arguments(module, name, rare, limit):
    tool = _tool(module, name)
    context = SimpleNamespace()
    one = asyncio.run(tool.run({"operation": "catalogue", "args": {"operation": rare}}, context))
    assert one.ok and one.output.startswith(f"{rare} {{") and "optional" in one.output
    everything = asyncio.run(tool.run({"operation": "catalogue"}, context))
    enum = tool.input_schema["properties"]["operation"]["enum"]
    assert everything.ok and all(f"{op} {{" in everything.output for op in enum[1:])
    unknown = asyncio.run(tool.run({"operation": "catalogue", "args": {"operation": "warp_drive"}}, context))
    assert "unknown operation 'warp_drive'" in unknown.output


def test_operations_without_written_hints_get_their_signature():
    from engine.domains.science.physics.tools import CATALOGUE_OF

    for name in ("doppler_sound", "decibels", "stokes_settling"):           # listed with no arguments before
        text = CATALOGUE_OF.lookup({"operation": name})
        assert text.startswith(f"{name} {{") and "{}" not in text.split(".")[0], text
    assert "source_speed_m_s=0.0" in CATALOGUE_OF.lookup({"operation": "doppler_sound"})
    qubits = CATALOGUE_OF.lookup({"operation": "qubits"})
    assert "gate: H|X" in qubits and "every keyword argument: count, circuit" in qubits


def test_signature_brief_and_full():
    from engine.domains.framework.compute_catalogue import signature

    def sample(a, b=None, c=2.5, *, d="x"):
        return a

    assert signature(sample) == "a, b?, c=2.5, d='x'"
    assert signature(sample, brief=True) == "a, b?, c?, d?"


def test_a_catalogue_computation_still_runs():
    from engine.domains.engineering.mechanics.tools import MechComputeTool

    async def status(*_args, **_kwargs):
        return None

    result = asyncio.run(MechComputeTool().run({"operation": "fit", "args": {"designation": "H7/g6", "size": "25 mm"}},
                                               SimpleNamespace(status=status)))
    assert result.ok and "computed by CarlEgid" in result.output


def test_coder_and_documents_specialists():
    from engine.agents.specialists.specialists import SPECIALISTS

    coder = SPECIALISTS["coder"].tool_names
    assert len(coder) < 25 and len(set(coder)) == len(coder)
    assert not {"locate_me", "show_to_user", "look_at_image_url", "view_webpage", "deep_research", "git_clone",
                "save_skill", "search_documents"} & set(coder)
    assert {"edit_file", "apply_patch", "run_tests", "search_code", "git_commit", "lookup_api"} <= set(coder)
    documents = SPECIALISTS["documents"].tool_names
    assert not {"locate_me", "deep_research", "view_webpage", "look_at_image_url"} & set(documents)
    assert {"create_document", "web_search", "generate_image"} <= set(documents)


def test_rarely_used_shared_tools_dropped():
    from engine.domains.framework import registry

    for name in ("aeronautics", "architecture", "astronautics", "mechanics", "naval", "robotics", "electrical",
                 "electronics", "fabrication", "chemistry", "physics"):
        assert "math" not in registry.get(name).tools, name                  # their own compute tool + run_python
    music = registry.get("music").tools
    assert not {"list_voices", "summarize_document", "fetch_webpage"} & set(music)
    assert {"generate_music", "save_voice", "speak_with_voice"} <= set(music)      # moved into the agent: kept
    assert not {"word_revisions", "read_feed", "compile_latex"} & set(registry.get("writing").tools)
    assert "python_session" not in registry.get("mathematics").tools and "run_python" in registry.get("mathematics").tools


def test_cost_script_measures_prompt_and_schemas(monkeypatch):
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[5] / "scripts" / "dev" / "agent_context_cost.py"
    spec = importlib.util.spec_from_file_location("agent_context_cost", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    row = module._row("x", "domain", "a prompt", {"t": json.dumps({"name": "t"})}, lambda text: len(text))
    assert row["prompt_tokens"] == 8 and row["schema_tokens"] == len(json.dumps({"name": "t"}))
    assert row["total_tokens"] == row["prompt_tokens"] + row["schema_tokens"] and row["tools"] == 1
