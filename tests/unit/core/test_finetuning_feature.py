"""
The fine-tuning backend as a feature module (engine/core/features.py "finetuning"): declared like every feature, its
packages live in the training Python (feature_packages.ELSEWHERE, never in engine.txt nor a profile lock), and what
it gates - the domain run's finetune_read / finetune_run, carlegid mcp-serve's offer and resources, the start-up's
resumable runs, the toolbox groups - is there with the feature on (the full profile: as before) and gone with it off;
the doctor's row names the training Python's missing packages.
"""

from __future__ import annotations

import ast
import asyncio
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core import feature_packages, features

ROOT = Path(__file__).resolve().parents[3]
FINETUNE_TOOLS = {"finetune_read", "finetune_run"}


def _settings(disabled=(), profile="full", custom=()):
    return SimpleNamespace(features=SimpleNamespace(profile=profile, custom=list(custom), disabled=list(disabled)))


OFF = _settings(disabled=["finetuning"])


def test_the_feature_is_declared_with_its_packages_elsewhere():
    feature = features.FEATURES["finetuning"]
    assert feature.profiles == ("full",) and feature.label == "Fine-tuning"
    assert "finetuning" in features.active(_settings()) and "finetuning" not in features.active(OFF)
    assert "finetuning" in features.active(_settings(profile="custom", custom=["finetuning"]))
    assert "finetuning" not in features.active(_settings(profile="coding"))
    assert [p.module for p in feature_packages.PACKAGES["finetuning"]] == ["jinja2"]   # the data builder's templates
    elsewhere = feature_packages.ELSEWHERE["finetuning"]
    assert elsewhere.python_setting == "mlresearch.python"
    required = {p.distribution for p in elsewhere.packages if p.required}
    tree = ast.parse((ROOT / "scripts" / "training" / "train_lora.py").read_text(encoding="utf-8"))
    declared = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                    and getattr(node.targets[0], "id", "") == "REQUIRED")
    assert required == set(declared)                                  # what the plan itself checks
    engine_txt = (ROOT / "requirements" / "engine.txt").read_text(encoding="utf-8").lower()
    assert not any(re.search(rf"^{re.escape(p.distribution.lower())}\b", engine_txt, re.M) for p in elsewhere.packages)
    assert feature_packages.unavailable({"finetuning"}) == {}          # never unavailable for a missing training package


def test_gated_keeps_what_declares_no_feature_or_a_running_one():
    from engine.domains.science.mlresearch.tools import AGENT_TOOLS

    class Loose:
        requires_feature = object()                                 # not a name: kept (a mock, a stray attribute)

    on = {tool.name for tool in features.gated(AGENT_TOOLS, _settings())}
    off = {tool.name for tool in features.gated(AGENT_TOOLS, OFF)}
    assert on == {tool.name for tool in AGENT_TOOLS} and on - off == FINETUNE_TOOLS
    assert features.gated([Loose, len], OFF) == [Loose, len]


def test_a_domain_run_offers_the_finetune_tools_only_with_the_feature():
    from engine.agents.delegation.helpers import MAX_DEPTH
    from engine.domains.framework import registry

    def tools(settings):
        context = SimpleNamespace(services=SimpleNamespace(settings=settings), restricted=False, user_id=None,
                                  computer_access=True, delegation_depth=MAX_DEPTH, agent_label="")
        return {tool.name for tool in registry.domain_run("mlresearch", context).extra_tools}

    with_it, without = tools(None), tools(OFF)                       # None: the defaults, profile full
    assert FINETUNE_TOOLS <= with_it and with_it - without == FINETUNE_TOOLS


def test_mcp_serve_offers_and_serves_nothing_of_it_when_off():
    from engine.integrations import mcp_resources, mcp_server

    assert mcp_server._domain_tool("finetune_read", SimpleNamespace(settings=_settings())).name == "finetune_read"
    assert mcp_server._domain_tool("finetune_read", SimpleNamespace(settings=OFF)) is None
    assert mcp_resources.listed(SimpleNamespace(settings=OFF)) == []
    with pytest.raises(mcp_resources.ResourceNotFound, match="feature is off"):
        mcp_resources.read(SimpleNamespace(settings=OFF), "file:///tmp/run/metrics.json")


def test_no_resumable_run_is_offered_when_off():
    from engine.app.warm_up import resumable_runs

    assert asyncio.run(resumable_runs(SimpleNamespace(settings=OFF))) == "fine-tuning feature off"


def test_the_tools_carry_their_feature_and_stay_in_the_agents_group():
    from engine.agents.tool_choice.toolbox import groups_of
    from engine.domains.science.mlresearch.tools.catalog import FinetuneReadTool, MlStatsTool
    from engine.tools.framework.catalogue import feature_of

    tool = FinetuneReadTool()
    assert feature_of(tool) == "finetuning" and feature_of(MlStatsTool()) == "agents"
    assert {"feature:finetuning", "feature:agents"} <= groups_of(tool)


def test_the_doctor_row(monkeypatch):
    from engine.domains.framework import dependencies
    from engine.maintenance.doctor_finetuning import finetuning_check

    off = asyncio.run(finetuning_check(SimpleNamespace(settings=OFF)))
    assert off["id"] == "finetuning" and off["status"] == "info" and off["detail"] == "Off"
    present = {"torch", "transformers", "peft"}
    probed = []

    def check(deps, settings=None, **kwargs):
        probed.extend(dep.python_setting for dep in deps)
        return [dependencies.Status(dep, dep.target in present) for dep in deps]

    monkeypatch.setattr(dependencies, "check", check)
    missing = asyncio.run(finetuning_check(SimpleNamespace(settings=None)))
    assert set(probed) == {"mlresearch.python"}
    assert missing["status"] == "info" and missing["detail"].endswith("needs: accelerate")
    assert "pip install accelerate" in missing["hint"] and "installs nothing" in missing["hint"]
    present.add("accelerate")
    ready = asyncio.run(finetuning_check(SimpleNamespace(settings=None)))
    assert ready["status"] == "ok" and ready["detail"].startswith("Training Python ready: torch, transformers, peft")
    assert "bitsandbytes, liger-kernel, unsloth, unsloth_zoo" in ready["detail"]


def test_feature_blocks_keep_the_text_while_the_feature_runs_and_drop_it_when_off():
    text = "1. a\n<!-- feature: finetuning -->\n2. b\n   c\n<!-- /feature -->\n3. d"
    assert features.feature_blocks(text, _settings()) == "1. a\n2. b\n   c\n3. d"
    assert features.feature_blocks(text, OFF) == "1. a\n3. d"
    assert features.feature_blocks("1. a\n<!-- feature: finetuning -->\n2. b\n<!-- /feature -->", OFF) == "1. a\n"
    assert features.feature_blocks("no block", OFF) == "no block"


def test_every_playbook_block_names_a_feature():
    from engine.domains.framework import registry

    for agent in registry.all_agents():
        for name in re.findall(r"<!-- feature: ([\w-]+) -->", registry.playbook_text(agent)):
            assert name in features.FEATURES, (agent.name, name)


def _run(settings):
    from engine.agents.delegation.helpers import MAX_DEPTH
    from engine.domains.framework import registry

    context = SimpleNamespace(services=SimpleNamespace(settings=settings), restricted=False, user_id=None,
                              computer_access=True, delegation_depth=MAX_DEPTH, agent_label="")
    return registry.domain_run("mlresearch", context)


def test_the_playbook_and_ml_train_name_the_finetune_tools_only_with_the_feature():
    from engine.domains.science.mlresearch.tools.train import MlTrainTool

    on, off = _run(None), _run(OFF)
    with_it, without = (next(tool.description for tool in run.extra_tools if tool.name == "ml_train") for run in (on, off))
    assert with_it == MlTrainTool.description                                # on: as before, byte-identical
    assert all(name in with_it for name in FINETUNE_TOOLS) and "resumable fine-tuning runs" in with_it
    assert not any(name in without for name in FINETUNE_TOOLS)
    assert "fine-tuning" not in without and "list (this chat's jobs)." in without
    assert all(name in on.spec.role_prompt for name in FINETUNE_TOOLS) and "<!--" not in on.spec.role_prompt
    assert not any(name in off.spec.role_prompt for name in FINETUNE_TOOLS) and "<!--" not in off.spec.role_prompt
    assert "6. Training:" in off.spec.role_prompt and "\n8. Registry:" in off.spec.role_prompt


def test_ml_train_list_offers_resumable_runs_only_with_the_feature(tmp_path, monkeypatch):
    from engine.domains.science.mlresearch.tools import lora
    from engine.domains.science.mlresearch.tools.train import MlTrainTool

    monkeypatch.setattr(lora, "resumable_lines", lambda context: ["- resumable: toy: finetune_run resume handle=toy"])

    def listing(settings):
        context = SimpleNamespace(workspace=tmp_path, services=SimpleNamespace(settings=settings))
        return asyncio.run(MlTrainTool().run({"action": "list"}, context)).output

    assert "finetune_run resume" in listing(None)
    assert listing(OFF) == "No training job in this chat."
