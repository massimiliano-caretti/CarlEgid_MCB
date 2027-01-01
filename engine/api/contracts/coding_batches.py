"""Response contracts of `carlegid batch` (engine/api/routes/chat/coding_batches.py, engine/coding/batch/)."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class BatchCapacity(Contract):
    model: str
    model_slots: int
    jobs: int                              # how many items may run at once now (engine/coding/batch/capacity.py)
    ram_fits: int | None = None            # sessions the free RAM holds now (None: RAM not readable)
    limited_by: list[str]
    ram: dict[str, Any] | None = None
    vram: dict[str, Any] | None = None
    turn_slots: dict[str, Any]
    session_container: bool


class BatchView(Contract):
    id: str
    state: str                             # running | finished | no_news (the CLI stopped reporting)
    total: int
    counts: dict[str, int]
    items: list[dict[str, Any]]


class BatchList(Contract):
    batches: list[BatchView]


class BatchIssue(Contract):
    number: int
    title: str
    url: str
    message: str                           # the item's message, the issue fenced as untrusted data


class BatchCommit(Contract):
    branch: str
    base: str
    commit: str                            # "" = nothing changed, no commit made
    commits: int
    file_count: int
    insertions: int
    deletions: int
    files: list[dict[str, Any]]
    tests: dict[str, Any]


class BatchPullRequest(Contract):
    url: str
    number: int
    branch: str
    base: str
