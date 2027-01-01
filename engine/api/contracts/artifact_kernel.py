"""Response contracts of the artifacts' `kernel` capability (engine/api/routes/files/artifact_kernel.py)."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class KernelInfo(Contract):
    """A notebook's machine kernel (engine/tools/code/notebook_kernel.py NotebookKernel.describe)."""

    session: str
    alive: bool
    busy: bool
    where: str                        # machine (the browser kernel's runs never reach the engine: browser_kernel.py)
    name: str                         # the Jupyter kernel's name: python3, julia-1.12, ir
    seq: int                          # the last event's number (the long poll's `after`)
    language: str = "python"          # python | julia | R (the kernel's own word)
    kernel_package: str = ""          # the kernel and its version: "ipykernel 6.29.5", "IJulia 1.34.5", "IRkernel 1.3.2"


class KernelState(Contract):
    """Whether this viewer may run the notebook, why not, and its kernel. A viewer who is not the owner gets the
    first four fields and browser only."""

    enabled: bool                     # interface.notebook_kernel
    is_owner: bool
    can_run: bool
    reason: str                       # why not, in the viewer's language ("" = he may)
    permission: str                   # unset | allowed | denied (the owner's decision for this notebook)
    kernel: KernelInfo | None = None
    holder: dict[str, Any] | None = None   # {key, title, busy}: another notebook holds the kernel budget
    limits: dict[str, Any] = {}
    folder: str = ""                  # the kernel's working folder (the owner only)
    network: str = ""                 # unset | allowed | denied: the owner's decision on this notebook's network
    ro_folder: str = ""               # the folder the owner opened read-only to this notebook ("" = none)
    assistant: bool = False           # interface.notebook_assistant for the owner: the model's suggestions, the code actions
    environments: bool = False        # interface.notebook_environments: the notebook's own packages (kernel/environment)
    languages: dict[str, str] = {}    # python, julia, r -> "" when its cells may run here, else why not (the switch
                                      # interface.notebook_julia_r, or the program / kernel package missing, named)
    # the browser kernel (interface.notebook_browser_kernel; runtime/browser_kernel.py describe): {on, ready, reason,
    # pyodide, python, packages: {name: version}, seconds, memory_mb, records, fetch}; for every viewer
    browser: dict[str, Any] | None = None
    widgets: bool = False             # interface.notebook_widgets: the page draws ipywidgets (runtime/kernel_widgets.py)
    widgets_reason: str = ""          # the owner only: what is missing (ipywidgets not in its folder), "" = ready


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
    widgets: dict[str, Any] | None = None   # with a resync: the kernel's widget models, as Jupyter saves them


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


class KernelCompletion(Contract):
    """The running kernel's completion at the cursor: the names, the span [start, end) they replace (code points),
    their kinds when the kernel says; empty with running false (no kernel) or busy true (a cell runs)."""

    matches: list[str]
    start: int
    end: int
    types: list[str] = []
    running: bool
    busy: bool = False


class KernelNetworkDecision(Contract):
    """The owner's decision on the notebook's network; closed: a kernel running with the network was shut down."""

    capability: str
    state: str
    closed: bool


class KernelReadOnlyFolder(Contract):
    """The folder the owner opened read-only to the notebook ("" = none); closed: a kernel reading the old one was
    shut down."""

    folder: str
    closed: bool


class KernelRunRecords(Contract):
    """The run records of a CodiCEBook (engine/assistant/artifacts/runtime/provenance_view.py): every record kept,
    compact, oldest first ({run, cell, code_hash, status, error, started, finished, seconds, count, session,
    environment, depends, files_known, inputs, written, outputs, same_as_before, input_changed {path, state: changed |
    missing}}), the environments summarised by id,
    and per code cell of the saved notebook {run, recorded, matches}; with ?run=, that record whole (record) and its
    environment."""

    records: list[dict[str, Any]] = []
    environments: dict[str, Any] = {}
    cells: dict[str, Any] = {}
    limit: int = 0
    environment_now: str = ""                     # the id the environment installed now would have
    environment_browser: str = ""                 # the same for the browser kernel (the local Pyodide); "" = none
    record: dict[str, Any] | None = None
    environment: dict[str, Any] | None = None


class KernelRedoPlan(Contract):
    """What "redo this" would run, said before anything runs: the steps (one per cell, in the order they ran), the
    runs no longer kept, the seconds they took, the recorded environment against the installed one, the input files
    hashed again ({path, root, cell, state: same | changed | missing | not checked})."""

    run: str
    steps: list[dict[str, Any]]
    missing: int
    seconds: float
    environment: dict[str, Any]
    recorded_at: float | None = None
    inputs: list[dict[str, Any]] = []


class KernelEnvironment(Contract):
    """A CodiCEBook's own environment (engine/assistant/artifacts/runtime/kernel_env.py): the packages the SAVED
    notebook declares, its setup key, whether it is built or building, what CarlEgid's environment lacks (missing:
    downloaded from the package registries by the build) or has (present: used read-only), the owner's recorded
    approval of this key {key, requirements, missing, by, at}, the key of the running kernel's environment ("" = the
    agent's, None = no kernel) and, while building or after a failure, the build's log. Off: enabled false and why."""

    enabled: bool
    reason: str = ""
    declared: list[str] = []
    refused: list[str] = []                       # declared lines that are not package lines (never built)
    key: str = ""
    built: bool = False
    building: bool = False
    ok: bool | None = None                        # the last build of this key (None: none, or still running)
    detail: str = ""
    seconds: float | None = None
    missing: list[str] = []
    present: list[str] = []
    approved: dict[str, Any] | None = None
    approvals: int = 0
    running: str | None = None
    network: str = ""                             # the build's network policy: registries (the kernel stays offline)
    log: str = ""


class KernelBrowserRecorded(Contract):
    """A browser run of the owner's recorded (runtime/browser_kernel.py record): recorded false with
    interface.notebook_run_records at 0."""

    recorded: bool
    run: str


class KernelCommSent(Contract):
    """The page's message reached one of the kernel's widgets (engine/tools/code/notebook_comms.py)."""

    sent: bool
