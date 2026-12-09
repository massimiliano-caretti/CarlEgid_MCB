"""
Response contracts of Settings > Models and engines (engine/api/routes/system/models_engines.py, the rows of
engine/api/models_engines.py): one row per task with its model, its engine, the choices the page may change and the
state (installed / in use / measured; None = not known without a probe), and the coding model the coding bench
measured better on this computer.
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract, Number


class TaskChoice(Contract):
    key: str                    # engine (a chat model's engine preference) | a setting: knowledge.reranker ...
    value: Any                  # the value in force (a text, or true / false)
    options: list[Any]          # the values the page may write
    auto: bool                  # the value is "auto"
    editable: bool
    reason: str                 # why not editable: selector_off | feature_off | not_configured | ""
    model: str                  # engine: the model whose engine this is


class EngineSpeed(Contract):
    """One engine's measure of a chat model on this computer (the engine calibration, block E2)."""
    decode_tps: Number          # tokens written per second, median of the prompts
    ttft_s: Number              # seconds to the first token, median
    measured_at: Number         # when (seconds since the epoch)


class TaskRow(Contract):
    task: str                   # chat | coding | vision | embedding | reranker | pdf | transcription | voice |
                                # separation | image | video | music
    model: str
    also: list[str]             # the other models (vision's quality model, the accurate transcription, ...)
    engine: str                 # the program serving it now ("" = none / not known)
    choices: list[TaskChoice]
    installed: bool | None
    in_use: bool | None
    measured: bool | None
    detail: str                 # what is missing, or a measured speed (engine text)
    licence: bool               # the weights' licence is unclear (personal use): the page warns
    available: bool             # False: the feature is not part of this profile
    speeds: dict[str, EngineSpeed] = {}   # chat / coding: engine -> its measure here ({} = none, or selector off)


class CodingBenchSide(Contract):
    """One model's coding bench run on this computer, counted on the tasks both runs graded."""
    model: str
    run: str                    # the bench run (data/bench/runs/<run>)
    label: str
    measured_at: str            # the run's day (YYYY-MM-DD)
    tasks: int
    passed: int
    false_done: int             # claimed done, hidden tests failed
    median_s: Number            # median seconds per task
    peak_vram_mb: int | None    # the machine's peaks during the run (other programs included)
    peak_ram_mb: int | None


class CodingModelFit(Contract):
    where: str                  # gpu | split | cpu | "" (not estimated: the run on this computer is the evidence)
    needed_mb: int              # the memory planner's weights + KV cache of the coding context (0 = not estimated)
    gpu_mb: int
    ram_mb: int                 # the RAM the planner leaves usable


class CodingModelProposal(Contract):
    """A coding model the coding bench measured on this computer that clearly beats router.agent_model
    (engine/api/coding_model_proposal.py): nothing changes until the owner accepts it."""
    id: str
    key: str                    # router.agent_model: what accepting writes
    model: str                  # the proposed model (its installed name)
    suite: str                  # v2
    tasks: int                  # the tasks both runs graded
    only_candidate: int         # passed by the proposed model only
    only_current: int           # passed by the current model only
    p_value: Number             # one-sided exact McNemar test on those tasks
    current: CodingBenchSide
    candidate: CodingBenchSide
    fit: CodingModelFit


class ModelsAndEngines(Contract):
    selector: bool              # engines.selector
    calibrated: bool            # "auto" reads a calibration of this machine
    tasks: list[TaskRow]
    coding_proposal: CodingModelProposal | None = None


class ModelsAndEnginesChanged(ModelsAndEngines):
    written: str                # the key written ("" = nothing changed)
    backup: str | None          # the copy of config/settings.local.yaml kept before writing
