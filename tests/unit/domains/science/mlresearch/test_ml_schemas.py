"""The AI / ML Research tools' schemas are their real contract under strict validation (catalogues: tools/specs.py)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.domains.science.mlresearch.tools import (
    MlArchTool, MlBudgetTool, MlDataTool, MlFreeVramTool, MlHubTool, MlInspectTool, MlLogTool, MlProfileTool,
    MlRunsTool, MlStatsTool, MlTrainTool)
from engine.domains.science.mlresearch.tools.finetune import FinetuneReadTool
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs


def violations(tool, arguments):
    return tool_argument_check(tool, arguments, True).violations


def test_every_operation_has_a_catalogue_entry():
    for tool, key in ((MlStatsTool(), "operation"), (MlArchTool(), "operation"), (MlBudgetTool(), "operation"),
                      (MlInspectTool(), "operation"), (MlDataTool(), "operation"), (MlRunsTool(), "operation"),
                      (MlLogTool(), "operation"), (MlTrainTool(), "action"), (MlHubTool(), "action")):
        assert set(operation_specs(tool)) == set(tool.input_schema["properties"][key]["enum"]), tool.name


def test_calls_that_work_pass_and_wrong_ones_are_refused():
    assert violations(MlStatsTool(), {"operation": "paired", "args": {"a": [0.81, 0.80, 0.82],
                                                                      "b": [0.79, 0.80, 0.80]}}) == []
    assert violations(MlStatsTool(), {"operation": "seeds", "args": {"values": [0.8]}})        # one seed only
    assert violations(MlStatsTool(), {"operation": "compare", "args": {"methods": {"a": [1, 2]}}})  # baseline
    assert violations(MlArchTool(), {"operation": "analyse", "path": "model.yaml"}) == []
    assert violations(MlArchTool(), {"operation": "analyse", "args": {"description": {
        "input": [3, 32, 32], "layers": [{"type": "Conv2d", "out": 16}, {"type": "relu"}]}}}) == []
    assert violations(MlArchTool(), {"operation": "complexity_fit", "args": {"sizes": [1, 2, 4]}})   # costs
    assert violations(MlBudgetTool(), {"operation": "gpu"}) == []
    assert violations(MlBudgetTool(), {"operation": "fit_batch", "args": {
        "params": 7e9, "dtype": "BF16", "optimizer": "AdamW-8bit", "mode": "lora", "seq_len": 2048}}) == []
    assert violations(MlBudgetTool(), {"operation": "estimate", "args": {"params": 1e9, "dtype": "fp64"}})
    assert violations(MlDataTool(), {"operation": "leakage", "path": "data", "args": {"fields": ["text"]}}) == []
    assert violations(MlRunsTool(), {"operation": "compare", "args": {"metric": "acc",
                                                                       "baseline": "method=old"}}) == []
    assert violations(MlRunsTool(), {"operation": "ablation", "args": {"metric": "acc"}})            # base
    assert violations(MlLogTool(), {"operation": "log", "args": {"metrics": {"loss": [2.0, 1.5], "acc": 0.8},
                                                                  "seed": 3, "config": {"lr": 1e-3}}}) == []
    assert violations(MlTrainTool(), {"action": "start", "script": "train.py", "name": "big",
                                      "args": {"needed_mb": 6000}}) == []
    assert violations(MlTrainTool(), {"action": "status", "name": "toy"}) == []
    assert violations(FinetuneReadTool(), {"operation": "plan", "args": {"data": "d"}})         # base_model
    assert violations(MlFreeVramTool(), {}) == []
    assert violations(MlProfileTool(), {"script": "train.py", "argv": ["--steps", "5"]}) == []


def test_values_the_code_clamps_or_falls_back_on_pass():
    """kind: unknown -> generic; trainable_share clamped to 0..1; effective_batch < 0 -> 1; max_seq raised to the
    plan's minimum: the schema does not refuse what the code accepts."""
    assert violations(MlBudgetTool(), {"operation": "fit_batch", "args": {
        "params": 1e8, "kind": "cnn", "trainable_share": 1.5, "effective_batch": -4}}) == []
    assert violations(FinetuneReadTool(), {"operation": "plan", "args": {"base_model": "m", "data": "d",
                                                                          "max_seq": -1}}) == []
    assert violations(MlBudgetTool(), {"operation": "estimate", "args": {"params": 1e8, "mode": "pretrain"}})
    assert violations(MlBudgetTool(), {"operation": "estimate", "args": {"params": 1e8, "batch": 0}})


def test_hub_repo_is_required_because_run_has_no_default(services):
    """ml_hub's run() has no default repository (_repo('') fails), so the schema keeps it required."""
    tool = MlHubTool()
    assert violations(tool, {"action": "info", "repo": "org/model"}) == []
    assert violations(tool, {"action": "info", "repo": "https://huggingface.co/org/model", "kind": "Dataset"}) == []
    assert violations(tool, {"action": "info"})                                                    # repo
    assert violations(tool, {"action": "download", "repo": "org/model"})                           # files
    context = SimpleNamespace(services=services)
    result = asyncio.run(tool.run({"action": "info"}, context))
    assert not result.ok and "not a Hugging Face repository id" in result.output
