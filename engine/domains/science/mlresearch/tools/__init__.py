"""
Tools of the AI / ML Research domain agent (engine/domains/science/mlresearch/agent.py). Every number is COMPUTED by
engine/domains/science/mlresearch (statistics, budgets, architecture arithmetic, file headers, leakage) or MEASURED (nvidia-smi, the
profiler, the run's own logs), never by the model.

  ml_stats      (read-only) seeds -> mean +- CI; paired / unpaired tests, bootstrap, Holm; seeds needed
  ml_arch       (read-only) shapes / params / FLOPs / receptive field of a model description; sequence scaling;
                the exponent of a measured synthetic benchmark checked against a claim
  ml_budget     (read-only) GPU memory of a run, the largest batch that fits the MEASURED free VRAM, the savings of
                mixed precision / checkpointing / accumulation / LoRA / QLoRA; which Ollama models hold the VRAM;
                a toy model measured on this GPU
  ml_free_vram  unloads Ollama models to free the GPU: ALWAYS asks the user (the chat model is never evicted silently)
  ml_inspect    (read-only) .safetensors / .gguf / .pt .pth .ckpt (restricted unpickler: no code runs) / .onnx /
                TensorBoard events / Hugging Face model folders; licences
  ml_data       (read-only) splits, train / validation / test leakage (exact + near duplicates), data hash, card
  ml_runs       (read-only) the project's experiment registry: runs, comparisons with statistics, ablations, curves,
                the reproducibility report
  ml_log        (writes NEW runs / charts) a run into the registry (config, git commit, seed, data hash, metrics,
                artefacts, reproducibility); TensorBoard / wandb imports; loss-curve charts (PNG)
  ml_train      training as a background job of the chat (sandbox, GPU, network off unless a declared download):
                live metrics through carlegid_ml.Tracker, early stop on NaN / divergence, checkpoints, resume;
                LoRA / QLoRA through scripts/training/train_lora.py (plan first)
  ml_profile    runs a script under torch.profiler (sandboxed) and names the bottleneck
  ml_hub        Hugging Face Hub: model / dataset info and licence (declared), downloads only with the user's consent
                AND a confirmation; pickle checkpoints are never downloaded
"""

from __future__ import annotations

# Split by responsibility into: common, arch, budget, data, free_vram, hub, inspect, log, profile, runs, stats,
# train, catalog. Every name of the old module stays importable from here: its imports, then its definitions (re-
# exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "pathlib": ("Path",),
    "typing": ("Any",),
    "engine.domains.framework.spec": ("OnlineService",),
    "engine.core.i18n": ("msg",),
    "engine.tools.framework.base": ("Tool", "ToolContext", "ToolResult", "truncate"),
    "engine.domains.science.mlresearch.tools.common": (
        "ARXIV", "ERRORS", "HF_DOWNLOAD", "MAX_RESULT_CHARS", "RESULT_NOTE", "_agent", "_args", "_chart", "_elsewhere",
        "_existing", "_helper_failure", "_json", "_nested", "_outputs", "_path", "_plain", "_require", "_result",
        "_settings", "_store", "measured_vram",
    ),
    "engine.domains.science.mlresearch.tools.arch": ("MlArchTool", "_description"),
    "engine.domains.science.mlresearch.tools.budget": ("MlBudgetTool", "_setup", "_shape"),
    "engine.domains.science.mlresearch.tools.data": ("MlDataTool", "_split_records"),
    "engine.domains.science.mlresearch.tools.free_vram": ("MlFreeVramTool",),
    "engine.domains.science.mlresearch.tools.hub": (
        "HF_INFO", "HUB", "MlHubTool", "PICKLE_SUFFIXES", "_repo", "_client",
    ),
    "engine.domains.science.mlresearch.tools.inspect": ("MlInspectTool",),
    "engine.domains.science.mlresearch.tools.log": ("MlLogTool",),
    "engine.domains.science.mlresearch.tools.profile": ("MlProfileTool",),
    "engine.domains.science.mlresearch.tools.runs": ("MlRunsTool",),
    "engine.domains.science.mlresearch.tools.stats": ("MlStatsTool",),
    "engine.domains.science.mlresearch.tools.train": (
        "JOB_PREFIX", "MlTrainTool", "_job", "_jobs", "_jobs_file", "_save_jobs", "_set_status", "job_status",
    ),
    "engine.domains.science.mlresearch.tools.catalog": ("AGENT_TOOLS",),
}, modules=("asyncio", "json", "math", "shlex", "shutil", "time", "yaml"))
