"""
Response contracts of Settings > Models and engines (engine/api/routes/system/models_engines.py, the rows of
engine/api/models_engines.py): one row per task with its model, its engine, the choices the page may change and the
state (installed / in use / measured; None = not known without a probe).
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class TaskChoice(Contract):
    key: str                    # engine (a chat model's engine preference) | a setting: knowledge.reranker ...
    value: Any                  # the value in force (a text, or true / false)
    options: list[Any]          # the values the page may write
    auto: bool                  # the value is "auto"
    editable: bool
    reason: str                 # why not editable: selector_off | feature_off | not_configured | ""
    model: str                  # engine: the model whose engine this is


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


class ModelsAndEngines(Contract):
    selector: bool              # engines.selector
    calibrated: bool            # "auto" reads a calibration of this machine
    tasks: list[TaskRow]


class ModelsAndEnginesChanged(ModelsAndEngines):
    written: str                # the key written ("" = nothing changed)
    backup: str | None          # the copy of config/settings.local.yaml kept before writing
