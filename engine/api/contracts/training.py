"""Answers of the Training page's routes (engine/api/routes/system/training.py, UNS-1): the fields the page reads."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class TrainingCatalog(Contract):
    """What the page offers to pick: local models, datasets, saved configurations, the hyperparameter fields."""

    models: list[dict]
    datasets: list[dict]
    configs: list[dict]
    fields: list[dict]
    defaults: dict
    kinds: list[dict] = []                 # UNS-28: lora, embedding, voice (and vision, on hold)
    devices: dict = {}                     # PC-5.2: the GPUs found, each Devices choice and why one is not offered


class TrainingState(Contract):
    """The runs newest first, the active one's handle, the queue and whether its worker runs."""

    runs: list[dict]
    active: str
    queue: list[dict]
    queue_running: bool


class TrainingResult(Contract):
    """A tool operation's structured result (finetune_read / finetune_run): its operation and fields."""

    operation: str


class TrainingStart(Contract):
    """A start: run now (the tool's result in `started`) or queued (the entry in `queued`)."""

    started: dict | None = None
    queued: dict | None = None


class TrainingConfig(Contract):
    """A configuration's checked arguments (and its YAML text when asked)."""

    args: dict
    text: str | None = None


class TrainingConfigSaved(Contract):
    name: str
    path: str


class TrainingRemoved(Contract):
    removed: bool
    id: Any = None


class TrainingHistory(Contract):
    """FEAT-1: the readings written after byte `since` of a run's metrics/history.jsonl, and the offset to ask next."""

    points: list[dict[str, Any]]
    next: int


class TrainingLogs(Contract):
    """UNS-10: a run's training-log folders (empty when it wrote none) and the commands to look at them."""

    folder: str
    tensorboard: str
    wandb: str
    commands: list[str]


class TrainingComparison(Contract):
    """CA-7: runs side by side (each with its recorded fields), the fields in order, those that differ, and those a
    "repeat with one change" can edit."""

    runs: list[dict[str, Any]]
    fields: list[dict[str, Any]]
    differing: list[str]
    repeatable: list[str]


class TrainingRepeat(Contract):
    """CA-7: the new configuration a "repeat with one change" wrote (the run's own, one field edited)."""

    name: str
    path: str
    source: str
    field: str
    args: dict


class TrainingGates(Contract):
    """PC-5.3: the evaluation gate's summary per run that has one, the gate running (or the last one), the gate
    settings, and the run whose gate this call started (training_gate_auto on; "" otherwise)."""

    gates: dict[str, dict[str, Any]]
    job: dict[str, Any] | None = None
    settings: dict[str, Any]
    started: str = ""


class TrainingGateCatalog(Contract):
    """PC-5.3: the models a gate can compare (Ollama and the PyTorch worker), the benchmarks, the gate settings."""

    models: list[dict[str, Any]]
    benchmarks: list[dict[str, Any]]
    settings: dict[str, Any]


class TrainingGateView(Contract):
    """PC-5.3: a run's gate record (null before any), its export lock, the models proposed, the prompt sources."""

    run: str
    record: dict[str, Any] | None = None
    lock: dict[str, Any]
    defaults: dict[str, str]
    sources: dict[str, int]
    has_adapter: bool
    adapter_path: str
    base_folder: str
    job: dict[str, Any] | None = None


class TrainingGateJob(Contract):
    """PC-5.3: the gate just started, or the one asked to stop."""

    job: dict[str, Any] | None = None
    stopped: bool | None = None


class TrainingGuidedDataset(Contract):
    """PC-5.4: a dataset as the guided path's Data step sees it at once (ready, rows, the sample and its reading)."""

    path: str
    exists: bool
    ready: bool = False


class TrainingGuidedCheck(Contract):
    """PC-5.4: the dataset importer's dry run of a dataset: format, rows, splits, tokens and the problems in codes."""

    path: str
    ready: bool
    facts: dict[str, Any]
    problems: list[dict[str, Any]]
    rows: dict[str, Any] = {}
    splits: dict[str, Any] = {}


class TrainingGuidedPrepared(Contract):
    """PC-5.4: the NEW training-ready folder the importer made (or its earlier identical import), with its facts."""

    folder: str
    cached: bool
    summary: dict[str, Any]
    facts: dict[str, Any]


class TrainingGuidedSampleRead(Contract):
    """PC-5.4: the sample confirmed as read (sample_read.json) and the dataset's facts after."""

    sha256: str
    facts: dict[str, Any]
