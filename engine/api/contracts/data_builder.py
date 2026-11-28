"""Answers of the Synthetic data page's routes (engine/api/routes/system/data_builder.py, UNS-5): what it reads."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class DataBuilderCatalog(Contract):
    """The block kinds (fields, types, defaults), the recipes (the owner's, then the examples) and the defaults."""

    kinds: list[dict]
    recipes: list[dict]
    formats: list[str]
    defaults: dict


class DataBuilderRecipe(Contract):
    """One recipe: its data, its YAML text and whether it is a shipped example."""

    name: str
    recipe: dict
    text: str
    example: bool = False


class DataBuilderSaved(Contract):
    name: str
    path: str


class DataBuilderRemoved(Contract):
    removed: bool
    name: str


class DataBuilderReport(Contract):
    """A validation: every problem, the run order and each block's reads (the recipe normalised and as YAML)."""

    report: dict
    recipe: dict | None = None
    text: str | None = None


class DataBuilderPreview(Contract):
    """The first rows made (values, example or drop reason), the status and the full run's estimate."""

    report: dict
    rows: list[dict]
    status: str
    estimate: dict | None = None


class DataBuilderRun(Contract):
    """A run's state: status, reason, progress (counts, tokens, ETA, overhead per row) and its dataset at the end."""

    id: str
    status: str
    progress: dict | None = None
    dataset: dict | None = None
    reason: Any = None


class DataBuilderRuns(Contract):
    runs: list[dict]
    active: bool
    queue_running: bool
