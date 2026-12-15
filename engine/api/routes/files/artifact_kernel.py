"""
Routes of the artifacts' `kernel` capability (engine/assistant/artifacts/runtime/kernel.py): a CodiCEBook runs its
Python cells on this machine. Called by the interface's bridge for a page's `carlegid.kernel`
(interface/js/components/artifact_kernel_bridge.js). Every route starts from the runtime's check (the viewer may open
the artifact, else 404); then the capability must be declared, the switch on, the artifact a notebook and the viewer
its owner (403, with the reason); running needs the notebook's own "Run cells" switch on too (runtime/kernel_switch.py:
the owner's per-notebook permission record, off by default; switching it on is his consent, off revokes it).

  GET    .../runtime/kernel                      may this viewer run it, why not, the kernel (state)
  PUT    .../runtime/permissions/kernel          the notebook's Run cells switch (allowed: true = on / false = off: its
                                                 running kernel shut down at once, nothing more recorded)
  PUT    .../runtime/permissions/kernel-network  the owner's decision on its network (closed by default; a "no"
                                                 shuts down a kernel running with it)
  PUT    .../runtime/kernel/folder               {path}: the folder it reads, read-only ("" = none)
  POST   .../runtime/kernel/open                 the kernel, started now if none runs {code?, language}
  POST   .../runtime/kernel/exec                 one cell queued {cell_id, code, confirmed}: or the guard's question
  POST   .../runtime/kernel/interrupt            Stop: the running cell interrupted, the variables kept
  POST   .../runtime/kernel/close                Shut down (or Restart's first half) {holder?: the notebook holding
                                                 the budget, the owner's own}
  GET    .../runtime/kernel/events?after=&wait=  the events after `after`, waiting up to `wait` s (a long poll)
  POST   .../runtime/kernel/ack                  {runs}: the runs the page wrote into the notebook
  POST   .../runtime/kernel/graph                {cells: [{id, code}]}: the names each cell binds and reads
  POST   .../runtime/kernel/complete             {code, pos}: the running kernel's completion at the cursor
  POST   .../runtime/kernel/comm                 {comm_id, data}: the page's message to a widget the running kernel
                                                 opened (runtime/kernel_widgets.py, interface.notebook_widgets)
  GET    .../runtime/kernel/output?file=         the whole text of a cut output, to save
  GET    .../runtime/kernel/runs?run=            the run records (runtime/provenance_view.py), or one whole
  POST   .../runtime/kernel/redo                 {run}: what "redo this" would run, the environment then and now, the
                                                 input files hashed again; it runs nothing
  GET    .../runtime/kernel/environment          the notebook's own environment (runtime/kernel_env.py,
                                                 interface.notebook_environments): declared, built, missing, approved
  POST   .../runtime/kernel/environment/build    the owner's approval of the declared packages (recorded: who, when,
                                                 what; the interface asks him first) and their build, in the background
  POST   .../runtime/kernel/browser-run          one finished run of the BROWSER kernel, recorded for the owner
                                                 (runtime/browser_kernel.py: interface.notebook_browser_kernel on);
                                                 nothing runs here
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.artifact_kernel import (KernelAcknowledged, KernelBrowserRecorded, KernelClosed,
                                                  KernelCommSent, KernelCompletion, KernelEnvironment, KernelEvents, KernelGraph,
                                                  KernelInfo, KernelNetworkDecision, KernelOutputText,
                                                  KernelReadOnlyFolder, KernelRedoPlan, KernelRun, KernelRunRecords,
                                                  KernelState)
from engine.api.contracts.artifact_runtime import PermissionState
from engine.api.dependencies import get_services
from engine.api.routes.files.artifact_runtime import answering, runtime_artifact
from engine.assistant.artifacts.runtime import KERNEL
from engine.assistant.artifacts.runtime import kernel as kernels
from engine.assistant.artifacts.runtime.access import Opened
from engine.core.service_views import ConversationStorage

router = APIRouter(prefix="/api/artifacts/{artifact_id}/runtime", tags=["artifacts"])


class KernelPermissionBody(BaseModel):
    allowed: bool


class KernelOpenBody(BaseModel):
    code: str = ""
    language: str = "python"


class KernelExecBody(BaseModel):
    cell_id: str
    code: str
    confirmed: bool = False               # the owner confirmed the guard's question (the interface's dialog)


class KernelCloseBody(BaseModel):
    holder: str = ""


class KernelAckBody(BaseModel):
    runs: list[str]


class KernelGraphBody(BaseModel):
    cells: list[dict[str, Any]]


class KernelCompleteBody(BaseModel):
    code: str
    pos: int                              # the cursor, in code points


class KernelCommBody(BaseModel):
    comm_id: str
    data: dict[str, Any]                  # {method: update | custom | request_state, state?, content?}


class KernelFolderBody(BaseModel):
    path: str = ""


class KernelRedoBody(BaseModel):
    run: str


class KernelBrowserRunBody(BaseModel):
    run: str                              # the interface's id of the run, kept in the cell's metadata
    session: str                          # the browser kernel's session (the dependency graph is per session)
    cell: str = ""
    code: str
    status: str                           # ok | error | interrupted | dead
    seconds: float = 0.0
    count: int | None = None
    error: str = ""
    limited: bool = False
    outputs: list[dict[str, Any]] | None = None     # the outputs as the page keeps them (None: too large, not hashed)


@router.get("/kernel", **typed(KernelState))
async def kernel_state(opened: Opened = Depends(runtime_artifact), services: ConversationStorage = Depends(get_services)):
    return kernels.state(services, opened)


@router.put("/permissions/kernel", **typed(PermissionState))
async def decide_kernel(body: KernelPermissionBody, opened: Opened = Depends(runtime_artifact),
                        services: ConversationStorage = Depends(get_services)):
    from engine.assistant.artifacts.runtime.kernel_switch import switch
    with answering():
        return {"capability": KERNEL, "state": await switch(services, opened, body.allowed)}


@router.put("/permissions/kernel-network", **typed(KernelNetworkDecision))
async def decide_kernel_network(body: KernelPermissionBody, opened: Opened = Depends(runtime_artifact),
                                services: ConversationStorage = Depends(get_services)):
    from engine.assistant.artifacts.runtime.kernel_access import decide_network
    with answering():
        return await decide_network(services, opened, body.allowed)


@router.put("/kernel/folder", **typed(KernelReadOnlyFolder))
async def kernel_folder(body: KernelFolderBody, opened: Opened = Depends(runtime_artifact),
                        services: ConversationStorage = Depends(get_services)):
    from engine.assistant.artifacts.runtime.kernel_access import set_folder
    with answering():
        return await set_folder(services, opened, body.path)


@router.post("/kernel/open", **typed(KernelInfo))
async def kernel_open(body: KernelOpenBody, opened: Opened = Depends(runtime_artifact),
                      services: ConversationStorage = Depends(get_services)):
    with answering():
        return await kernels.open_kernel(services, opened, body.code, body.language)


@router.post("/kernel/exec", **typed(KernelRun))
async def kernel_exec(body: KernelExecBody, opened: Opened = Depends(runtime_artifact),
                      services: ConversationStorage = Depends(get_services)):
    with answering():
        return await kernels.execute(services, opened, body.cell_id, body.code, body.confirmed)


@router.post("/kernel/interrupt", **typed(KernelInfo))
async def kernel_interrupt(opened: Opened = Depends(runtime_artifact), services: ConversationStorage = Depends(get_services)):
    with answering():
        return await kernels.interrupt(services, opened)


@router.post("/kernel/close", **typed(KernelClosed))
async def kernel_close(body: KernelCloseBody, opened: Opened = Depends(runtime_artifact),
                       services: ConversationStorage = Depends(get_services)):
    with answering():
        return await kernels.close(services, opened, body.holder)


@router.get("/kernel/events", **typed(KernelEvents))
async def kernel_events(after: int = 0, wait: float = 0.0, opened: Opened = Depends(runtime_artifact),
                        services: ConversationStorage = Depends(get_services)):
    with answering():
        return await kernels.events(services, opened, after, wait)


@router.post("/kernel/ack", **typed(KernelAcknowledged))
async def kernel_ack(body: KernelAckBody, opened: Opened = Depends(runtime_artifact),
                     services: ConversationStorage = Depends(get_services)):
    with answering():
        return kernels.acknowledge(services, opened, body.runs)


@router.post("/kernel/graph", **typed(KernelGraph))
async def kernel_graph(body: KernelGraphBody, opened: Opened = Depends(runtime_artifact),
                       services: ConversationStorage = Depends(get_services)):
    with answering():
        return kernels.graph(services, opened, body.cells)


@router.get("/kernel/output", **typed(KernelOutputText))
async def kernel_output(file: str, opened: Opened = Depends(runtime_artifact),
                        services: ConversationStorage = Depends(get_services)):
    with answering():
        return kernels.output_text(services, opened, file)


@router.post("/kernel/complete", **typed(KernelCompletion))
async def kernel_complete(body: KernelCompleteBody, opened: Opened = Depends(runtime_artifact),
                          services: ConversationStorage = Depends(get_services)):
    with answering():
        return await kernels.complete(services, opened, body.code, body.pos)


@router.get("/kernel/runs", **typed(KernelRunRecords))
async def kernel_runs(run: str = "", opened: Opened = Depends(runtime_artifact),
                      services: ConversationStorage = Depends(get_services)):
    from engine.assistant.artifacts.runtime import provenance_view
    with answering():
        return await provenance_view.runs(services, opened, run)


@router.post("/kernel/redo", **typed(KernelRedoPlan))
async def kernel_redo(body: KernelRedoBody, opened: Opened = Depends(runtime_artifact),
                      services: ConversationStorage = Depends(get_services)):
    from engine.assistant.artifacts.runtime import provenance_view
    with answering():
        return await provenance_view.redo(services, opened, body.run)


@router.get("/kernel/environment", **typed(KernelEnvironment))
async def kernel_environment(opened: Opened = Depends(runtime_artifact),
                             services: ConversationStorage = Depends(get_services)):
    from engine.assistant.artifacts.runtime import kernel_env
    with answering():
        return await kernel_env.state(services, opened)


@router.post("/kernel/environment/build", **typed(KernelEnvironment))
async def kernel_environment_build(opened: Opened = Depends(runtime_artifact),
                                   services: ConversationStorage = Depends(get_services)):
    from engine.assistant.artifacts.runtime import kernel_env
    with answering():
        return await kernel_env.build(services, opened)


@router.post("/kernel/browser-run", **typed(KernelBrowserRecorded))
async def kernel_browser_run(body: KernelBrowserRunBody, opened: Opened = Depends(runtime_artifact),
                             services: ConversationStorage = Depends(get_services)):
    from engine.assistant.artifacts.runtime import browser_kernel
    with answering():
        return await browser_kernel.record(services, opened, body.model_dump())


@router.post("/kernel/comm", **typed(KernelCommSent))
async def kernel_comm(body: KernelCommBody, opened: Opened = Depends(runtime_artifact),
                      services: ConversationStorage = Depends(get_services)):
    from engine.assistant.artifacts.runtime.kernel_widgets import comm
    with answering():
        return await comm(services, opened, body.comm_id, body.data)
