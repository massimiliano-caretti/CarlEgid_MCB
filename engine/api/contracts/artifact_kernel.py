"""Response contracts of the artifacts' `kernel` capability (engine/api/routes/files/artifact_kernel.py)."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class KernelInfo(Contract):
    """A notebook's machine kernel (engine/tools/code/notebook_kernel.py NotebookKernel.describe)."""

    session: str
    alive: bool
    busy: bool
    where: str                        # machine (the browser kernel is a later phase)
    name: str                         # the Jupyter kernel's name: python3
    seq: int                          # the last event's number (the long poll's `after`)


class KernelState(Contract):
    """Whether this viewer may run the notebook, why not, and its kernel. A viewer who is not the owner gets the
    first four fields only."""

    enabled: bool                     # interface.notebook_kernel
    is_owner: bool
    can_run: bool
    reason: str                       # why not, in the viewer's language ("" = he may)
    permission: str                   # unset | allowed | denied (the owner's decision for this notebook)
    kernel: KernelInfo | None = None
    holder: dict[str, Any] | None = None   # {key, title, busy}: another notebook holds the kernel budget
    limits: dict[str, Any] = {}
    folder: str = ""                  # the kernel's working folder (the owner only)


class KernelRun(Contract):
    """A cell queued in the kernel, or the destructive-action guard's question (needs_confirmation)."""

    cell: str
    run: str = ""
    code_hash: str = ""
    session: str = ""
    needs_confirmation: bool = False
    confirm: dict[str, Any] | None = None


class KernelEvents(Contract):
    """The events after `after` (a long poll), or a resync with every run kept when the page was too far behind."""

    resync: bool
    events: list[dict[str, Any]]
    seq: int
    closed: bool
    reason: str = ""
    runs: list[dict[str, Any]] = []


class KernelClosed(Contract):
    closed: bool


class KernelAcknowledged(Contract):
    acknowledged: int


class KernelGraph(Contract):
    """Per cell id: {defines, uses, parsed} (the names a cell binds and reads; parsed false = not followed)."""

    cells: dict[str, Any]


class KernelOutputText(Contract):
    name: str
    text: str
    size: int
